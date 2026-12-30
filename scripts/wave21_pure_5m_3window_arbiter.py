"""Screen eight pure 5m session-runner configurations; certify at most one."""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import asdict
from itertools import product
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
    b_normalized_correlation, daily_returns, deflated_sharpe, sharpe, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.session_runner_arbiter import SLEEVES, SessionRunnerArbiter1m
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_certify_v12 as cert12
from scripts import wave13_three_engine_arbiter as wave13
from scripts import wave20_symmetric_daily_ema_gate as wave20
from scripts.wave11_track1_pr15_pr17_arbiter import _retention, _sample


WAVE = "wave21-pure-5m-3window-arbiter"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 343, 8, 351
IS, OOS, COSTS = wave13.IS, wave13.OOS, wave13.COSTS
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave21_pure_5m_3window_arbiter_scorecard.md"
AXES = ("macro_min_efficiency", "power_min_efficiency", "new_sleeves_stop_atr_mult", "new_sleeves_trail_atr_mult")


def grid():
    return tuple(SessionRunnerArbiter1m(macro, power, stop)
                 for macro, power, stop in product((.55, .64), (.55, .64), (1.25, 1.55)))


def history():
    return (*wave20.history(), dict(wave_id=wave20.WAVE, strategy=wave20.ThreeEngineArbiter1m.name,
                                   trials=wave20.N_WAVE, notes="PR #46: four sealed Wave 20 IS trials"))


