"""Screen ten sealed IS configurations; certify at most one on OOS."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from datetime import time
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.data import contract_switches, session_dates
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, is_passes_redlines, profit_factor,
    sharpe, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.four_engine_arbiter import FAMILIES, IBS_MR, FourEngineArbiter1m
from mnq_factory.strategies.three_engine_arbiter import ThreeEngineArbiter1m
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_certify_v12 as cert12
from scripts import wave12_pr37_dd_cap as wave12
from scripts import wave13_three_engine_arbiter as wave13
from scripts.wave11_track1_pr15_pr17_arbiter import _retention, _sample


IS, OOS, DATA, COSTS, LEDGER = wave13.IS, wave13.OOS, wave13.DATA, wave13.COSTS, wave13.LEDGER
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave14_four_engine_v12_scorecard.md"
WAVE = "wave14-four-engine-arbiter"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 323, 10, 333
AXES = ("mr_stop_atr_mult", "mr_target_r", "stretch_atr", "ibs_thresh", "max_session_eff",
        "max_session_range_atr", "max_gap_atr")
IS_BARS = tuple((key, "≥250", 250, minimum, fmt) if key == "trade_count"
                else (key, label, value, minimum, fmt) for key, label, value, minimum, fmt in wave13.IS_BARS)


def grid():
    base = FourEngineArbiter1m()
    return (
        base,
        replace(base, mr_stop_atr_mult=.70, mr_target_r=.80),
        replace(base, mr_stop_atr_mult=1.25, mr_target_r=1.35),
        replace(base, stretch_atr=1.10, ibs_thresh=.27, max_session_eff=.44),
        replace(base, stretch_atr=1.85, ibs_thresh=.15, max_session_range_atr=.75),
        replace(base, max_gap_atr=.30, max_session_range_atr=.65, mr_target_r=1.20),
        replace(base, max_gap_atr=.60, max_session_range_atr=1.05, mr_max_trades_per_day=2),
        replace(base, mr_entry_window=(time(10), time(11, 30)), stretch_atr=1.25, mr_stop_atr_mult=.85),
        replace(base, mr_entry_window=(time(11, 30), time(14, 30)), max_session_eff=.40, mr_target_r=.75),
        replace(base, mr_entry_window=(time(10), time(12, 30)), mr_stop_atr_mult=.85,
                mr_target_r=1.20, max_session_eff=.48, max_gap_atr=.35),
    )


def _parameters(config):
    params = asdict(config)
    params["mr_entry_window"] = [clock.isoformat(timespec="minutes") for clock in config.mr_entry_window]
    return params


def _axial(config, axes):
    return [(axis, factor, replace(config, **{axis: round(getattr(config, axis) * factor, 10)}))
            for axis in axes for factor in (.8, 1.2)]


def _registration(wave_id, config, **notes):
    return dict(wave_id=wave_id, strategy=config.name, trials=1, notes=json.dumps(notes, sort_keys=True))


def history():
    configs = wave13.grid()
    selections = [_registration(wave13.WAVE, config, phase="sealed IS grid", trial=trial, parameters=asdict(config))
                  for trial, config in enumerate(configs, 1)]
    plateau = [_registration(wave13.PLATEAU_WAVE, configs[0], phase="locked IS axial robustness", trial=1,
                             axis=axis, factor=factor, parameters=asdict(variant))
               for axis, factor, variant in _axial(configs[0], wave13.AXES)]
    return (*wave13.history(), *selections, *plateau)


def is_failures(metrics):
    failures = []
    for key, _, threshold, minimum, _ in IS_BARS:
        value = metrics[key]
        if value is None or not (value >= threshold if minimum else value <= threshold):
            failures.append(key)
    failures.extend(key for key in is_passes_redlines(metrics)[1] if key not in failures)
    if not metrics["includes_2020_and_2022"]:
        failures.append("regime_coverage")
    if metrics["total_trials"] is None or metrics["total_trials"] < LOCKED_M:
        failures.append("trial_ledger")
    if not metrics["stress_net_usd"] > 0:
        failures.append("stress_net_usd")
    if not (metrics["trimmed"]["pf"] >= 1.10 and metrics["trimmed"]["net_usd"] > 0):
        failures.append("winner_trim")
    if not metrics["mr_trades"]:
        failures.append("no_ibs_mr_fills")
    return failures


def _fmt(value, fmt):
    return "—" if pd.isna(value) else format(value, fmt)


def _is_report(rows):
    lines = [
        "# Wave 14 — four-engine MNQ arbiter, V1.2",
        "",
        f"Sealed IS: {IS[0]}–{IS[1]}. Selection trials: {N_WAVE}. Cumulative M: {PRIOR_M} → {LOCKED_M}.",
        "Fixed 1 MNQ; native 15m PR #15/17 and native 5m PR #36/IBS_MR signals, all filled on raw 1m bars.",
        "$0.62 commission and 1 tick of slippage per side; daily-equity Sharpe and yearly benchmark B.",
        "The five-year sample rule applies to the combined scorecard, not the prescribed four-year IS window.",
        "",
        "| Trial | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery (d) | "
        "Mean trade / cost | Trades | Profitable years | Consecutive losing years | IBS_MR trades | IS verdict |",
        "|---:|" + "---:|" * (len(IS_BARS) + 1) + ":---|",
        "| Gate | " + " | ".join(limit for _, limit, _, _, _ in IS_BARS) + " | ≥1 | — |",
    ]
    for trial, config, metrics, failures in rows:
        values = [_fmt(metrics[name], fmt) for name, _, _, _, fmt in IS_BARS]
        verdict = f"Fail: {', '.join(failures)}" if failures else "Pass"
        lines.append("| " + " | ".join([f"{trial:02d}", *values, str(metrics["mr_trades"]), verdict]) + " |")
    fields = (*AXES, "mr_entry_window", "mr_max_trades_per_day")
    lines.extend(["", "All trials use the locked PR #39 Trial 01 momentum settings and suppress MR after prior "
                    "momentum-family fills in the same RTH session.",
                  "", "| Trial | " + " | ".join(fields) + " |", "|---:|" + "---:|" * len(fields)])
    for trial, config, _, _ in rows:
        params = _parameters(config)
        params["mr_entry_window"] = "–".join(params["mr_entry_window"])
        lines.append("| " + " | ".join([f"{trial:02d}", *(str(params[name]) for name in fields)]) + " |")
    return "\n".join(lines) + "\n"


def _plateau(config, trial, minutes, base_signals, rolls, ledger):
    variants = _axial(config, AXES)
    for axis, factor, variant in variants:
        ledger.record_wave(**_registration(
            PLATEAU_WAVE, config, phase="locked IS axial robustness", trial=trial,
            axis=axis, factor=factor, parameters=_parameters(variant),
        ), wave_limit=len(variants))
    results = []
    for axis, factor, variant in variants:
        result = variant.replay(minutes, variant.add_mr(base_signals), rolls, COSTS)
        results.append((axis, factor, getattr(variant, axis), profit_factor(result.trades["net_pnl"])))
        print(f"Completed IS plateau neighbor {len(results)}/{len(variants)}", flush=True)
    passing = sum(pf >= 1.30 for _, _, _, pf in results)
    return dict(neighbor_count=len(results), fraction_pf_130=passing / len(results),
                fraction_pf_140=sum(pf >= 1.40 for _, _, _, pf in results) / len(results),
                isolated=not passing, no_axial_cliff=passing == len(results)), results


def _correlations(result, capital):
    exits = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    days = (exits + pd.Timedelta(hours=6)).dt.normalize()
    owners = pd.Series(result.trade_engines, index=result.trades.index, dtype=str)
    engines = {name: result.trades["net_pnl"].where(owners.isin(sleeves), 0).groupby(days).sum()
               .reindex(result.daily_pnl.index, fill_value=0) for name, sleeves in FAMILIES.items()}
    np.testing.assert_allclose(sum(engines.values()), result.daily_pnl, atol=1e-8)
    return b_normalized_correlation(engines, capital)


def _matrix(matrix, fmt):
    names = list(FAMILIES)
    return [
        "| Family | " + " | ".join(names) + " |",
        "|:---|" + "---:|" * len(names),
        *["| " + name + " | " + " | ".join(_fmt(value, fmt) for value in matrix.loc[name]) + " |" for name in names],
    ]


def _certification(root, ledger, trial, config, before, is_results, minutes, base_signals, rolls):
    plateau, neighbors = _plateau(config, trial, minutes, base_signals, rolls, ledger)
    total = ledger.total_trials
    if total != LOCKED_M + len(neighbors):
        raise ValueError("axial registrations do not reconcile with the ledger")
    is_capital = yearly_capital(minutes)
    audited_is = dict(before, dsr=deflated_sharpe(daily_returns(is_results[0], is_capital), total), total_trials=total)
    lines = ["", f"Locked **Trial {trial:02d}**, highest IS R/DD among passing trials.",
             f"Audited cumulative M: **{total}**, including {len(neighbors)} IS axial trials. "
             f"Audited IS DSR: **{audited_is['dsr']:.4f}**.",
             "", "## ±20% IS axial plateau", "",
             "Axes are the seven continuous MR parameters. Locked PR #39 parameters, entry window, and trade cap "
             "are held fixed.", "", "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
             *[f"| {axis} | {factor:g} | {value:g} | {pf:.4f} |" for axis, factor, value, pf in neighbors],
             "", f"PF ≥ 1.30: **{plateau['fraction_pf_130']:.2%}**; "
             f"PF ≥ 1.40: **{plateau['fraction_pf_140']:.2%}**."]
    failures = is_failures(audited_is)
    if plateau["isolated"] or plateau["fraction_pf_130"] < .70:
        failures.append("parameter_plateau")
    if failures:
        lines.extend(["", "**淘汰 — audited IS failed:** " + ", ".join(failures) + ". OOS not evaluated."])
        return "\n".join(lines) + "\n"

    lock = ledger.path.with_name(ledger.path.name + ".wave14-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=_parameters(config), selection_M=LOCKED_M,
                       cumulative_M=total, holdout=[str(day) for day in OOS]), file, indent=2)
    full, rolls = wave13._holdout_data(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, OOS))]
    wave13._check_dates(holdout, OOS)
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[is_capital.index], is_capital)
    signals = config.prepare(full)
    combined = tuple(config.replay(full, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))
    for whole, sealed in zip(combined, is_results):
        prefix = wave13._split_result(whole, *IS)
        pd.testing.assert_frame_equal(prefix.trades, sealed.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, sealed.daily_pnl)
        if prefix.trade_engines != sealed.trade_engines:
            raise ValueError("continuous replay changed the sealed IS owners")
    after_results = tuple(wave13._split_result(result, *OOS) for result in combined)
    after = summarize_backtests(holdout, *after_results, COSTS, total, capital=capital)
    metrics = summarize_backtests(full, *combined, COSTS, total, capital=capital)
    pf_retention, return_retention = (_retention(after[key], before[key]) for key in ("pf", "annual_return"))
    metrics.update(parameters=_parameters(config), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(audited_is, is_results[0]), out_of_sample=_sample(after, after_results[0]),
        is_gate_passed=True, pf_retention=pf_retention, return_retention=return_retention,
    ))
    for result in combined:
        trades = result.trades
        if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] <= trades["exit_date"].shift()).any():
            raise ValueError("positions violated fixed one-contract accounting")
    np.testing.assert_allclose(sharpe(daily_returns(combined[0], capital)), metrics["sharpe"])
    corr = _correlations(combined[0], capital)
    tradeify = cert12._tradeify(combined[0])
    states, gates, verdict = evaluate(metrics)
    target = (after["max_drawdown"] <= .20 and after["recovery_days"] <= 180
              and pf_retention >= .70 and return_retention >= .70)
    if not target:
        verdict = "淘汰"
    sessions = session_dates(full)
    switches = contract_switches(full)
    card = Scorecard(config.name, sessions[0].date(), sessions[-1].date(), len(full),
                     full["source"].value_counts().to_dict(), COSTS, metrics, states, gates, verdict, None,
                     "1m", sessions.nunique(), full.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    lines.extend([
        "", "One OOS evaluation of the locked trial (baseline and mandatory 2×-cost stress). "
        "The continuous replay reproduced both sealed IS prefixes exactly.",
        "", card.format_markdown().replace("# MNQ scorecard:", "## Combined MNQ scorecard:", 1),
        "## IS / OOS / combined comparison", "", "| Metric | IS | OOS | Combined |", "|:---|---:|---:|---:|",
    ])
    for key, _, _, _, fmt in IS_BARS:
        lines.append("| " + key + " | " + " | ".join(_fmt(m[key], fmt) for m in (audited_is, after, metrics)) + " |")
    lines.append("| IBS_MR trades | " + " | ".join(str(result.trade_engines.count(IBS_MR))
                 for result in (is_results[0], after_results[0], combined[0])) + " |")
    lines.extend([
        "", f"OOS objectives: DD **{after['max_drawdown']:.2%}** (≤20%); "
        f"recovery **{after['recovery_days']}d** (≤180d); PF retention **{pf_retention:.2%}** and "
        f"annual-return retention **{return_retention:.2%}** (both ≥70%). **{'Pass' if target else 'Fail'}.**",
        "", "## 4×4 active-day B-normalized family correlation (combined)", "",
        "Each pair uses sessions with nonzero P&L in either family; PR #15 combines breakout and pullback.",
        "", *_matrix(corr["active_day"], ".6f"), "", "Pairwise sample sizes:", "",
        *_matrix(corr["active_day_counts"], "d"),
        "", "## Tradeify 50K — historical EOD check", "",
        f"**{'Pass' if tradeify['passed'] else 'Fail'}**: max EOD trailing drawdown "
        f"${tradeify['max_eod_dd_usd']:,.2f} on {tradeify['max_eod_dd_day']} vs $2,000; "
        f"worst session ${tradeify['worst_day_usd']:,.2f} on {tradeify['worst_day']}; "
        f"{tradeify['late_or_overnight']} late or overnight exits (16:40 ET cutoff). "
        "This does not model intraday liquidation or other Tradeify rules.", "",
    ])
    return "\n".join(lines)


def run(root, report, ledger):
    configs = grid()
    if not len(set(configs)) == len(configs) == N_WAVE:
        raise ValueError("expected ten distinct Wave 14 trials")
    ledger.seed_if_empty(history())
    if ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE):
        raise ValueError("expected the intact M=323 ledger; Wave 14 must not be replayed")
    minutes, rolls = wave12.load(root)
    wave13._check_dates(minutes, IS)
    for trial, config in enumerate(configs, 1):
        ledger.record_wave(**_registration(WAVE, config, phase="sealed IS grid", trial=trial,
                                           parameters=_parameters(config)), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 14 IS registrations do not reconcile with the ledger")
    base_signals = ThreeEngineArbiter1m().prepare(minutes)
    capital = yearly_capital(minutes)
    rows = []
    locked = None
    for trial, config in enumerate(configs, 1):
        signals = config.add_mr(base_signals)
        results = tuple(config.replay(minutes, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        metrics["mr_trades"] = results[0].trade_engines.count(IBS_MR)
        failures = is_failures(metrics)
        rows.append((trial, config, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)
    text = _is_report(rows)
    if locked is None:
        text += "\n**淘汰 — 0/10 passed IS. OOS not evaluated.** Plateau, combined hard gates, correlations, " \
                "Tradeify 50K, and QuantConnect reproduction were not evaluated.\n"
    else:
        report.write_text(text, encoding="utf-8")
        text += _certification(root, ledger, *locked, minutes, base_signals, rolls)
    report.write_text(text, encoding="utf-8")
    print(text, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
