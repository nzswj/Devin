"""Screen ten sealed IS macro-trend configurations; certify at most one on OOS."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.data import contract_switches, session_dates
from mnq_factory.intraday import LocalFileProvider, fetch_intraday
from mnq_factory.metrics import (
    daily_returns, deflated_sharpe, is_passes_redlines, profit_factor, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.macro_trend_60m import MacroTrend60mStrategy
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_pr37_dd_cap as wave12
from scripts import wave13_three_engine_arbiter as wave13
from scripts import wave14_four_engine_arbiter as wave14
from scripts.wave11_track1_pr15_pr17_arbiter import _retention, _sample
from scripts.wave12_certify_v12 import _tradeify


IS, OOS, DATA, COSTS, LEDGER = wave14.IS, wave14.OOS, wave14.DATA, wave14.COSTS, wave14.LEDGER
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave15_macro_trend_60m_v12_scorecard.md"
WAVE = "wave15-macro-trend-60m"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 347, 10, 357
AXES = ("lookback", "stop_atr_mult", "trail_atr_mult", "reward_r")
IS_BARS = (*wave14.IS_BARS, ("trim_pf", "≥1.15", 1.15, True, ".3f"))
HOURLY = "mnq_60m_2020_2026.csv.gz"


class _IS60mProvider(wave12._ISFileProvider):
    timeframe = "60m"


def grid():
    return tuple(MacroTrend60mStrategy(*params) for params in (
        (12, 1.5, 2.0, 3.0), (12, 2.0, 2.5, 4.0),
        (18, 1.5, 2.0, 3.0), (18, 2.0, 2.5, 4.0), (18, 2.5, 3.0, 5.0),
        (24, 1.5, 2.0, 3.0), (24, 2.0, 2.5, 4.0), (24, 2.5, 3.0, 4.0),
        (36, 2.0, 2.5, 4.0), (36, 2.5, 3.0, 5.0),
    ))


def _axial(config, axes=AXES):
    variants = []
    for axis in axes:
        for factor in (.8, 1.2):
            value = getattr(config, axis) * factor
            variants.append((axis, factor, replace(config, **{
                axis: round(value) if axis == "lookback" else round(value, 10),
            })))
    return variants


def _registration(wave, config, **notes):
    return dict(wave_id=wave, strategy=config.name, trials=1, notes=json.dumps(notes, sort_keys=True))


def history():
    configs = wave14.grid()
    trial = 9
    locked = configs[trial - 1]
    selection = [_registration(wave14.WAVE, config, phase="sealed IS grid", trial=i,
                               parameters=wave14._parameters(config))
                 for i, config in enumerate(configs, 1)]
    plateau = [_registration(wave14.PLATEAU_WAVE, locked, phase="locked IS axial robustness", trial=trial,
                             axis=axis, factor=factor, parameters=wave14._parameters(variant))
               for axis, factor, variant in wave14._axial(locked, wave14.AXES)]
    return (*wave14.history(), *selection, *plateau)


def _load_is(root):
    minutes, rolls = wave12.load(root)
    hourly = fetch_intraday(_IS60mProvider(root / HOURLY), *IS, "60m")
    return minutes, hourly, rolls


def _load_holdout(root):
    minutes, rolls = wave13._holdout_data(root)
    hourly = fetch_intraday(LocalFileProvider(root / HOURLY, "60m", "UTC"), IS[0], OOS[1], "60m")
    return minutes, hourly, rolls


def _metric(metrics, name):
    return metrics["trimmed"]["pf"] if name == "trim_pf" else metrics[name]


def is_failures(metrics):
    failures = []
    for name, _, threshold, minimum, _ in IS_BARS:
        value = _metric(metrics, name)
        if value is None or not (value >= threshold if minimum else value <= threshold):
            failures.append(name)
    failures.extend(name for name in is_passes_redlines(metrics)[1] if name not in failures)
    if not metrics["includes_2020_and_2022"]:
        failures.append("regime_coverage")
    if metrics["total_trials"] is None or metrics["total_trials"] < LOCKED_M:
        failures.append("trial_ledger")
    if not metrics["stress_net_usd"] > 0:
        failures.append("stress_net_usd")
    if not metrics["trimmed"]["net_usd"] > 0:
        failures.append("trim_net_usd")
    return failures


def _is_report(rows):
    lines = [
        "# Wave 15 — 60m MNQ macro trend, V1.2",
        "",
        f"Sealed IS: {IS[0]}–{IS[1]}. Selection trials: {N_WAVE}. Cumulative M: {PRIOR_M} → {LOCKED_M}.",
        "Fixed 1 MNQ; Donchian signals and Wilder ATR(14) on full-session back-adjusted 60m bars, "
        "with brackets and staged stops executed on raw 1m bars only.",
        "Signals are eligible on 08:00–13:00 ET bars. The magnifier blocks new fills at and after 14:00 ET "
        "and flattens by 16:40 ET. Roll sessions are blacked out.",
        "Risk requests above 2.5% of annual B are rejected; further entries stop after the first net loss "
        "of the session. Gaps and trading costs can still make realized losses exceed the stop-distance cap.",
        "$0.62 commission and 1 tick of slippage per side; daily-equity Sharpe and yearly benchmark B. "
        "The five-year sample rule applies to the combined scorecard, not the four-year IS window.",
        "",
        "| Trial (lookback, stop ATR, trail ATR, reward R) | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | "
        "DSR | Recovery (d) | Mean trade / cost | Trades | Profitable years | Consecutive losing years | "
        "Top-2% trim PF | IS verdict |",
        "|:---|" + "---:|" * len(IS_BARS) + ":---|",
        "| Gate | " + " | ".join(limit for _, limit, _, _, _ in IS_BARS) + " | — |",
    ]
    for trial, config, metrics, failures in rows:
        params = ", ".join(str(getattr(config, axis)) for axis in AXES)
        values = [wave14._fmt(_metric(metrics, name), fmt) for name, _, _, _, fmt in IS_BARS]
        verdict = "Fail: " + ", ".join(failures) if failures else "Pass"
        lines.append("| " + " | ".join([f"{trial:02d} ({params})", *values, verdict]) + " |")
    return "\n".join(lines) + "\n"


def _plateau(config, trial, minutes, hourly, rolls, ledger):
    variants = _axial(config)
    for axis, factor, variant in variants:
        ledger.record_wave(**_registration(
            PLATEAU_WAVE, config, phase="locked IS axial robustness", trial=trial,
            axis=axis, factor=factor, parameters=asdict(variant),
        ), wave_limit=len(variants))
    rows = []
    for axis, factor, variant in variants:
        result = variant.replay(minutes, hourly, rolls, COSTS)
        rows.append((axis, factor, getattr(variant, axis), profit_factor(result.trades["net_pnl"])))
        print(f"Completed IS plateau neighbor {len(rows)}/{len(variants)}", flush=True)
    passing = sum(pf >= 1.30 for _, _, _, pf in rows)
    return dict(neighbor_count=len(rows), fraction_pf_130=passing / len(rows),
                fraction_pf_140=sum(pf >= 1.40 for _, _, _, pf in rows) / len(rows),
                isolated=not passing, no_axial_cliff=passing == len(rows)), rows


def _certification(root, ledger, trial, config, before, is_results, minutes, hourly, rolls):
    plateau, neighbors = _plateau(config, trial, minutes, hourly, rolls, ledger)
    total = ledger.total_trials
    if len(neighbors) != 8 or total != LOCKED_M + 8:
        raise ValueError("eight plateau registrations must bring cumulative M to 365")
    is_capital = yearly_capital(minutes)
    audited_is = dict(before, dsr=deflated_sharpe(daily_returns(is_results[0], is_capital), total), total_trials=total)
    lines = [
        "", f"Locked **Trial {trial:02d}**, highest IS R/DD among passing trials.",
        f"Audited cumulative M: **{total}**. Audited IS DSR: **{audited_is['dsr']:.4f}**.",
        "", "## ±20% IS axial plateau", "", "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
        *[f"| {axis} | {factor:g} | {value:g} | {pf:.4f} |" for axis, factor, value, pf in neighbors],
        "", f"PF ≥ 1.30: **{plateau['fraction_pf_130']:.2%}**; PF ≥ 1.40: **{plateau['fraction_pf_140']:.2%}**.",
    ]
    failures = is_failures(audited_is)
    if plateau["isolated"] or plateau["fraction_pf_130"] < .70:
        failures.append("parameter_plateau")
    if failures:
        lines.extend(["", "**淘汰 (Failed V1.2 IS Gate — OOS Sealed)**: " + ", ".join(failures) + ".", ""])
        return "\n".join(lines)

    lock = ledger.path.with_name(ledger.path.name + ".wave15-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=asdict(config), selection_M=LOCKED_M, cumulative_M=total,
                       holdout=[str(day) for day in OOS]), file, indent=2)
    full, full_hourly, full_rolls = _load_holdout(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, OOS))]
    wave13._check_dates(holdout, OOS)
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[is_capital.index], is_capital)
    combined = tuple(config.replay(full, full_hourly, full_rolls, cost) for cost in (COSTS, COSTS.doubled()))
    for whole, sealed in zip(combined, is_results):
        prefix = wave13._split_result(whole, *IS)
        pd.testing.assert_frame_equal(prefix.trades, sealed.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, sealed.daily_pnl)
        if prefix.trade_engines != sealed.trade_engines:
            raise ValueError("continuous replay changed sealed IS trade ownership")
    after_results = tuple(wave13._split_result(result, *OOS) for result in combined)
    after = summarize_backtests(holdout, *after_results, COSTS, total, capital=capital)
    metrics = summarize_backtests(full, *combined, COSTS, total, capital=capital)
    pf_retention, return_retention = (_retention(after[key], before[key]) for key in ("pf", "annual_return"))
    metrics.update(parameters=asdict(config), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(audited_is, is_results[0]), out_of_sample=_sample(after, after_results[0]),
        is_gate_passed=True, pf_retention=pf_retention, return_retention=return_retention,
    ))
    for result in combined:
        trades = result.trades
        if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] <= trades["exit_date"].shift()).any():
            raise ValueError("positions violated fixed one-contract accounting")
    states, gates, verdict = evaluate(metrics)
    if gates["2_trim_winners"] == "pass" and metrics["trimmed"]["pf"] < 1.15:
        gates["2_trim_winners"] = "fail"
    tradeify = _tradeify(combined[0])
    targets = {
        "combined trades ≥300": metrics["trade_count"] >= 300,
        "combined PF ≥1.60 and 2× PF ≥1.35": metrics["pf"] >= 1.60 and metrics["stress_pf"] >= 1.35,
        "combined DD ≤20% and recovery ≤180d": metrics["max_drawdown"] <= .20 and metrics["recovery_days"] <= 180,
        "OOS DD ≤20% and recovery ≤180d": after["max_drawdown"] <= .20 and after["recovery_days"] <= 180,
        "OOS PF and annual-return retention both ≥70%": pf_retention >= .70 and return_retention >= .70,
        "combined top-2% trim PF ≥1.15": gates["2_trim_winners"] == "pass",
        "Tradeify historical EOD check": tradeify["passed"],
    }
    if not all(targets.values()):
        verdict = "淘汰"
    sessions = session_dates(full)
    switches = contract_switches(full)
    card = Scorecard(config.name, sessions[0].date(), sessions[-1].date(), len(full),
                     full["source"].value_counts().to_dict(), COSTS, metrics, states, gates, verdict, None,
                     "1m", sessions.nunique(), full.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    lines.extend([
        "", "One locked OOS evaluation (baseline and 2× cost stress); both sealed IS prefixes reproduced exactly.",
        "", card.format_markdown().replace("# MNQ scorecard:", "## Combined MNQ scorecard:", 1),
        "## IS / OOS / combined comparison", "", "| Metric | IS | OOS | Combined |", "|:---|---:|---:|---:|",
    ])
    for name, _, _, _, fmt in IS_BARS:
        lines.append("| " + name + " | " + " | ".join(
            wave14._fmt(_metric(sample, name), fmt) for sample in (audited_is, after, metrics)
        ) + " |")
    lines.extend([
        "", "## Wave 15 targets", "",
        *[f"- {name}: **{'Pass' if passed else 'Fail'}**." for name, passed in targets.items()],
        "", "## Tradeify 50K — historical EOD check", "",
        f"Max trailing EOD drawdown: ${tradeify['max_eod_dd_usd']:,.2f} on {tradeify['max_eod_dd_day']} "
        f"(limit $2,000); worst session: ${tradeify['worst_day_usd']:,.2f} on {tradeify['worst_day']}. "
        f"Late or overnight exits: {tradeify['late_or_overnight']} (cutoff 16:40 ET).",
        "This does not model intraday liquidation or other Tradeify rules.", "",
    ])
    return "\n".join(lines)


def run(root, report, ledger):
    configs = grid()
    if not len(set(configs)) == len(configs) == N_WAVE:
        raise ValueError("expected ten distinct Wave 15 trials")
    ledger.seed_if_empty(history())
    if ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE):
        raise ValueError("expected the intact M=347 ledger; Wave 15 must not be replayed")
    minutes, hourly, rolls = _load_is(root)
    for bars in (minutes, hourly):
        wave13._check_dates(bars, IS)
    for trial, config in enumerate(configs, 1):
        ledger.record_wave(**_registration(WAVE, config, phase="sealed IS grid", trial=trial,
                                           parameters=asdict(config)), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 15 IS registrations do not reconcile with the ledger")
    capital = yearly_capital(minutes)
    rows = []
    locked = None
    for trial, config in enumerate(configs, 1):
        results = tuple(config.replay(minutes, hourly, rolls, cost) for cost in (COSTS, COSTS.doubled()))
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = is_failures(metrics)
        rows.append((trial, config, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)
    text = _is_report(rows)
    if locked is None:
        text += "\n**淘汰 (Failed V1.2 IS Gate — OOS Sealed)** — 0/10 passed. No OOS, plateau, " \
                "combined hard-gate, Tradeify 50K, or QuantConnect results were evaluated.\n"
    else:
        report.write_text(text, encoding="utf-8")
        text += _certification(root, ledger, *locked, minutes, hourly, rolls)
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