def _register(ledger, configs):
    entries = history()
    expected = Counter()
    for entry in entries:
        expected[entry["wave_id"]] += entry["trials"]
    ledger.seed_if_empty(entries)
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE)
            or any(ledger.wave_trials(wave_id) != count for wave_id, count in expected.items())):
        raise ValueError("expected the intact M=343 ledger; Wave 21 must not be replayed")
    if len(configs) != N_WAVE or len(set(configs)) != N_WAVE:
        raise ValueError("expected eight distinct Wave 21 trials")
    for trial, config in enumerate(configs, 1):
        notes = dict(phase="sealed IS grid", trial=trial, parameters=asdict(config))
        ledger.record_wave(WAVE, config.name, 1, json.dumps(notes, sort_keys=True), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 21 IS trial registrations do not reconcile")


def _is_report(rows):
    lines = [
        "# Wave 21 — Pure 5m three-window session-runner arbiter, V1.2", "",
        f"Sealed IS sessions: {IS[0]}–{IS[1]}; release holdout: {OOS[0]}–{OOS[1]}. "
        f"Cumulative M: {PRIOR_M} → {LOCKED_M} before selection.", "",
        "One MNQ on raw 1m Bar Magnifier fills, 5m signals derived from 1m. No PR #15 or PR #17 sleeves. "
        "Costs: $0.62 commission and one tick per side. Annual B and daily-equity Sharpe follow V1.2.", "",
        "Macro: 08:30–08:45 ET range. Cash open: locked PR #36 Trial 08. Power: 12:00–13:45 ET range "
        "with causal 09:30 ET RTH VWAP alignment. One loss halts all sleeves for the session; "
        "initial stop distance is capped at 2% of B; positions flatten at 16:40 ET.", "",
        "The twelve IS bars match Wave 20. The ≥250-trade/≥5-year sample, plateau and OOS retention bars "
        "belong to full certification, not the four-year IS screen.", "",
        "| Trial | Macro eff | Power eff | New-sleeve stop ATR | New-sleeve trail ATR | Ann | Max DD | R/DD | "
        "PF | 2× PF | Daily Sharpe | DSR | Recovery | Mean trade / cost | Trades | Profitable years | "
        "Consecutive losing years | IS verdict |",
        "|" + "---:|" * (5 + len(wave13.IS_BARS)) + ":---|",
        "| Gate | — | — | — | — | " + " | ".join(limit for _, limit, _, _, _ in wave13.IS_BARS) + " | — |",
    ]
    for trial, config, metrics, failures in rows:
        params = [f"{getattr(config, axis):.2f}" for axis in AXES]
        values = [wave13._number(metrics[key], fmt) for key, _, _, _, fmt in wave13.IS_BARS]
        verdict = "Fail: " + ", ".join(failures) if failures else "Pass"
        lines.append("| " + " | ".join([f"{trial:02d}", *params, *values, verdict]) + " |")
    return "\n".join(lines) + "\n"


def _correlations(result, capital):
    exits = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    days = (exits + pd.Timedelta(hours=6)).dt.normalize()
    owners = pd.Series(result.trade_engines, index=result.trades.index, dtype=str)
    pnl = {name: result.trades["net_pnl"].where(owners.eq(name), 0).groupby(days).sum()
           .reindex(result.daily_pnl.index, fill_value=0.) for name in SLEEVES}
    np.testing.assert_allclose(sum(pnl.values()), result.daily_pnl, atol=1e-8)
    return b_normalized_correlation(pnl, capital)


def _matrix(matrix, fmt):
    return [
        "| Sleeve | " + " | ".join(SLEEVES) + " |",
        "|:---|" + "---:|" * len(SLEEVES),
        *["| " + name + " | " + " | ".join(wave13._number(None if pd.isna(value) else value, fmt)
                                          for value in matrix.loc[name]) + " |" for name in SLEEVES],
    ]


def _certify(root, ledger, lock, trial, config, before, is_results, minutes, rolls, is_capital):
    plateau, neighbors = wave13._plateau(config, trial, minutes, rolls, ledger, axes=AXES, wave_id=PLATEAU_WAVE)
    total = ledger.total_trials
    if total != LOCKED_M + len(neighbors):
        raise ValueError("axial registrations do not reconcile with the ledger")
    audited_is = dict(before, dsr=deflated_sharpe(daily_returns(is_results[0], is_capital), total),
                      total_trials=total)
    if failures := wave13.is_failures(audited_is):
        return ("\n**淘汰 — audited IS failed:** " + ", ".join(failures)
                + f". DSR {wave13._number(audited_is['dsr'], '.4f')} at M={total}. No OOS evaluation.\n")

    with lock.open("x", encoding="utf-8") as output:
        json.dump(dict(trial=trial, parameters=asdict(config), selection_M=LOCKED_M,
                       cumulative_M=total, holdout=[str(day) for day in OOS]), output, indent=2)
    full, full_rolls = wave13._holdout_data(root)
    holdout = full.loc[full["session"].between(*map(pd.Timestamp, OOS))]
    wave13._check_dates(holdout, OOS)
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[is_capital.index], is_capital)
    signals = config.prepare(full)
    combined = tuple(config.replay(full, signals, full_rolls, cost) for cost in (COSTS, COSTS.doubled()))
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
    metrics.update(parameters=asdict(config), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(audited_is, is_results[0]), out_of_sample=_sample(after, after_results[0]),
        is_gate_passed=True, pf_retention=pf_retention, return_retention=return_retention,
    ))
    trades = combined[0].trades
    if (not set(combined[0].trade_engines).issubset(SLEEVES) or not trades["side"].isin((-1, 1)).all()
            or (trades["entry_date"] < trades["exit_date"].shift()).any()):
        raise ValueError("positions violated fixed one-contract sleeve accounting")
    np.testing.assert_allclose(sharpe(daily_returns(combined[0], capital)), metrics["sharpe"])
    corr = _correlations(combined[0], capital)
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
    return "\n".join([
        "", f"Locked **Trial {trial:02d}**, highest IS R/DD among passing trials; one OOS evaluation. "
        f"Audited cumulative M: **{total}**.", "",
        card.format_markdown().replace("# MNQ scorecard:", "## Combined MNQ scorecard:", 1),
        "## IS / OOS / combined comparison", "", "| Metric | IS | OOS | Combined |", "|:---|---:|---:|---:|",
        *["| " + key + " | " + " | ".join(wave13._number(m[key], fmt) for m in (audited_is, after, metrics)) + " |"
          for key, _, _, _, fmt in wave13.IS_BARS], "",
        f"OOS targets: DD **{after['max_drawdown']:.2%}** (≤20%); PF retention **{pf_retention:.2%}** and "
        f"annual-return retention **{return_retention:.2%}** (both ≥70%). **{'Pass' if oos_target else 'Fail'}**.", "",
        "## ±20% IS axial plateau", "", "Only the listed axes vary; the Cash-Open Trial 08 is fixed.", "",
        "| Axis | Factor | Value | PF |", "|:---|---:|---:|---:|",
        *[f"| {axis} | {factor:g} | {value:g} | {pf:.4f} |" for axis, factor, value, pf in neighbors], "",
        "## Active-day B-normalized sleeve correlations (combined)", "",
        "Each pair uses sessions with nonzero P&L in either sleeve.", "",
        *_matrix(corr["active_day"], ".6f"), "", "Pairwise sample sizes:", "",
        *_matrix(corr["active_day_counts"], "d"), "",
        "## Tradeify 50K — historical EOD check", "",
        f"**{'Pass' if tradeify['passed'] else 'Fail'}**: max EOD trailing drawdown "
        f"${tradeify['max_eod_dd_usd']:,.2f} on {tradeify['max_eod_dd_day']} vs $2,000; "
        f"worst session ${tradeify['worst_day_usd']:,.2f} on {tradeify['worst_day']}; "
        f"{tradeify['late_or_overnight']} late or overnight exits (16:40 ET cutoff). "
        "This does not model intraday liquidation or other Tradeify rules.", "",
    ])


def run(root, report, ledger):
    lock = ledger.path.with_name(ledger.path.name + f".{WAVE}-oos-lock.json")
    if lock.exists():
        raise ValueError("Wave 21 OOS is already locked")
    minutes, rolls = wave13.wave12.load(root)
    wave13._check_dates(minutes, IS)
    capital = yearly_capital(minutes)
    configs = grid()
    _register(ledger, configs)
    rows, locked = [], None
    for trial, config in enumerate(configs, 1):
        signals = config.prepare(minutes)
        results = tuple(config.replay(minutes, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = wave13.is_failures(metrics)
        rows.append((trial, config, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)

    text = _is_report(rows)
    if locked is None:
        text += ("\n**淘汰 — 0/8 passed IS. No Wave 21 OOS evaluation.** Plateau, combined Python hard gates, "
                 f"sleeve correlations, Tradeify 50K and QuantConnect were not evaluated. M remains {LOCKED_M}.\n")
    else:
        report.write_text(text, encoding="utf-8")
        text += _certify(root, ledger, lock, *locked, minutes, rolls, capital)
    report.write_text(text, encoding="utf-8")
    print(text, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=wave13.DATA)
    parser.add_argument("--trial-ledger", type=Path, default=wave13.LEDGER)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
