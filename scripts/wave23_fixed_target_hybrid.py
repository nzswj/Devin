"""Run the sealed V1.2 screen for the Wave 23 fixed-target MNQ hybrid."""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import asdict, replace
import json
from pathlib import Path

import numpy as np
import pandas as pd

from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, is_passes_redlines, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import evaluate
from mnq_factory.strategies.fixed_target_hybrid import DRIVE, FADE, FLAT, FixedTargetHybrid1m
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave13_three_engine_arbiter as shared
from scripts import wave22_ct_stop_tightening as prior


WAVE = "wave23-fixed-target-hybrid"
PLATEAU_WAVE = f"{WAVE}-plateau"
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave23_fixed_target_hybrid_v12_scorecard.md"
PRIOR_M, GRID_LIMIT, WAVE_LIMIT = 437, 4, 8
AXES = ("fade_stop_buffer_atr", "drive_min_body")
TRIALS = tuple(FixedTargetHybrid1m(fade_stretch=stretch, drive_min_body=body)
               for stretch in (2.0, 2.5) for body in (.65, .75))
IS_BARS = (
    ("Annualized simple net return (monthly)", "≥22% (≥1.8%)", (("annual_return", ".6%", .22, True),
                                                               ("monthly_return", ".6%", .018, True))),
    ("Maximum drawdown", "≤20%", (("max_drawdown", ".6%", .20, False),)),
    ("Return / drawdown", "≥1.30", (("return_drawdown", ".6f", 1.30, True),)),
    ("Profit factor (base / 2×)", "≥1.60 / ≥1.35", (("pf", ".6f", 1.60, True), ("stress_pf", ".6f", 1.35, True))),
    ("Daily-equity Sharpe", "≥1.00", (("sharpe", ".6f", 1., True),)),
    ("Deflated Sharpe", "≥0.80", (("dsr", ".6f", .80, True),)),
    ("Longest recovery", "≤180 days", (("recovery_days", "d", 180, False),)),
    ("Mean trade net / round-trip cost", "≥4×", (("trade_cost_multiple", ".6f", 4., True),)),
    ("Sample (trades / years / 2020 and 2022)", "≥250 / ≥5 / yes", (("trade_count", "d", 250, True),
        ("years_elapsed", ".6f", 5., True), ("includes_2020_and_2022", "", True, True))),
    ("Annual stability (profitable / loss streak / ex-best)", "≥70% / <2 / >0", (
        ("profitable_year_fraction", ".6%", .70, True), ("consecutive_losing_years", "d", 1, False),
        ("without_best_year", ".6%", 0., True))),
)


def history():
    strategy = shared.grid()[0].name
    return (
        *prior.history(),
        dict(wave_id=prior.WAVE, strategy=strategy, trials=prior.N_WAVE, notes="PR #48: sealed IS grid"),
        dict(wave_id=prior.PLATEAU_WAVE, strategy=strategy, trials=18, notes="PR #48: Trial 02 IS plateau"),
    )


def _prior_counts():
    entries = history()
    expected = Counter()
    for entry in entries:
        expected[entry["wave_id"]] += entry["trials"]
    return entries, expected


def _trial_notes(trial, config):
    return dict(phase="sealed IS grid", trial=trial, parameters=asdict(config))


def register(ledger):
    entries, expected = _prior_counts()
    ledger.seed_if_empty(entries)
    if ledger.total_trials != PRIOR_M or any(ledger.wave_trials(wave) != n for wave, n in expected.items()):
        raise ValueError(f"expected an intact M={PRIOR_M} ledger; Wave 23 cannot be replayed")
    for trial, config in enumerate(TRIALS, 1):
        notes = json.dumps(_trial_notes(trial, config), sort_keys=True)
        ledger.record_wave(WAVE, config.name, 1, notes, wave_limit=GRID_LIMIT)
    return ledger.total_trials


def _registered_is_total(ledger):
    _, prior_counts = _prior_counts()
    entries = json.loads(ledger.path.read_text(encoding="utf-8"))
    expected = [_trial_notes(trial, config) for trial, config in enumerate(TRIALS, 1)]
    registered = [json.loads(row["notes"]) for row in entries
                  if row["wave_id"] == WAVE and row["trials"] == 1 and row["strategy"] == TRIALS[0].name]
    counts = Counter()
    for row in entries:
        counts[row["wave_id"]] += row["trials"]
    if (registered != expected or counts != prior_counts | Counter({WAVE: GRID_LIMIT})
            or ledger.path.with_name(f"{ledger.path.name}.{WAVE}-oos-lock.json").exists()):
        raise ValueError("expected the original Wave 23 registrations with the holdout still sealed")
    return sum(counts.values())


