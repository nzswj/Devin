"""Screen ten MNQ configurations on sealed IS data; certify at most one on OOS."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from datetime import date
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.backtest import BacktestResult
from mnq_factory.data import contract_switches, session_dates
from mnq_factory.intraday import EXCHANGE_TZ, LocalFileProvider, fetch_intraday
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, is_passes_redlines, profit_factor,
    sharpe, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.three_engine_arbiter import FAMILIES, ThreeEngineArbiter1m
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_certify_v12 as cert12
from scripts import wave12_pr37_dd_cap as wave12
from scripts.wave11_track1_pr15_pr17_arbiter import _retention, _sample, load_rolls
from scripts.wave11_track2_open_hour_eod_runner import STRATEGY as TRACK2_STRATEGY
from scripts.wave11_track2_open_hour_eod_runner import WAVE as TRACK2_WAVE


IS = wave12.IS
OOS = (date(2024, 1, 2), date(2026, 11, 27))
DATA, COSTS, LEDGER = wave12.DATA, wave12.COSTS, wave12.LEDGER
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave13_three_engine_v12_scorecard.md"
WAVE = "wave13-three-engine-arbiter"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 301, 10, 311
AXES = ("breakout_stop_atr", "pullback_stop_atr", "momentum_stop_atr", "opening_min_efficiency",
        "opening_stop_atr_mult", "opening_trail_atr_mult")
IS_BARS = (
    ("annual_return", "≥22%", .22, True, ".2%"),
    ("max_drawdown", "≤20%", .20, False, ".2%"),
    ("return_drawdown", "≥1.30", 1.30, True, ".3f"),
    ("pf", "≥1.60", 1.60, True, ".3f"),
    ("stress_pf", "≥1.35", 1.35, True, ".3f"),
    ("sharpe", "≥1.00", 1., True, ".3f"),
    ("dsr", "≥0.80", .80, True, ".4f"),
    ("recovery_days", "≤180d", 180, False, "d"),
    ("trade_cost_multiple", "≥4×", 4., True, ".2f"),
    ("trade_count", "≥200", 200, True, "d"),
    ("profitable_year_fraction", "≥70%", .70, True, ".2%"),
    ("consecutive_losing_years", "<2", 1, False, "d"),
)


def grid():
    base = ThreeEngineArbiter1m()
    return (
        base,
        replace(base, max_losses_per_day=1),
        replace(base, max_stop_pct_of_b=.020),
        replace(base, max_losses_per_day=1, max_stop_pct_of_b=.020),
        replace(base, max_losses_per_day=1, max_stop_pct_of_b=.025),
        replace(base, dd_throttle_pct=.06),
        replace(base, dd_throttle_pct=.08),
        replace(base, vol_regime_max_ann_vol=.25),
        replace(base, max_losses_per_day=1, dd_throttle_pct=.06),
        replace(base, max_losses_per_day=1, max_stop_pct_of_b=.020, dd_throttle_pct=.06),
    )


def history():
    return (
        *wave12.HISTORY,
        dict(wave_id=wave12.WAVE, strategy=wave12.BASELINE.name, trials=12,
             notes="PR #38: 12 sealed Wave 12 IS grid trials"),
        dict(wave_id=cert12.PLATEAU_WAVE, strategy=cert12.CONFIG.name, trials=10,
             notes="PR #38: 10 locked Trial 11 IS axial robustness trials"),
        dict(wave_id=TRACK2_WAVE, strategy=TRACK2_STRATEGY, trials=16,
             notes="PR #36: 16 independent IS trials; shared pre-Wave 11 trials counted only once"),
    )


def is_failures(metrics):
    failures = []
    for key, _, threshold, minimum, _ in IS_BARS:
        value = metrics[key]
        if value is None or not (value >= threshold if minimum else value <= threshold):
            failures.append(key)
    for key in is_passes_redlines(metrics)[1]:
        if key not in failures:
            failures.append(key)
    if metrics["total_trials"] is None or metrics["total_trials"] < LOCKED_M:
        failures.append("trial_ledger")
    if metrics["stress_net_usd"] <= 0:
        failures.append("stress_net_usd")
    if metrics["trimmed"]["pf"] < 1.10 or metrics["trimmed"]["net_usd"] < 0:
        failures.append("winner_trim")
    return failures


def _check_dates(minutes, span):
    dates = session_dates(minutes)
    if dates.empty or (dates[0].date(), dates[-1].date()) != span:
        raise ValueError(f"expected complete execution sessions for {span[0]} through {span[1]}")


def _holdout_data(root):
    provider = LocalFileProvider(root / "mnq_1m_2020_2026.csv.gz", timezone="UTC")
    return fetch_intraday(provider, IS[0], OOS[1], "1m"), load_rolls(root)


def _split_result(result, lower, upper):
    within = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    within = (within + pd.Timedelta(hours=6)).dt.normalize().between(*map(pd.Timestamp, (lower, upper)))
    return BacktestResult(result.trades.loc[within].reset_index(drop=True),
                          result.daily_pnl.loc[str(lower):str(upper)],
                          tuple(np.asarray(result.trade_engines, dtype=str)[within.to_numpy()]))


def _plateau(config, trial, minutes, rolls, ledger, *, axes=None, plateau_wave=PLATEAU_WAVE):
    if axes is None:
        axes = (*AXES, *(name for name in ("max_stop_pct_of_b", "chop_min_er20", "vol_regime_max_ann_vol",
                                         "dd_throttle_pct") if getattr(config, name) is not None))
    variants = []
    for axis in axes:
        baseline = getattr(config, axis)
        for factor in (.8, 1.2):
            value = round(baseline * factor) if isinstance(baseline, int) else round(baseline * factor, 10)
            variants.append((axis, factor, replace(config, **{axis: value})))
    for axis, factor, variant in variants:
        notes = dict(phase="locked IS axial robustness", trial=trial, axis=axis, factor=factor,
                     parameters=asdict(variant))
        ledger.record_wave(plateau_wave, config.name, 1, json.dumps(notes, sort_keys=True), wave_limit=len(variants))
    results = []
    for axis, factor, variant in variants:
        result = variant.run(minutes, rolls, COSTS)
        results.append((axis, factor, getattr(variant, axis), profit_factor(result.trades["net_pnl"])))
        print(f"Completed IS plateau neighbor {len(results)}/{len(variants)}", flush=True)
    passing = sum(pf >= 1.30 for _, _, _, pf in results)
    return dict(neighbor_count=len(results), fraction_pf_130=passing / len(results),
                fraction_pf_140=sum(pf >= 1.40 for _, _, _, pf in results) / len(results),
                isolated=not passing, no_axial_cliff=passing == len(results)), results


def _number(value, fmt):
    return "—" if value is None else format(value, fmt)


def _is_report(rows):
    output = [
        "# Wave 13 — three-engine MNQ arbiter, V1.2",
        "",
        f"Sealed IS: {IS[0]}–{IS[1]}. Selection trials: {N_WAVE}. Cumulative M: {PRIOR_M} → {LOCKED_M}.",
        "Raw 1m execution, native 15m PR #15/17 and native 5m PR #36 signals, fixed 1 MNQ, "
        "$0.62 commission and 1 tick of slippage per side. Yearly B is known at the start of each year.",
        "",
        "| Trial | Extra throttle | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | "
        "Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |",
        "|---:|:---|" + "---:|" * len(IS_BARS) + ":---|",
        "| Gate | — | " + " | ".join(limit for _, limit, _, _, _ in IS_BARS) + " | — |",
    ]
    for trial, config, metrics, failures in rows:
        params = ", ".join(f"{name}={value:g}" for name, value in asdict(config).items()
                           if name not in AXES and value is not None)
        values = [_number(metrics[name], fmt) for name, _, _, _, fmt in IS_BARS]
        verdict = f"Fail: {', '.join(failures)}" if failures else "Pass"
        output.append("| " + " | ".join([f"{trial:02d}", params or "None", *values, verdict]) + " |")
    return "\n".join(output) + "\n"


def _family_correlations(result, capital):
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
        *["| " + name + " | " + " | ".join(_number(None if pd.isna(value) else value, fmt)
          for value in matrix.loc[name]) + " |" for name in names],
    ]


def _certification(root, ledger, trial, config, before, is_results, minutes, rolls, *,
                   selection_m=LOCKED_M, wave_id="wave13", plateau_wave=PLATEAU_WAVE,
                   axes=None, check_is=is_failures):
    plateau, neighbors = _plateau(config, trial, minutes, rolls, ledger, axes=axes, plateau_wave=plateau_wave)
    total = ledger.total_trials
    if total != selection_m + len(neighbors):
        raise ValueError("axial registrations do not reconcile with the ledger")
    audited_is = dict(before, dsr=deflated_sharpe(daily_returns(is_results[0], yearly_capital(minutes)), total),
                      total_trials=total)
    if failures := check_is(audited_is):
        return "\n**淘汰 — audited IS failed:** " + ", ".join(failures) + ". OOS not evaluated.\n"

    lock = ledger.path.with_name(ledger.path.name + f".{wave_id}-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=asdict(config), selection_M=selection_m,
                       cumulative_M=total, holdout=[str(day) for day in OOS]), file, indent=2)
    full, rolls = _holdout_data(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, OOS))]
    _check_dates(holdout, OOS)
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[yearly_capital(minutes).index], yearly_capital(minutes))
    signals = config.prepare(full)
    combined = tuple(config.replay(full, signals, rolls, costs) for costs in (COSTS, COSTS.doubled()))
    for whole, sealed in zip(combined, is_results):
        prefix = _split_result(whole, *IS)
        pd.testing.assert_frame_equal(prefix.trades, sealed.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, sealed.daily_pnl)
        if prefix.trade_engines != sealed.trade_engines:
            raise ValueError("continuous replay changed the sealed IS owners")
    after_results = tuple(_split_result(result, *OOS) for result in combined)
    after = summarize_backtests(holdout, *after_results, COSTS, total, capital=capital)
    metrics = summarize_backtests(full, *combined, COSTS, total, capital=capital)
    pf_retention, return_retention = (_retention(after[key], before[key]) for key in ("pf", "annual_return"))
    metrics.update(parameters=asdict(config), registered_trials=selection_m, plateau=plateau, oos=dict(
        in_sample=_sample(audited_is, is_results[0]), out_of_sample=_sample(after, after_results[0]),
        is_gate_passed=True, pf_retention=pf_retention, return_retention=return_retention,
    ))
    trades = combined[0].trades
    if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] < trades["exit_date"].shift()).any():
        raise ValueError("positions violated fixed one-contract accounting")
    np.testing.assert_allclose(sharpe(daily_returns(combined[0], capital)), metrics["sharpe"])
    corr = _family_correlations(combined[0], capital)
    tradeify = cert12._tradeify(combined[0])
    states, gates, verdict = evaluate(metrics)
    oos_target = after["max_drawdown"] <= .20 and pf_retention >= .70 and return_retention >= .70
    if not oos_target:
        verdict = "淘汰"
    sessions = session_dates(full)
    switches = contract_switches(full)
    card = Scorecard(config.name, sessions[0].date(), sessions[-1].date(), len(full),
                     full["source"].value_counts().to_dict(), COSTS, metrics, states, gates, verdict, None,
                     "1m", sessions.nunique(), full.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    lines = [
        "", f"Locked **Trial {trial:02d}**, highest IS R/DD among passing trials; one OOS evaluation.",
        f"Audited cumulative M: **{total}** including {len(neighbors)} axial robustness trials. "
        "The continuous replay carries IS equity state into OOS; slice metrics are scored independently.",
        "", card.format_markdown().replace("# MNQ scorecard:", "## Combined MNQ scorecard:", 1),
        "## IS / OOS / combined comparison", "", "| Metric | IS | OOS | Combined |",
        "|:---|---:|---:|---:|",
    ]
    for key, _, _, _, fmt in IS_BARS:
        lines.append("| " + key + " | " + " | ".join(_number(m[key], fmt) for m in (audited_is, after, metrics)) + " |")
    lines.extend([
        "", f"OOS objectives: DD **{after['max_drawdown']:.2%}** (≤20%); "
        f"PF retention **{pf_retention:.2%}** and annual-return retention **{return_retention:.2%}** (both ≥70%). "
        f"**{'Pass' if oos_target else 'Fail'}.**",
        "", "## ±20% IS axial plateau", "",
        ("Axes: continuous engine parameters and active continuous throttles. Integer opening range and "
         "loss-count settings are fixed." if axes is None else "One ±20% perturbation per listed axis."),
        "", "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
        *[f"| {axis} | {factor:g} | {value:g} | {pf:.4f} |" for axis, factor, value, pf in neighbors],
        "", "## Active-day B-normalized family correlation (combined)", "",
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
        raise ValueError("expected exactly ten distinct Wave 13 trials")
    ledger.seed_if_empty(history())
    if ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE):
        raise ValueError("expected the intact M=301 ledger; Wave 13 must not be replayed")
    minutes, rolls = wave12.load(root)
    _check_dates(minutes, IS)
    for trial, config in enumerate(configs, 1):
        notes = dict(phase="sealed IS grid", trial=trial, parameters=asdict(config))
        ledger.record_wave(WAVE, config.name, 1, json.dumps(notes, sort_keys=True), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 13 IS trial registrations do not reconcile")
    signals = configs[0].prepare(minutes)
    capital = yearly_capital(minutes)
    rows = []
    locked = None
    for trial, config in enumerate(configs, 1):
        results = tuple(config.replay(minutes, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = is_failures(metrics)
        rows.append((trial, config, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)
    text = _is_report(rows)
    if locked is None:
        text += "\n**淘汰 — 0/10 passed IS. OOS not evaluated.** Plateau, combined six Python gates, " \
                "family correlations, Tradeify 50K, and QuantConnect reproduction were not evaluated.\n"
    else:
        report.write_text(text, encoding="utf-8")
        text += _certification(root, ledger, *locked, minutes, rolls)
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
