"""Screen eight Wave 17 IS trials and certify at most one on sealed holdout data."""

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
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, is_passes_redlines, profit_factor,
    summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, _json_value, evaluate
from mnq_factory.strategies.mtf_4sleeve_arbiter import (
    BREAKOUT, MACRO, MOMENTUM, OPENING, MultiTimeframe4SleeveArbiter1m,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave16_mtf_5m_15m_60m_arbiter as wave16
from scripts.wave11_track1_pr15_pr17_arbiter import _retention, _sample
from scripts.wave12_certify_v12 import _tradeify
from scripts.wave13_three_engine_arbiter import _check_dates, _split_result
from scripts.wave14_four_engine_arbiter import _fmt


IS, OOS, DATA, COSTS, LEDGER = wave16.IS, wave16.OOS, wave16.DATA, wave16.COSTS, wave16.LEDGER
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave17_mtf_4sleeve_arbiter_v12_scorecard.md"
WAVE = "wave17-mtf-4sleeve-arbiter"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 367, 8, 375
FAMILIES = {OPENING: "5m Opening", BREAKOUT: "15m Breakout", MOMENTUM: "15m Momentum", MACRO: "60m Macro"}
IS_BARS = (
    ("annual_return", "Ann", "≥22%", .22, True, ".6%"),
    ("max_drawdown", "Max DD", "≤20%", .20, False, ".6%"),
    ("return_drawdown", "R/DD", "≥1.30", 1.30, True, ".6f"),
    ("pf", "PF", "≥1.60", 1.60, True, ".6f"),
    ("stress_pf", "2× PF", "≥1.35", 1.35, True, ".6f"),
    ("sharpe", "Sharpe", "≥1.00", 1., True, ".6f"),
    ("dsr", "DSR(M)", "≥0.80", .80, True, ".6f"),
    ("recovery_days", "Recovery (days)", "≤180", 180, False, "d"),
    ("trade_cost_multiple", "Avg net / RT cost", "≥4.00", 4., True, ".6f"),
    ("trade_count", "Trades", "≥250", 250, True, "d"),
    ("profitable_year_fraction", "Profitable years", "≥70%", .70, True, ".6%"),
    ("trim_pf", "Trim PF", "≥1.10", 1.10, True, ".6f"),
    ("trim_net_usd", "Trim net (USD)", ">0", 0., True, ".2f"),
)


def grid():
    base = MultiTimeframe4SleeveArbiter1m()
    return (
        base,
        replace(base, max_losses_per_session=2),
        replace(base, priority=(OPENING, MOMENTUM, BREAKOUT, MACRO)),
        replace(base, max_stop_pct_of_B=.0175),
        replace(base, noise_mult=1.50),
        replace(base, noise_mult=1.50, max_losses_per_session=2),
        replace(base, stop_range_mult=.12),
        replace(base, noise_mult=1.45, stop_range_mult=.12, max_losses_per_session=2),
    )


def history():
    return (*wave16.history(), *(
        wave16._registration(wave16.WAVE, config, phase="sealed IS grid", trial=trial)
        for trial, config in enumerate(wave16.grid(), 1)
    ))


def _metric(metrics, name):
    if name in {"trim_pf", "trim_net_usd"}:
        return metrics["trimmed"]["pf" if name == "trim_pf" else "net_usd"]
    return metrics[name]


def is_failures(metrics):
    failures = []
    for name, _, _, threshold, minimum, _ in IS_BARS:
        value = _metric(metrics, name)
        if pd.isna(value) or (
            value <= threshold if name == "trim_net_usd" else (value < threshold if minimum else value > threshold)
        ):
            failures.append(name)
    failures.extend(name for name in is_passes_redlines(metrics)[1] if name not in failures)
    if not metrics["includes_2020_and_2022"]:
        failures.append("regime_coverage")
    if metrics["total_trials"] is None or metrics["total_trials"] < LOCKED_M:
        failures.append("trial_ledger")
    if not metrics["stress_net_usd"] > 0:
        failures.append("stress_net_usd")
    return failures


def _replay(config, minutes, frames, rolls):
    signals = config.prepare(*frames)
    return tuple(config.replay(minutes, signals, rolls, costs) for costs in (COSTS, COSTS.doubled()))


def _table_row(cells):
    return "| " + " | ".join(cells) + " |"


def _metric_cells(metrics):
    return [_fmt(_metric(metrics, name), fmt) for name, *_, fmt in IS_BARS]


def _settings(config):
    order = " > ".join(FAMILIES[name] for name in config.priority)
    return (f"{order}; {config.max_stop_pct_of_B:.2%}; {config.max_losses_per_session}; "
            f"{config.noise_mult:.2f}; {config.stop_range_mult:.2f}")


def _correlations(result, capital, span):
    exits = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    days = (exits + pd.Timedelta(hours=6)).dt.normalize()
    owners = pd.Series(result.trade_engines, index=result.trades.index, dtype=str)
    pnl = {family: result.trades["net_pnl"].where(owners.eq(engine), 0).groupby(days).sum()
           .reindex(result.daily_pnl.index, fill_value=0) for engine, family in FAMILIES.items()}
    np.testing.assert_allclose(sum(pnl.values()), result.daily_pnl, atol=1e-8)
    correlations = b_normalized_correlation(pnl, capital)
    labels = list(FAMILIES.values())
    lines = ["", f"### {span} active-day B-normalized sleeve correlations", "",
             "Realized arbiter fills; each pair uses days with nonzero P&L in either sleeve.",
             "Filled trades: " + ", ".join(f"{label} = {int(owners.eq(engine).sum())}"
                                          for engine, label in FAMILIES.items()) + "."]
    for key, heading, fmt in (("active_day", "Pearson r", ".6f"), ("active_day_counts", "Active days", "d")):
        lines.extend(["", _table_row([heading, *labels]), _table_row([":---", *(["---:"] * len(labels))])])
        lines.extend(_table_row([label, *(_fmt(value, fmt) for value in correlations[key].loc[label])])
                     for label in labels)
    return lines


def _plateau(ledger, trial, config, minutes, frames, rolls):
    variants = [
        (axis, factor, replace(config, **{axis: round(getattr(config, axis) * factor, 10)}))
        for axis in config.primary_params for factor in (.8, 1.2)
    ]
    for axis, factor, variant in variants:
        ledger.record_wave(**wave16._registration(
            PLATEAU_WAVE, variant, phase="locked IS axial robustness", trial=trial, axis=axis, factor=factor,
        ), wave_limit=len(variants))
    rows = []
    for axis, factor, variant in variants:
        result = variant.replay(minutes, variant.prepare(*frames), rolls, COSTS)
        rows.append((axis, factor, getattr(variant, axis), profit_factor(result.trades["net_pnl"])))
    passing = sum(pf >= 1.30 for _, _, _, pf in rows)
    return dict(neighbor_count=len(rows), fraction_pf_130=passing / len(rows),
                fraction_pf_140=sum(pf >= 1.40 for _, _, _, pf in rows) / len(rows),
                isolated=not passing, no_axial_cliff=passing == len(rows)), rows


def _certify(root, ledger, trial, config, before, is_results, minutes, frames, rolls):
    plateau, neighbors = _plateau(ledger, trial, config, minutes, frames, rolls)
    total = ledger.total_trials
    if total != LOCKED_M + len(neighbors):
        raise ValueError("axial registrations do not reconcile with the ledger")
    is_capital = yearly_capital(minutes)
    audited = dict(before, dsr=deflated_sharpe(daily_returns(is_results[0], is_capital), total), total_trials=total)
    lines = [
        "", "## Locked IS plateau (±20%)", "",
        f"Audited cumulative M: {total}; audited IS DSR: {_fmt(audited['dsr'], '.6f')}.",
        "Trial 09 sleeves, priority, loss limit and stop cap remain fixed.",
        "", "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
        *[f"| {axis} | {factor:g} | {value:g} | {pf:.6f} |" for axis, factor, value, pf in neighbors],
        "", f"PF ≥ 1.30: {plateau['fraction_pf_130']:.2%}; PF ≥ 1.40: {plateau['fraction_pf_140']:.2%}.",
    ]
    failures = is_failures(audited)
    if plateau["isolated"] or plateau["fraction_pf_130"] < .70:
        failures.append("parameter_plateau")
    if failures:
        return lines + ["", "**淘汰 (Failed audited V1.2 IS gate — OOS sealed):** " + ", ".join(failures) + "."]

    lock = ledger.path.with_name(ledger.path.name + ".wave17-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=asdict(config), selection_M=LOCKED_M, cumulative_M=total,
                       holdout=[str(day) for day in OOS]), file, indent=2)
    full, full_frames, full_rolls = wave16._load_holdout(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, OOS))]
    _check_dates(holdout, OOS)
    for frame in full_frames:
        _check_dates(frame, (IS[0], OOS[1]))
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[is_capital.index], is_capital)
    combined = _replay(config, full, full_frames, full_rolls)
    for whole, sealed in zip(combined, is_results):
        prefix = _split_result(whole, *IS)
        pd.testing.assert_frame_equal(prefix.trades, sealed.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, sealed.daily_pnl)
        if prefix.trade_engines != sealed.trade_engines:
            raise ValueError("continuous replay changed sealed IS trade ownership")
        trades = whole.trades
        if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] <= trades["exit_date"].shift()).any():
            raise ValueError("expected one fixed contract without overlapping trades")
    oos_results = tuple(_split_result(result, *OOS) for result in combined)
    after = summarize_backtests(holdout, *oos_results, COSTS, total, capital=capital)
    metrics = summarize_backtests(full, *combined, COSTS, total, capital=capital)
    pf_retention, return_retention = (_retention(after[key], before[key]) for key in ("pf", "annual_return"))
    metrics.update(parameters=asdict(config), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(audited, is_results[0]), out_of_sample=_sample(after, oos_results[0]),
        is_gate_passed=True, pf_retention=pf_retention, return_retention=return_retention,
    ))
    states, gates, verdict = evaluate(metrics)
    python_passes = sum(state == "pass" for gate, state in gates.items() if gate != "4_qc_reproduction")
    tradeify = _tradeify(combined[0])
    sessions = session_dates(full)
    switches = contract_switches(full)
    card = Scorecard(config.name, sessions[0].date(), sessions[-1].date(), len(full),
                     full["source"].value_counts().to_dict(), COSTS, metrics, states, gates, verdict, None,
                     "1m", sessions.nunique(), full.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    return lines + [
        "", f"One locked OOS evaluation ({OOS[0]}–{OOS[1]}; baseline and 2× costs); both IS prefixes reproduced.",
        f"Python hard gates: {python_passes}/6. Independent QuantConnect reproduction is pending.",
        "", card.format_markdown().replace("# MNQ scorecard:", "## Combined MNQ scorecard:", 1),
        "", "## IS / OOS / combined comparison", "", "| Metric | IS | OOS | Combined |", "|:---|---:|---:|---:|",
        *(_table_row([label, *values]) for (_, label, *_), values in
          zip(IS_BARS, zip(*map(_metric_cells, (audited, after, metrics))))),
        "", f"PF retention: {pf_retention:.6%}; annual-return retention: {return_retention:.6%}.",
        "", "## Tradeify 50K — historical EOD check", "",
        f"**{'Pass' if tradeify['passed'] else 'Fail'}**: max trailing EOD DD ${tradeify['max_eod_dd_usd']:,.2f} "
        f"on {tradeify['max_eod_dd_day']} (limit $2,000); worst session ${tradeify['worst_day_usd']:,.2f} "
        f"on {tradeify['worst_day']}; late or overnight exits: {tradeify['late_or_overnight']} (16:40 ET cutoff).",
        "This does not model intraday liquidation or other Tradeify rules.",
    ] + _correlations(combined[0], capital, "Combined")


def run(root, report, ledger):
    configs = grid()
    if len(configs) != N_WAVE or len(set(configs)) != N_WAVE:
        raise ValueError("expected eight distinct Wave 17 trials")
    ledger.seed_if_empty(history())
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(wave16.WAVE) != wave16.N_WAVE
            or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE)):
        raise ValueError("expected the intact M=367 ledger; Wave 17 must not be replayed")
    minutes, frames, rolls = wave16._load_is(root)
    for frame in (minutes, *frames):
        _check_dates(frame, IS)
    for trial, config in enumerate(configs, 1):
        ledger.record_wave(**wave16._registration(WAVE, config, phase="sealed IS grid", trial=trial), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 17 IS registrations do not reconcile with the ledger")

    capital = yearly_capital(minutes)
    lines = [
        "# Wave 17 — four-sleeve multi-timeframe MNQ arbiter, V1.2", "",
        f"Sealed IS: {IS[0]}–{IS[1]}. Selection trials: {N_WAVE}. Cumulative M: {PRIOR_M} → {LOCKED_M}.",
        "Locked Wave 16 Trial 09 sleeves plus PR #17 RTH momentum. Raw 1m fills; one MNQ; "
        "$0.62 commission and one tick of slippage per side. Returns, drawdown and daily Sharpe use annual B.",
        "Entry cutoff 16:25 ET (exclusive); flat 16:40 ET; roll sessions blacked out. "
        "Stop cap applies to initial distance, not realized gap losses or costs.",
        "The five-year sample and OOS retention are not provable from four-year IS and are not credited at selection.",
        "", "## Registered IS trials", "",
        "Settings: priority; stop cap; session loss limit; PR #17 noise multiplier; PR #17 stop-range multiplier.",
        "", _table_row(["Trial", "Settings", *(label for _, label, *_ in IS_BARS), "V1.2 IS verdict"]),
        _table_row(["---:", ":---", *(["---:"] * len(IS_BARS)), ":---"]),
        _table_row(["Gate", "—", *(threshold for _, _, threshold, *_ in IS_BARS), "—"]),
    ]
    best = locked = None
    passes = 0
    for trial, config in enumerate(configs, 1):
        results = _replay(config, minutes, frames, rolls)
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = is_failures(metrics)
        verdict = "Fail: " + ", ".join(failures) if failures else "Pass"
        lines.append(_table_row([f"T{trial:02d}", _settings(config), *_metric_cells(metrics), verdict]))
        candidate = trial, config, metrics, results
        if best is None or metrics["return_drawdown"] > best[2]["return_drawdown"]:
            best = candidate
        if not failures:
            passes += 1
            if locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]:
                locked = candidate
        print(f"Completed sealed IS trial T{trial:02d}/{N_WAVE}: {verdict}", flush=True)
    trial, config, metrics, results = locked or best
    lines.extend([
        "", f"## T{trial:02d} — highest IS return/DD" + (" among passing trials" if locked else " (diagnostic only)"),
        "", "Wave 17 IS goals (separate from the V1.2 gate):",
        *[f"- {name}: **{'Pass' if passed else 'Miss'}**." for name, passed in (
            ("Sharpe ≥1.90", metrics["sharpe"] is not None and metrics["sharpe"] >= 1.90),
            ("DSR ≥0.85 (stretch ≥0.95)", metrics["dsr"] is not None and metrics["dsr"] >= .85),
            ("Recovery ≤150 days", metrics["recovery_days"] <= 150),
            ("DD ≤16%", metrics["max_drawdown"] <= .16),
            ("PF ≥1.75", metrics["pf"] >= 1.75),
            ("Trim PF ≥1.25", metrics["trimmed"]["pf"] >= 1.25),
        )],
        "", "Full-precision IS metrics:", "", "```json",
        json.dumps(_json_value(metrics), ensure_ascii=False, indent=2, allow_nan=False), "```",
    ])
    lines.extend(_correlations(results[0], capital, "IS"))
    if locked is None:
        lines.extend(["", f"**淘汰 (Failed V1.2 IS gate — OOS sealed):** {passes}/{N_WAVE} passed. "
                      "No plateau, OOS, combined veto gates, Tradeify 50K or QuantConnect evaluation was performed."])
    else:
        lines.extend(["", f"**IS selection:** {passes}/{N_WAVE} passed; T{trial:02d} locked."])
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        lines.extend(_certify(root, ledger, trial, config, metrics, results, minutes, frames, rolls))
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