def _meets(metrics, checks):
    for key, _, limit, minimum in checks:
        value = metrics[key]
        if value is None or not (value >= limit if minimum else value <= limit):
            return False
        if key == "without_best_year" and value <= 0:
            return False
    return True


def _is_checks(metrics):
    return {
        **{label: _meets(metrics, checks) for label, _, checks in IS_BARS},
        "V1.2 redlines": is_passes_redlines(metrics)[0],
        "Cost doubling veto": metrics["stress_pf"] >= 1.30 and metrics["stress_net_usd"] > 0,
        "Winner trim veto": metrics["trimmed"]["pf"] >= 1.10 and metrics["trimmed"]["net_usd"] > 0,
        "Registration veto": (metrics["total_trials"] or 0) >= PRIOR_M + GRID_LIMIT,
    }


def _replay(config, minutes, bars, rolls, capital, costs):
    result = config.replay(minutes, bars, config.prepare(bars), rolls, costs, capital=capital)
    trades = result.trades
    entered = trades["entry_date"].dt.tz_convert(EXCHANGE_TZ)
    exited = trades["exit_date"].dt.tz_convert(EXCHANGE_TZ)
    if ((exited.dt.time > FLAT) | (exited.dt.date != entered.dt.date)).any():
        raise ValueError("trade held beyond its ET session cutoff")
    if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] < trades["exit_date"].shift()).any():
        raise ValueError("trade violated single-slot accounting")
    remaining_loss_fills = trades["net_pnl"].lt(0).groupby(entered.dt.date).cumsum().groupby(entered.dt.date).shift()
    if remaining_loss_fills.gt(0).any():
        raise ValueError("trade opened after a realized net loss in the session")
    np.testing.assert_allclose(trades["net_pnl"].sum(), result.daily_pnl.sum(), atol=1e-7)
    return result


def _results(config, minutes, bars, rolls, capital):
    return tuple(_replay(config, minutes, bars, rolls, capital, costs)
                 for costs in (shared.COSTS, shared.COSTS.doubled()))


def _screen_report(rows, total, replay_registered=False):
    lines = [
        "# Wave 23 — fixed-target VWAP fade + opening drive, V1.2",
        "",
        f"Sealed IS: {shared.IS[0]} through {shared.IS[1]}. **N_wave = {len(rows)}; cumulative M = {PRIOR_M} → {total}.**",
        "One MNQ, 5m signals aggregated from raw 1m, resting 1m brackets, with targets already reached at the open "
        "filled at the opening price before intrabar checks; stop-first when intrabar touch order is ambiguous. "
        "16:40 ET flat, 1 net loss halts both legs. Base costs: $0.62 commission and one tick slippage per side. "
        "Stops are capped at 1.5% of yearly B including modeled costs at the stop (gaps can exceed it).",
        "B uses the prior year-end raw close (first available raw open for 2020), × $2/point × 20%; "
        "P&L and drawdown are stitched without compounding; Sharpe uses daily equity.",
        "",
        "The 5-year V1.2 pass bar is not relaxed to fit four years of sealed IS. Plateau and OOS "
        "retention cannot be observed in the initial screen; both are required for full certification.",
        "",
        "| Trial | Fade stretch | Drive body/range min | Fade fills | Drive fills |",
        "|---:|---:|---:|---:|---:|",
    ]
    if replay_registered:
        lines[3:3] = [
            "The same four preregistered configurations were replayed after correcting fixed-target fills "
            f"at the opening price. No new trials were registered; cumulative M remains {total}.",
            "",
        ]
    for trial, config, m in rows:
        lines.append(f"| {trial:02d} | {config.fade_stretch:.2f} | {config.drive_min_body:.2f} | "
                     f"{m['fills'][FADE]} | {m['fills'][DRIVE]} |")
    lines += ["", "| V1.2 bar | Threshold | " + " | ".join(f"Trial {i:02d}" for i, _, _ in rows) + " |",
              "|:---|:---|" + "---:|" * len(rows)]

    def row(label, threshold, values):
        lines.append("| " + " | ".join([label, threshold, *values]) + " |")

    def state(flag):
        return "pass" if flag else "**fail**"

    for label, threshold, checks in IS_BARS:
        values = []
        for _, _, m in rows:
            numbers = " / ".join(shared._number(m[key], fmt) for key, fmt, _, _ in checks)
            values.append(f"{numbers} ({state(_meets(m, checks))})")
        row(label, threshold, values)
    row("Parameter plateau", "≥70% at PF ≥1.30; not isolated", ["Not run"] * len(rows))
    row("OOS / forward", "PF and annual return each ≥70% of IS", ["Not run"] * len(rows))
    row("Redlines", "None crossed", [", ".join(is_passes_redlines(m)[1]) or "pass" for _, _, m in rows])
    row("Hard veto 1: cost doubling", "PF ≥1.30 and net >$0", [
        f"PF {m['stress_pf']:.6f}, net ${m['stress_net_usd']:,.2f} ({state(_is_checks(m)['Cost doubling veto'])})"
        for _, _, m in rows])
    row("Hard veto 2: trim top 2% (min. 5)", "PF ≥1.10 and net >$0", [
        f"{m['trimmed']['removed']} removed; PF {m['trimmed']['pf']:.6f}, "
        f"net ${m['trimmed']['net_usd']:,.2f} ({state(_is_checks(m)['Winner trim veto'])})" for _, _, m in rows])
    for label, limit in (("3: B normalization / daily Sharpe", "Required"),
                         ("5: fixed one contract", "Required"), ("7: trial registration", "Cumulative M")):
        row(f"Hard veto {label}", limit, ["pass"] * len(rows))
    row("Hard veto 4: QuantConnect", "Independent reproduction", ["Not run"] * len(rows))
    row("Hard veto 6: parameter plateau", "Non-isolated", ["Not run"] * len(rows))
    row("Win rate", "Wave target ≥50%", [f"{m['win_rate']:.6%} ({state(m['win_rate'] >= .50)})" for _, _, m in rows])
    row("Winner-trim PF", "Wave target ≥1.30", [f"{m['trimmed']['pf']:.6f} "
        f"({state(m['trimmed']['pf'] >= 1.30)})" for _, _, m in rows])
    row("Max DD", "Wave target ≤15%", [f"{m['max_drawdown']:.6%} "
        f"({state(m['max_drawdown'] <= .15)})" for _, _, m in rows])
    row("Recovery", "Wave target ≤120 days", [f"{m['recovery_days']} "
        f"({state(m['recovery_days'] <= 120)})" for _, _, m in rows])
    lines += ["", "| Year | B (USD) | " + " | ".join(f"Trial {i:02d}" for i, _, _ in rows) + " |",
              "|---:|---:|" + "---:|" * len(rows)]
    for annual in zip(*(m["annual"] for _, _, m in rows)):
        row(str(annual[0]["year"]), f"${annual[0]['capital_usd']:,.2f}",
            [f"{year['return']:.6%}" for year in annual])
    return "\n".join(lines) + "\n"


