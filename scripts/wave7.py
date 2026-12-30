"""Reproduce the Wave 7 IS selection or evaluate its frozen winner."""

import argparse
from dataclasses import asdict, dataclass, replace
from datetime import date
import json
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.intraday import LocalFileProvider, aggregate_minutes, fetch_intraday
from mnq_factory.metrics import (
    daily_returns, is_passes_redlines, parameter_variants, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.wave7_rth import Wave7Rth
from mnq_factory.trial_ledger import TrialLedger


@dataclass(frozen=True)
class Config:
    archetype: str
    stop_b_pct: float
    entry_scale: float
    reward_r: float


CENTERS = (Config("momentum", .0125, 1.0, 3), Config("compression", .0125, .50, 2))
AXES = ("stop_b_pct", "entry_scale")
COSTS = Costs()
IS = (date(2020, 1, 1), date(2023, 12, 31))
OOS = (date(2024, 1, 1), date(2026, 12, 31))
RELEASE_END = date(2026, 11, 26)


def grid():
    for center in CENTERS:
        params = {axis: getattr(center, axis) for axis in AXES}
        yield center, tuple(replace(center, **variant) for variant in parameter_variants(params, AXES))


def load(root, period):
    provider = LocalFileProvider(root / "mnq_1m_2020_2026.csv.gz")
    return fetch_intraday(provider, period[0], min(period[1], RELEASE_END), "1m")


def simulations(minutes, bars, rolls, config, capital):
    strategy = Wave7Rth(**asdict(config))
    return tuple(strategy.run(bars, rolls, costs, bars_1m=minutes, capital=capital)
                 for costs in (COSTS, COSTS.doubled()))


def ranking(m):
    ratios = (
        .20 / max(m["max_drawdown"], .0001), 180 / max(m["recovery_days"], 1),
        m["pf"] / 1.60, m["annual_return"] / .22, (m["sharpe"] or 0) / 1.0,
        m["stress_pf"] / 1.35, m["return_drawdown"] / 1.30,
    )
    return sum(r >= 1 for r in ratios), min(ratios), m["return_drawdown"]


def select(minutes, rolls, work, ledger):
    bars = aggregate_minutes(minutes, "5m")
    capital = yearly_capital(minutes)
    trials = []
    with (work / "is-trials.jsonl").open("x") as log:
        for center, neighbors in grid():
            for config in (center, *neighbors):
                ledger.record_wave("wave7", "wave7_rth", 1, json.dumps(asdict(config)))
                baseline, stress = simulations(minutes, bars, rolls, config, capital)
                metrics = summarize_backtests(minutes, baseline, stress, COSTS, None)
                row = dict(trial=len(trials) + 1, config=asdict(config), center=config == center, metrics=metrics)
                trials.append(row)
                print(json.dumps(row), file=log, flush=True)
                print(trial_line(row), flush=True)
        winner = max((row for row in trials if row["center"]), key=lambda row: ranking(row["metrics"]))
        with (work / "locked-winner.json").open("x") as lock:
            cumulative = ledger.total_trials
            json.dump(dict(trial=winner["trial"], config=winner["config"], n=len(trials), cumulative=cumulative), lock)
        print(f"Frozen IS winner: trial {winner['trial']}; wave trials={len(trials)}; cumulative M={cumulative}")


def trial_line(row):
    p, m = row["config"], row["metrics"]
    return (f"| {row['trial']} | {p['archetype']} | {p['stop_b_pct']:.2%} | {p['entry_scale']:.2f} | {p['reward_r']} | "
            f"{m['trade_count']} | {m['annual_return']:.2%} | {m['max_drawdown']:.2%} | {m['return_drawdown']:.3f} | "
            f"{m['pf']:.3f} | {m['stress_pf']:.3f} | {m['sharpe']:.3f} | {m['recovery_days']} |")


def plateau(trials, winner):
    params = winner["config"]
    neighbors = [r for r in trials if not r["center"] and r["config"]["archetype"] == params["archetype"]]
    pfs = [r["metrics"]["pf"] for r in neighbors]
    axial = [r["metrics"]["pf"] for r in neighbors if
             sum(r["config"][key] != params[key] for key in AXES) == 1]
    return dict(neighbor_count=len(pfs), fraction_pf_130=sum(pf >= 1.30 for pf in pfs) / len(pfs),
                fraction_pf_140=sum(pf >= 1.40 for pf in pfs) / len(pfs),
                isolated=not any(pf >= 1.30 for pf in axial),
                no_axial_cliff=all(pf >= 1.30 for pf in axial))


def combine(is_result, oos_result):
    return BacktestResult(pd.concat([is_result.trades, oos_result.trades], ignore_index=True),
                          pd.concat([is_result.daily_pnl, oos_result.daily_pnl]))


def slice_metrics(bars, m):
    return dict(m, start=bars.session.iloc[0].date().isoformat(),
                end=bars.session.iloc[-1].date().isoformat(), trades=m["trade_count"],
                pf=m["pf"], annual_return=m["annual_return"])


def drawdown_path(result, capital):
    returns = daily_returns(result, capital)
    equity = pd.concat([pd.Series(0., index=[returns.index[0] - pd.Timedelta(days=1)]), returns.cumsum()])
    trough = (equity.cummax() - equity).idxmax()
    peak = equity.loc[:trough].idxmax()
    recovery = equity.loc[trough:][equity.loc[trough:] >= equity.loc[peak]].index
    return dict(peak=str(peak.date()), trough=str(trough.date()),
                recovered=str(recovery[0].date()) if len(recovery) else None,
                interval_equity_change=float(equity.loc[trough] - equity.loc[peak]))


def evaluate_winner(root, is_minutes, rolls, work, ledger):
    locked = json.loads((work / "locked-winner.json").read_text())
    trials = [json.loads(line) for line in (work / "is-trials.jsonl").read_text().splitlines()]
    winner = trials[locked["trial"] - 1]
    if len(trials) != locked["n"] or winner["config"] != locked["config"] or not winner["center"]:
        raise ValueError("IS ledger does not match the frozen winner")
    cumulative = ledger.total_trials
    if cumulative < locked.get("cumulative", locked["n"]):
        raise ValueError("cumulative ledger is missing trials from the frozen IS selection")
    config = Config(**locked["config"])
    is_bars = aggregate_minutes(is_minutes, "5m")
    before, before_stress = simulations(is_minutes, is_bars, rolls, config, yearly_capital(is_minutes))
    before_m = summarize_backtests(is_minutes, before, before_stress, COSTS, cumulative)
    passed, failures = is_passes_redlines(before_m)
    if not passed:
        raise ValueError("OOS blocked by IS redlines: " + ", ".join(failures))
    with (work / "oos-result.json").open("x") as output:
        oos_minutes = load(root, OOS)
        full_minutes = pd.concat([is_minutes, oos_minutes])
        capital = yearly_capital(full_minutes)
        oos_bars = aggregate_minutes(oos_minutes, "5m")
        after, after_stress = simulations(oos_minutes, oos_bars, rolls, config, capital)
        full_bars = pd.concat([is_bars, oos_bars])
        full = combine(before, after)
        full_stress = combine(before_stress, after_stress)
        after_m = summarize_backtests(oos_minutes, after, after_stress, COSTS, cumulative, capital=capital)
        full_m = summarize_backtests(full_minutes, full, full_stress, COSTS, cumulative)
        full_m.update(parameters=locked["config"], registered_trials=cumulative, plateau=plateau(trials, winner),
                      oos=dict(in_sample=slice_metrics(is_bars, before_m), out_of_sample=slice_metrics(oos_bars, after_m),
                               is_gate_passed=True, is_redline_failures=[],
                               pf_retention=after_m["pf"] / before_m["pf"],
                               return_retention=after_m["annual_return"] / before_m["annual_return"]))
        statuses, gates, verdict = evaluate(full_m)
        card = Scorecard("wave7_rth", full_bars.session.iloc[0].date(), full_bars.session.iloc[-1].date(),
                         len(full_bars), full_bars.source.value_counts().to_dict(), COSTS, full_m, statuses, gates,
                         verdict, None, "5m", full_bars.session.nunique(),
                         is_bars.attrs["filtered_out_of_session"] + oos_bars.attrs["filtered_out_of_session"],
                         is_bars.attrs["roll_jumps"] + oos_bars.attrs["roll_jumps"])
        json.dump(dict(card=card.to_dict(), segments=[before_m, after_m, full_m],
                       oos_dd=drawdown_path(after, capital), full_dd=drawdown_path(full, capital)), output, indent=2)
    (work / "scorecard.md").write_text(card.format_markdown())
    print(card.format_markdown())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("select", "holdout"))
    parser.add_argument("data", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--trial-ledger", type=Path, required=True, help="shared cumulative trial ledger")
    args = parser.parse_args()
    rolls = pd.read_csv(args.data / "mnq_roll_dates.csv", usecols=["ts"]).iloc[1:].ts
    rolls = tuple((pd.Timestamp(d) + pd.offsets.BDay(0)).date() for d in rolls)
    ledger = TrialLedger(args.trial_ledger)
    if args.phase == "select":
        select(load(args.data, IS), tuple(d for d in rolls if d <= IS[1]), args.work, ledger)
    else:
        evaluate_winner(args.data, load(args.data, IS), rolls, args.work, ledger)


if __name__ == "__main__":
    main()
