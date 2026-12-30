"""Screen ten registered Wave 16 IS trials; certify at most one on holdout data."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.data import contract_switches, session_dates
from mnq_factory.intraday import EXCHANGE_TZ, LocalFileProvider, fetch_intraday
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, is_passes_redlines, profit_factor,
    summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, _json_value, evaluate
from mnq_factory.strategies.mtf_5m_15m_60m_arbiter import (
    BREAKOUT, MACRO, OPENING, TIMEFRAMES, MultiTimeframeArbiter1m,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_pr37_dd_cap as wave12
from scripts import wave13_three_engine_arbiter as wave13
from scripts import wave14_four_engine_arbiter as wave14
from scripts import wave15_macro_trend_60m as wave15
from scripts.wave11_track1_pr15_pr17_arbiter import _retention, _sample
from scripts.wave12_certify_v12 import _tradeify


IS, OOS, DATA, COSTS, LEDGER = wave15.IS, wave15.OOS, wave15.DATA, wave15.COSTS, wave15.LEDGER
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave16_mtf_5m_15m_60m_arbiter_v12_scorecard.md"
WAVE = "wave16-mtf-5m-15m-60m-arbiter"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 357, 10, 367
FAMILIES = {OPENING: "5m PR #36", BREAKOUT: "15m PR #15", MACRO: "60m PR #41"}
IS_BARS = (
    *(("max_drawdown", "≤18%", .18, False, ".4%") if name == "max_drawdown"
      else (name, label, threshold, minimum, fmt) for name, label, threshold, minimum, fmt in wave14.IS_BARS),
    ("trim_pf", "≥1.10", 1.10, True, ".4f"),
)
AXES = ("opening.min_efficiency", "opening.stop_atr_mult", "breakout_stop_atr", "compression",
        "macro.lookback", "macro.stop_atr_mult", "macro.trail_atr_mult")


def grid():
    base = MultiTimeframeArbiter1m()
    return (
        base,
        replace(base, priority=(MACRO, OPENING, BREAKOUT)),
        replace(base, priority=(BREAKOUT, OPENING, MACRO), max_losses=2),
        replace(base, max_stop_pct_of_B=.0175),
        replace(base, max_stop_pct_of_B=.015, max_losses=2),
        replace(base, priority=(OPENING, MACRO, BREAKOUT), max_losses=2),
        replace(base, opening=replace(base.opening, min_efficiency=.60, stop_atr_mult=1.40)),
        replace(base, breakout_stop_atr=2.70, compression=.90, max_stop_pct_of_B=.0175),
        replace(base, macro=replace(base.macro, lookback=16, stop_atr_mult=1.35, trail_atr_mult=2.20)),
        replace(base, priority=(MACRO, BREAKOUT, OPENING), max_stop_pct_of_B=.015, max_losses=2,
                opening=replace(base.opening, min_efficiency=.62), breakout_stop_atr=2.85,
                macro=replace(base.macro, lookback=20)),
    )


def _registration(wave, config, **notes):
    return dict(wave_id=wave, strategy=config.name, trials=1,
                notes=json.dumps(dict(parameters=asdict(config), **notes), sort_keys=True))


def history():
    return (*wave15.history(), *(
        _registration(wave15.WAVE, config, phase="sealed IS grid", trial=trial)
        for trial, config in enumerate(wave15.grid(), 1)
    ))


class _IS5mProvider(wave12._ISFileProvider):
    timeframe = "5m"


class _IS15mProvider(wave12._ISFileProvider):
    timeframe = "15m"


def _asset(root, interval):
    return root / f"mnq_{interval}_2020_2026.csv.gz"


def _load_is(root):
    minutes, rolls = wave12.load(root)
    frames = tuple(
        fetch_intraday(provider(_asset(root, provider.timeframe)), *IS, provider.timeframe)
        for provider in (_IS5mProvider, _IS15mProvider, wave15._IS60mProvider)
    )
    return minutes, frames, rolls


def _load_holdout(root):
    minutes, rolls = wave13._holdout_data(root)
    frames = tuple(
        fetch_intraday(LocalFileProvider(_asset(root, interval), interval, "UTC"), IS[0], OOS[1], interval)
        for interval in TIMEFRAMES.values()
    )
    return minutes, frames, rolls


def _metric(metrics, name):
    return metrics["trimmed"]["pf"] if name == "trim_pf" else metrics[name]


def is_failures(metrics):
    failures = []
    for name, _, threshold, minimum, _ in IS_BARS:
        value = _metric(metrics, name)
        if pd.isna(value) or not (value >= threshold if minimum else value <= threshold):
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


def _replay(config, minutes, frames, rolls):
    signals = config.prepare(*frames)
    return tuple(config.replay(minutes, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))


def _rows(metrics):
    return [wave14._fmt(_metric(metrics, name), fmt) for name, _, _, _, fmt in IS_BARS]


def _settings(config):
    order = " > ".join(TIMEFRAMES[engine] for engine in config.priority)
    sleeves = (config.opening.min_efficiency, config.opening.stop_atr_mult, config.compression,
               config.breakout_stop_atr, config.macro.lookback, config.macro.stop_atr_mult, config.macro.trail_atr_mult)
    return f"{order}; {config.max_stop_pct_of_B:.2%}; {config.max_losses}; " + "/".join(f"{v:g}" for v in sleeves)


def _is_report(rows):
    return [
        "# Wave 16 — multi-timeframe MNQ arbiter, V1.2", "",
        f"Sealed IS: {IS[0]}–{IS[1]}. Selection trials: {N_WAVE}. Cumulative M: {PRIOR_M} → {LOCKED_M}.",
        "Native 5m PR #36, 15m PR #15 compression breakout only, and 60m PR #41; raw 1m fills, one MNQ, "
        "$0.62 commission and one tick of slippage per side. Yearly B uses the repository's annual benchmark.",
        "Global entry cutoff 16:25 ET (exclusive), flat 16:40 ET; roll sessions blacked out. The stop cap "
        "limits initial stop distance, not realized gap losses or costs.",
        "Settings: priority; cap; loss limit; opening efficiency/stop, compression/breakout stop, "
        "macro lookback/stop/trail. Opening range 15m, opening trail 5× ATR and macro reward 3R are fixed.",
        "", "## Registered IS trials", "",
        "| Trial | Settings | " + " | ".join(name for name, *_ in IS_BARS) + " | Verdict |",
        "|---:|:---|" + "---:|" * len(IS_BARS) + ":---|",
        "| Gate | — | " + " | ".join(label for _, label, *_ in IS_BARS) + " | — |",
        *["| " + " | ".join([f"{trial:02d}", _settings(config), *_rows(metrics),
                             "Fail: " + ", ".join(failures) if failures else "Pass"]) + " |"
          for trial, config, metrics, failures in rows],
    ]


def _breakdown(trial, config, metrics, result, capital):
    lines = [
        "", f"## Trial {trial:02d} breakdown — IS only", "",
        f"Settings: {_settings(config)}.", "",
        f"Net: ${metrics['net_usd']:,.2f}; 2× cost net: ${metrics['stress_net_usd']:,.2f}; "
        f"mean trade: ${metrics['mean_trade_usd']:,.6f}." if metrics["mean_trade_usd"] is not None else "No trades.",
        f"Trimmed net: ${metrics['trimmed']['net_usd']:,.2f}; "
        f"return without best year: {metrics['without_best_year']:.6%}.",
        "", "| Year | B (USD) | Net / B |", "|---:|---:|---:|",
        *[f"| {row['year']} | {row['capital_usd']:.2f} | {row['return']:.6%} |" for row in metrics["annual"]],
        "", "Full-precision IS metrics:", "", "```json",
        json.dumps(_json_value(metrics), ensure_ascii=False, indent=2),
        "```",
    ]
    return lines + _correlations(result, capital)


def _correlations(result, capital):
    exits = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    days = (exits + pd.Timedelta(hours=6)).dt.normalize()
    owners = pd.Series(result.trade_engines, index=result.trades.index, dtype=str)
    pnl = {family: result.trades["net_pnl"].where(owners.eq(engine), 0).groupby(days).sum()
           .reindex(result.daily_pnl.index, fill_value=0) for engine, family in FAMILIES.items()}
    np.testing.assert_allclose(sum(pnl.values()), result.daily_pnl, atol=1e-8)
    correlation = b_normalized_correlation(pnl, capital)
    names = list(FAMILIES.values())
    lines = ["", "### Active-day B-normalized sleeve correlations", "",
             "Realized arbiter fills; each pair uses days with nonzero P&L in either sleeve. Not standalone returns.",
             "Filled trades: " + ", ".join(f"{family} = {int(owners.eq(engine).sum())}"
                                          for engine, family in FAMILIES.items()) + "."]
    for key, label, fmt in (("active_day", "Pearson r", ".6f"), ("active_day_counts", "Active days", "d")):
        lines.extend(["", f"| {label} | " + " | ".join(names) + " |", "|:---|" + "---:|" * len(names)])
        lines.extend("| " + name + " | " + " | ".join(
            wave14._fmt(value, fmt) for value in correlation[key].loc[name]
        ) + " |" for name in names)
    return lines


def _variants(config):
    for axis in AXES:
        sleeve, _, name = axis.rpartition(".")
        source = getattr(config, sleeve) if sleeve else config
        for factor in (.8, 1.2):
            value = getattr(source, name) * factor
            value = round(value) if name == "lookback" else round(value, 10)
            variant = replace(source, **{name: value})
            yield axis, factor, value, replace(config, **{sleeve: variant}) if sleeve else variant


def _plateau(config, trial, minutes, frames, rolls, ledger):
    variants = tuple(_variants(config))
    for axis, factor, _, variant in variants:
        ledger.record_wave(**_registration(PLATEAU_WAVE, variant, phase="locked IS axial robustness",
                                           trial=trial, axis=axis, factor=factor), wave_limit=len(variants))
    rows = []
    for axis, factor, value, variant in variants:
        result = variant.replay(minutes, variant.prepare(*frames), rolls, COSTS)
        rows.append((axis, factor, value, profit_factor(result.trades["net_pnl"])))
    passing = sum(pf >= 1.30 for _, _, _, pf in rows)
    return dict(neighbor_count=len(rows), fraction_pf_130=passing / len(rows),
                fraction_pf_140=sum(pf >= 1.40 for _, _, _, pf in rows) / len(rows),
                isolated=not passing, no_axial_cliff=passing == len(rows)), rows


def _certification(root, ledger, trial, config, before, is_results, minutes, frames, rolls):
    plateau, neighbors = _plateau(config, trial, minutes, frames, rolls, ledger)
    total = ledger.total_trials
    if total != LOCKED_M + len(neighbors):
        raise ValueError("axial registrations do not reconcile with the ledger")
    is_capital = yearly_capital(minutes)
    audited_is = dict(before, dsr=deflated_sharpe(daily_returns(is_results[0], is_capital), total), total_trials=total)
    lines = [
        "", f"Locked Trial {trial:02d}, highest IS return/DD among passing trials.",
        f"Audited cumulative M: {total}; audited IS DSR: {audited_is['dsr']:.6f}.",
        "", "## ±20% IS axial plateau", "",
        "Priority, maximum daily losses and the strict stop cap are held fixed.",
        "", "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
        *[f"| {axis} | {factor:g} | {value:g} | {pf:.6f} |" for axis, factor, value, pf in neighbors],
        "", f"PF ≥ 1.30: {plateau['fraction_pf_130']:.2%}; PF ≥ 1.40: {plateau['fraction_pf_140']:.2%}.",
    ]
    failures = is_failures(audited_is)
    if plateau["isolated"] or plateau["fraction_pf_130"] < .70:
        failures.append("parameter_plateau")
    if failures:
        return lines + ["", "**淘汰 (Failed V1.2 IS Gate — OOS Sealed)**: " + ", ".join(failures) + "."]

    lock = ledger.path.with_name(ledger.path.name + ".wave16-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=asdict(config), selection_M=LOCKED_M, cumulative_M=total,
                       holdout=[str(day) for day in OOS]), file, indent=2)
    full, full_frames, full_rolls = _load_holdout(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, OOS))]
    wave13._check_dates(holdout, OOS)
    for frame in full_frames:
        wave13._check_dates(frame, (IS[0], OOS[1]))
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[is_capital.index], is_capital)
    combined = _replay(config, full, full_frames, full_rolls)
    for whole, sealed in zip(combined, is_results):
        prefix = wave13._split_result(whole, *IS)
        pd.testing.assert_frame_equal(prefix.trades, sealed.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, sealed.daily_pnl)
        if prefix.trade_engines != sealed.trade_engines:
            raise ValueError("continuous replay changed sealed IS trade ownership")
        trades = whole.trades
        if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] <= trades["exit_date"].shift()).any():
            raise ValueError("expected one fixed contract without overlapping trades")
    oos_results = tuple(wave13._split_result(result, *OOS) for result in combined)
    after = summarize_backtests(holdout, *oos_results, COSTS, total, capital=capital)
    metrics = summarize_backtests(full, *combined, COSTS, total, capital=capital)
    pf_retention, return_retention = (_retention(after[key], before[key]) for key in ("pf", "annual_return"))
    metrics.update(parameters=asdict(config), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(audited_is, is_results[0]), out_of_sample=_sample(after, oos_results[0]),
        is_gate_passed=True, pf_retention=pf_retention, return_retention=return_retention,
    ))
    states, gates, verdict = evaluate(metrics)
    python_passes = sum(state == "pass" for gate, state in gates.items() if gate != "4_qc_reproduction")
    tradeify = _tradeify(combined[0])
    targets = {
        "IS and OOS DD each ≤18%, recovery each ≤180d":
            all(m["max_drawdown"] <= .18 and m["recovery_days"] <= 180 for m in (audited_is, after)),
        "OOS PF and annual return retention each ≥70%": pf_retention >= .70 and return_retention >= .70,
        "6/6 Python hard gates": python_passes == 6,
        "Tradeify 50K historical EOD check": tradeify["passed"],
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
        "", "One locked holdout evaluation (baseline and 2× cost stress); both sealed IS prefixes reproduced.",
        f"Python hard gates: {python_passes}/6; independent QuantConnect reproduction remains pending.",
        "", card.format_markdown().replace("# MNQ scorecard:", "## Combined MNQ scorecard:", 1),
        "## IS / OOS / combined comparison", "", "| Metric | IS | OOS | Combined |", "|:---|---:|---:|---:|",
        *[f"| {name} | " + " | ".join(values) + " |"
          for (name, *_), values in zip(IS_BARS, zip(*map(_rows, (audited_is, after, metrics))))],
        "", f"PF retention: {pf_retention:.4%}; annual-return retention: {return_retention:.4%}.",
        "", "## Wave 16 targets", "",
        *[f"- {name}: **{'Pass' if passed else 'Fail'}**." for name, passed in targets.items()],
        "", "## Tradeify 50K — historical EOD check", "",
        f"Max trailing EOD DD: ${tradeify['max_eod_dd_usd']:,.2f} on {tradeify['max_eod_dd_day']} "
        f"(limit $2,000); worst session: ${tradeify['worst_day_usd']:,.2f} on {tradeify['worst_day']}. "
        f"Late or overnight exits: {tradeify['late_or_overnight']} (cutoff 16:40 ET).",
        "This does not model intraday liquidation or other Tradeify rules.",
    ])
    return lines + _correlations(combined[0], capital)


def run(root, report, ledger):
    configs = grid()
    if len(set(configs)) != len(configs) or len(configs) != N_WAVE:
        raise ValueError("expected ten distinct Wave 16 trials")
    ledger.seed_if_empty(history())
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(wave15.WAVE) != wave15.N_WAVE
            or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE)):
        raise ValueError("expected the intact M=357 ledger; Wave 16 must not be replayed")
    minutes, frames, rolls = _load_is(root)
    for frame in (minutes, *frames):
        wave13._check_dates(frame, IS)
    for trial, config in enumerate(configs, 1):
        ledger.record_wave(**_registration(WAVE, config, phase="sealed IS grid", trial=trial), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 16 IS registrations do not reconcile with the ledger")
    capital = yearly_capital(minutes)
    rows, best, locked = [], None, None
    for trial, config in enumerate(configs, 1):
        results = _replay(config, minutes, frames, rolls)
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = is_failures(metrics)
        rows.append((trial, config, metrics, failures))
        candidate = trial, config, metrics, results
        if best is None or metrics["return_drawdown"] > best[2]["return_drawdown"]:
            best = candidate
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = candidate
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)
    lines = _is_report(rows)
    trial, config, metrics, results = locked if locked is not None else best
    lines.extend(["", "Best IS trial by return/DD" + (" among passing trials." if locked else "; diagnostic only.")])
    lines.extend(_breakdown(trial, config, metrics, results[0], capital))
    if locked is None:
        lines.extend(["", "**淘汰 (Failed V1.2 IS Gate — OOS Sealed)** — 0/10 passed. No OOS, plateau, "
                      "combined hard-gate, Tradeify 50K, or QuantConnect results were evaluated."])
    else:
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        lines.extend(_certification(root, ledger, *locked, minutes, frames, rolls))
    output = "\n".join(lines) + "\n"
    report.write_text(output, encoding="utf-8")
    print(output, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