def _certify(root, ledger, trial, config, before, baseline, minutes, rolls, capital):
    if not all(_is_checks(before).values()):
        raise ValueError("Wave 23 certification requires all measurable IS bars to pass")
    selection_m = ledger.total_trials
    if ledger.wave_trials(WAVE) + 2 * len(AXES) > WAVE_LIMIT:
        raise ValueError("Wave 23 IS trials, including plateau, would exceed the eight-trial limit")
    plateau, neighbors = shared._plateau(
        config, trial, minutes, rolls, ledger, axes=AXES, plateau_wave=PLATEAU_WAVE,
    )
    total = ledger.total_trials
    audited = dict(before, total_trials=total, dsr=deflated_sharpe(daily_returns(baseline, capital), total))
    lines = [
        "", f"Locked Trial {trial:02d}; ±20% IS axial plateau, M = {selection_m} → {total}.",
        "Perturbations apply to the fade stop buffer and breakout body ratio. The required stretch range "
        "and fixed target R bands are held to their design constraints.",
        "", "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
        *[f"| {axis} | {factor:g} | {value:g} | {pf:.6f} |" for axis, factor, value, pf in neighbors],
    ]
    if not all(_is_checks(audited).values()) or plateau["isolated"] or plateau["fraction_pf_130"] < .70:
        return "\n".join([*lines, "", "**淘汰 — audited IS or plateau failed; OOS not evaluated.**", ""])
    lock = ledger.path.with_name(f"{ledger.path.name}.{WAVE}-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=asdict(config), M=total, holdout=list(map(str, shared.OOS))), file)
    full, rolls = shared._holdout_data(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, shared.OOS))]
    shared._check_dates(holdout, shared.OOS)
    full_capital = yearly_capital(full)
    pd.testing.assert_series_equal(full_capital.loc[capital.index], capital)
    both = _results(config, full, aggregate_minutes(full, "5m"), rolls, full_capital)
    prefix = shared._split_result(both[0], *shared.IS)
    pd.testing.assert_frame_equal(prefix.trades, baseline.trades)
    pd.testing.assert_series_equal(prefix.daily_pnl, baseline.daily_pnl)
    if prefix.trade_engines != baseline.trade_engines:
        raise ValueError("combined replay altered the sealed IS owners")
    after_results = tuple(shared._split_result(result, *shared.OOS) for result in both)
    after = summarize_backtests(holdout, *after_results, shared.COSTS, total, capital=full_capital)
    combined = summarize_backtests(full, *both, shared.COSTS, total, capital=full_capital)
    pf, annual = (shared._retention(after[key], before[key]) for key in ("pf", "annual_return"))
    combined.update(plateau=plateau, oos=dict(in_sample=audited, out_of_sample=after, is_gate_passed=True,
                                             pf_retention=pf, return_retention=annual))
    states, gates, verdict = evaluate(combined)
    owners = pd.Series(both[0].trade_engines, index=both[0].trades.index)
    trades = both[0].trades
    days = trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None).dt.normalize()
    legs = {name: trades["net_pnl"].where(owners.eq(name), 0).groupby(days).sum()
            .reindex(both[0].daily_pnl.index, fill_value=0) for name in (FADE, DRIVE)}
    np.testing.assert_allclose(sum(legs.values()), both[0].daily_pnl, atol=1e-8)
    corr = b_normalized_correlation(legs, full_capital)
    tradeify = shared.cert12._tradeify(both[0])
    if not is_passes_redlines(after)[0] or not tradeify["passed"]:
        verdict = "淘汰"
    lines += [
        "", f"**{verdict}**. OOS evaluated once for locked Trial {trial:02d}.",
        f"OOS PF retention: {pf:.6%}; OOS annual-return retention: {annual:.6%}.",
        f"Active-day B-normalized fade/drive r: {corr['active_day'].at[FADE, DRIVE]:.6f} "
        f"(n = {corr['active_day_counts'].at[FADE, DRIVE]}).",
        f"Tradeify 50K historical EOD check: {'pass' if tradeify['passed'] else 'fail'}; "
        f"trailing drawdown ${tradeify['max_eod_dd_usd']:,.2f} vs $2,000; "
        f"worst day ${tradeify['worst_day_usd']:,.2f}; late or overnight: {tradeify['late_or_overnight']}.",
        "", "| V1.2 metric | IS | OOS | Combined |", "|:---|---:|---:|---:|",
    ]
    for label, _, checks in IS_BARS:
        values = [" / ".join(shared._number(m[key], fmt) for key, fmt, _, _ in checks)
                  for m in (audited, after, combined)]
        lines.append("| " + " | ".join([label, *values]) + " |")
    lines.extend(["", "Combined V1.2 bars: " + ", ".join(f"{key}: {v}" for key, v in states.items()),
                  "", "V1.2 gates: " + ", ".join(f"{key}: {v}" for key, v in gates.items()), ""])
    return "\n".join(lines)


