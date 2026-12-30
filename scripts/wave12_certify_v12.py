"""Certify only the registered Wave 12 Trial 11, with one locked holdout run."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from datetime import date, timedelta
import json
from pathlib import Path

import numpy as np
import pandas as pd

from mnq_factory.data import contract_switches, session_dates
from mnq_factory.intraday import EXCHANGE_TZ, LocalFileProvider, aggregate_minutes, fetch_intraday
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, profit_factor, sharpe, summarize_backtests,
    yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.pr15_pr17_low_corr_arbiter import FLATTEN_AT, MOMENTUM
from mnq_factory.trial_ledger import TrialLedger

from scripts import wave12_pr37_dd_cap as wave
from scripts.wave11_track1_pr15_pr17_arbiter import _combine, _retention, _sample, _write_json, load_rolls


TRIAL = 11
LOCKED_M = 275
CONFIG = replace(wave.BASELINE, breakout_stop_atr=2.50, pullback_stop_atr=1.55, momentum_stop_atr=0.12)
PLATEAU_WAVE = "wave12-trial11-v12-plateau"
AXES = ("breakout_stop_atr", "pullback_stop_atr", "momentum_stop_atr", "vol_max", "momentum_stage_r")
HOLDOUT_START = date(2024, 1, 2)
HOLDOUT_MIN_END = date(2026, 11, 27)
TRADEIFY_CSV = Path(__file__).resolve().parents[1] / "mnq_factory" / "tradeify-v13-raw.csv"


def _validated_trial(path, ledger):
    report = json.loads(path.read_text(encoding="utf-8"))
    rows = [row for row in report["trials"] if row["trial"] == TRIAL]
    entries = json.loads(ledger.path.read_text(encoding="utf-8"))
    registered = [json.loads(entry["notes"]) for entry in entries
                  if entry.get("wave_id") == wave.WAVE and entry.get("trials") == 1
                  and entry.get("strategy") == CONFIG.name]
    expected = [dict(phase="IS grid", trial=i, parameters=asdict(config))
                for i, config in enumerate(wave.grid(), start=1)]
    if (len(rows) != 1 or registered != expected or ledger.total_trials != LOCKED_M
            or report["M"] != LOCKED_M or report["N_wave"] != len(expected)
            or report["oos_evaluated"] is not False):
        raise ValueError("expected the intact, sealed Wave 12 M=275 registration")
    row = rows[0]
    if row["parameters"] != asdict(CONFIG) or row["is_failures"] or wave.is_screen(row["metrics"]):
        raise ValueError("Trial 11 is not the registered IS-approved candidate")
    return row["metrics"]


def axial_neighbors():
    for key in AXES:
        for factor in (0.8, 1.2):
            value = round(getattr(CONFIG, key) * factor, 10)
            yield key, factor, value, replace(CONFIG, **{key: value})


def _plateau(minutes, signals, rolls, ledger):
    rows = []
    for key, factor, value, variant in axial_neighbors():
        ledger.record_wave(PLATEAU_WAVE, CONFIG.name, 1, json.dumps({
            "phase": "locked IS robustness only", "trial": TRIAL, "axis": key,
            "factor": factor, "parameters": asdict(variant),
        }, sort_keys=True), wave_limit=2 * len(AXES))
        orders, atr = variant.orders(signals)
        result = variant.replay(minutes, signals, orders, atr, rolls, wave.COSTS)
        rows.append(dict(axis=key, factor=factor, value=value, pf=profit_factor(result.trades["net_pnl"])))
        print(f"Completed IS plateau neighbor {len(rows)}/{2 * len(AXES)}", flush=True)
    return dict(neighbor_count=len(rows), neighbors=rows,
                fraction_pf_130=sum(row["pf"] >= 1.30 for row in rows) / len(rows),
                fraction_pf_140=sum(row["pf"] >= 1.40 for row in rows) / len(rows),
                isolated=not any(row["pf"] >= 1.30 for row in rows),
                no_axial_cliff=all(row["pf"] >= 1.30 for row in rows))


def _load_holdout(root):
    end = min(date(2026, 12, 31), date.today() - timedelta(days=1))
    provider = LocalFileProvider(root / "mnq_1m_2020_2026.csv.gz", timezone="UTC")
    return fetch_intraday(provider, wave.IS[0], end, "1m"), load_rolls(root)


def _holdout_results(full, rolls):
    is_end = pd.Timestamp(wave.IS[1])
    holdout = full.loc[session_dates(full) > is_end]
    sessions = session_dates(holdout)
    if holdout.empty or sessions[0].date() != HOLDOUT_START or sessions[-1].date() < HOLDOUT_MIN_END:
        raise ValueError(f"expected a holdout starting {HOLDOUT_START} and ending on or after {HOLDOUT_MIN_END}")
    signals = aggregate_minutes(full, "15m")
    orders, atr = CONFIG.orders(signals)
    holdout_signals = signals.loc[session_dates(signals) > is_end]
    idx = holdout_signals.index
    holdout_orders = {
        name: replace(order, entries=order.entries.loc[idx], risk_points=order.risk_points.loc[idx],
                      exits=None if order.exits is None else order.exits.loc[idx],
                      exit_if_unprofitable=None if order.exit_if_unprofitable is None
                      else order.exit_if_unprofitable.loc[idx])
        for name, order in orders.items()
    }
    return holdout, tuple(CONFIG.replay(holdout, holdout_signals, holdout_orders, atr.loc[idx], rolls, costs)
                          for costs in (wave.COSTS, wave.COSTS.doubled()))


def _daily_engines(result):
    trades = result.trades
    exits = trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    days = (exits + pd.Timedelta(hours=6)).dt.normalize()
    owners = pd.Series(result.trade_engines, index=trades.index).eq(MOMENTUM)
    return {name: trades["net_pnl"].where(mask, 0).groupby(days).sum().reindex(result.daily_pnl.index, fill_value=0)
            for name, mask in (("PR15", ~owners), ("PR17", owners))}


def _correlations(result, engines, capital, comparison):
    def pair(pnls, a, b):
        corrs = b_normalized_correlation(pnls, capital)
        value = corrs["active_day"].at[a, b]
        return dict(active_day_r=float(value) if np.isfinite(value) else None,
                    active_days=int(corrs["active_day_counts"].at[a, b]))

    output = dict(pr15_pr17=pair(engines, "PR15", "PR17"))
    if not comparison.is_file():
        output["tradeify_v13"] = dict(status="not available", file=comparison.name)
        return output
    raw = pd.read_csv(comparison, usecols=["session", "net_pnl"], parse_dates=["session"])
    daily = raw.groupby("session")["net_pnl"].sum().loc[result.daily_pnl.index[0]:result.daily_pnl.index[-1]]
    if daily.empty:
        output["tradeify_v13"] = dict(status="no date overlap", file=comparison.name)
    else:
        overlap = result.daily_pnl.loc[daily.index[0]:daily.index[-1]]
        output["tradeify_v13"] = dict(status="measured", file=comparison.name,
                                       **pair({"Trial11": overlap, "Tradeify": daily}, "Trial11", "Tradeify"))
    return output


def _tradeify(result):
    trades = result.trades
    entered = trades["entry_date"].dt.tz_convert(EXCHANGE_TZ)
    exited = trades["exit_date"].dt.tz_convert(EXCHANGE_TZ)
    flat = (exited.dt.time <= FLATTEN_AT) & (entered.dt.date == exited.dt.date)
    balance = result.daily_pnl.cumsum() + 50_000
    dd = balance.cummax().clip(lower=50_000) - balance
    return dict(flat_by_et=str(FLATTEN_AT), late_or_overnight=int((~flat).sum()), starting_usd=50_000,
                eod_limit_usd=2_000, max_eod_dd_usd=float(dd.max()), worst_day_usd=float(result.daily_pnl.min()),
                max_eod_dd_day=dd.idxmax().date().isoformat(),
                worst_day=result.daily_pnl.idxmin().date().isoformat(),
                passed=bool(flat.all() and dd.max() < 2_000))


def _verify_accounting(result, engines, capital, metrics):
    trades = result.trades
    one_slot = (trades["side"].isin((-1, 1)).all()
                and not (trades["entry_date"] < trades["exit_date"].shift()).any())
    if not one_slot:
        raise ValueError("expected non-overlapping fills for exactly one contract")
    np.testing.assert_allclose(engines["PR15"] + engines["PR17"], result.daily_pnl, atol=1e-8)
    np.testing.assert_allclose(sharpe(daily_returns(result, capital)), metrics["sharpe"])


def _write_report(work, full, before, after, metrics, frozen_dsr, correlations, tradeify):
    statuses, gates, verdict = evaluate(metrics)
    sessions = session_dates(full)
    switches = contract_switches(full)
    card = Scorecard(CONFIG.name, sessions[0].date(), sessions[-1].date(), len(full),
                     full["source"].value_counts().to_dict(), wave.COSTS, metrics, statuses, gates, verdict, None,
                     "1m", sessions.nunique(), full.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    _write_json(work / "certification.json", dict(card.to_dict(), locked_trial=TRIAL, locked_m=LOCKED_M,
                dsr_at_locked_m=frozen_dsr, is_metrics=before, oos_metrics=after, oos_evaluations=1,
                correlation=correlations, tradeify_50k=tradeify))
    lines = [card.format_markdown(), "## Locked Trial 11 — slice scorecards", "",
             f"Locked IS selection count: **M={LOCKED_M}**. The ten predeclared IS axial robustness runs "
             f"were not used for selection and bring the audited cumulative count to **M={metrics['total_trials']}**.",
             "", "| Metric | IS | OOS | Combined |", "|---|---:|---:|---:|"]
    for label, key, fmt in (
        ("Annual return", "annual_return", ".2%"), ("Max DD", "max_drawdown", ".2%"),
        ("R/DD", "return_drawdown", ".3f"), ("PF", "pf", ".3f"), ("2× PF", "stress_pf", ".3f"),
        ("Daily Sharpe", "sharpe", ".3f"), ("DSR (locked M=275)", "dsr", ".4f"),
        ("Longest recovery, days", "recovery_days", "d"), ("Mean trade / RT cost", "trade_cost_multiple", ".2f"),
        ("Trades", "trade_count", "d"), ("Years elapsed", "years_elapsed", ".2f"),
        ("Profitable years", "profitable_year_fraction", ".2%"), ("Worst year", "worst_year_return", ".2%"),
    ):
        values = [frozen_dsr[k] for k in ("is", "oos", "full")] if key == "dsr" else [m[key] for m in (before, after, metrics)]
        lines.append(f"| {label} | " + " | ".join("—" if x is None else format(x, fmt) for x in values) + " |")
    plat = metrics["plateau"]
    corr = correlations["pr15_pr17"]
    external = correlations["tradeify_v13"]
    lines.extend(["", "## ±20% IS-only axial plateau", "", "| Axis | Factor | Value | PF |", "|---|---:|---:|---:|"])
    for row in plat["neighbors"]:
        lines.append(f"| {row['axis']} | {row['factor']:.1f} | {row['value']:g} | {row['pf']:.4f} |")
    lines.extend([
        "", "## B-normalized active-day correlation", "",
        f"PR #15 vs PR #17: r={corr['active_day_r']}, n={corr['active_days']} days with nonzero P&L in either engine.",
        (f"Trial 11 vs `{external['file']}`: r={external['active_day_r']}, n={external['active_days']}."
         if external["status"] == "measured" else f"`{external['file']}`: {external['status']}; not scored."),
        "", "## Tradeify 50K — historical 1 MNQ check", "",
        f"**{'Pass' if tradeify['passed'] else 'Fail'}** against the requested flat-time and EOD trailing-DD checks. "
        f"Late or overnight exits: {tradeify['late_or_overnight']} (cutoff {tradeify['flat_by_et']} ET). "
        f"Maximum EOD trailing DD: ${tradeify['max_eod_dd_usd']:,.2f} on {tradeify['max_eod_dd_day']} "
        f"against the ${tradeify['eod_limit_usd']:,.0f} limit. "
        f"Worst session: ${tradeify['worst_day_usd']:,.2f} on {tradeify['worst_day']}.",
        "EOD drawdown is measured from the running EOD balance high, including $50,000 starting equity. "
        "This does not model intraday liquidation or other Tradeify program rules.", "",
    ])
    (work / "certification.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"V1.2 verdict: {verdict}; OOS evaluations: 1; report: {work / 'certification.md'}")


def run(root, work, ledger, comparison=TRADEIFY_CSV):
    lock = ledger.path.with_name(ledger.path.name + ".wave12-oos-lock.json")
    if lock.exists():
        raise ValueError("Trial 11 OOS lock already exists; do not repeat holdout evaluation")
    expected = _validated_trial(work / "is-scorecard.json", ledger)
    minutes, rolls = wave.load(root)
    signals = aggregate_minutes(minutes, "15m")
    orders, atr = CONFIG.orders(signals)
    before_results = tuple(CONFIG.replay(minutes, signals, orders, atr, rolls, cost)
                           for cost in (wave.COSTS, wave.COSTS.doubled()))
    before = summarize_backtests(minutes, *before_results, wave.COSTS, LOCKED_M)
    if before != expected or wave.is_screen(before):
        raise ValueError("locked IS metrics do not reproduce the registry")
    plateau = _plateau(minutes, signals, rolls, ledger)
    final_m = ledger.total_trials
    if final_m != LOCKED_M + 2 * len(AXES):
        raise ValueError("axial trial registrations do not reconcile")
    before_capital = yearly_capital(minutes)
    final_is_dsr = deflated_sharpe(daily_returns(before_results[0], before_capital), final_m)
    if wave.is_screen(dict(before, dsr=final_is_dsr)):
        raise ValueError("locked Trial 11 no longer passes IS at the audited cumulative count")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=TRIAL, parameters=asdict(CONFIG), locked_M=LOCKED_M, cumulative_M=final_m,
                       holdout_start=HOLDOUT_START.isoformat(), holdout_min_end=HOLDOUT_MIN_END.isoformat()),
                  file, indent=2)
    full, rolls = _load_holdout(root)
    holdout, after_results = _holdout_results(full, rolls)
    combined = tuple(_combine(before, after) for before, after in zip(before_results, after_results))
    capital = yearly_capital(full)
    if not capital.loc[before_capital.index].equals(before_capital):
        raise ValueError("full release changed the annual benchmarks of the sealed IS slice")
    after = summarize_backtests(holdout, *after_results, wave.COSTS, final_m, capital=capital)
    metrics = summarize_backtests(full, *combined, wave.COSTS, final_m, capital=capital)
    frozen = {"is": before["dsr"], **{k: deflated_sharpe(daily_returns(r, capital), LOCKED_M)
                                    for k, r in (("oos", after_results[0]), ("full", combined[0]))}}
    metrics.update(parameters=asdict(CONFIG), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(dict(before, dsr=final_is_dsr, total_trials=final_m), before_results[0]),
        out_of_sample=_sample(after, after_results[0]), is_gate_passed=True,
        pf_retention=_retention(after["pf"], before["pf"]),
        return_retention=_retention(after["annual_return"], before["annual_return"]),
    ))
    engines = _daily_engines(combined[0])
    _verify_accounting(combined[0], engines, capital, metrics)
    _write_report(work, full, before, after, metrics, frozen,
                  _correlations(combined[0], engines, capital, comparison), _tradeify(combined[0]))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--data", type=Path, default=wave.DATA)
    parser.add_argument("--trial-ledger", type=Path, default=wave.LEDGER)
    args = parser.parse_args()
    run(args.data, args.work, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