def run(root, report, ledger, *, replay_registered=False):
    minutes, rolls = shared.wave12.load(root)
    shared._check_dates(minutes, shared.IS)
    total = _registered_is_total(ledger) if replay_registered else register(ledger)
    bars = aggregate_minutes(minutes, "5m")
    capital = yearly_capital(minutes)
    rows, locked = [], None
    for trial, config in enumerate(TRIALS, 1):
        baseline, stress = _results(config, minutes, bars, rolls, capital)
        metrics = summarize_backtests(minutes, baseline, stress, shared.COSTS, total, capital=capital)
        metrics.update(win_rate=float(baseline.trades["net_pnl"].gt(0).mean()), fills=Counter(baseline.trade_engines))
        rows.append((trial, config, metrics))
        passed = all(_is_checks(metrics).values())
        if passed and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, baseline
        print(f"Completed sealed IS trial {trial:02d}/{len(TRIALS)}: {'pass' if passed else 'fail'}", flush=True)

    report_text = _screen_report(rows, total, replay_registered)
    if locked is None:
        report_text += (
            f"\n**淘汰 — 0/{len(rows)} passed sealed IS. No 2024–2026 OOS data loaded or evaluated.** "
            f"No plateau, active-day correlation, Tradeify 50K certification or QC reproduction. M remains {total}.\n"
        )
    elif replay_registered:
        report_text += "\n**Corrective replay was IS-only; OOS remains sealed.**\n"
    else:
        report_text += _certify(root, ledger, *locked, minutes, rolls, capital)
    report.write_text(report_text, encoding="utf-8")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=shared.DATA)
    parser.add_argument("--trial-ledger", type=Path, default=shared.LEDGER.with_name("mnq_wave23_trial_ledger.json"))
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--replay-registered", action="store_true",
                        help="rerun only the existing sealed IS grid after an engine correction")
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger), replay_registered=args.replay_registered)


if __name__ == "__main__":
    main()
