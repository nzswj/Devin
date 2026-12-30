"""Run the predeclared Wave 8 IS grid or evaluate one frozen trial."""

import argparse
import csv
from datetime import date
import gzip
from itertools import dropwhile, product, takewhile
import json
import math
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import BacktestResult, Costs, backtest
from mnq_factory.data import contract_switches
from mnq_factory.intraday import EXCHANGE_TZ, fetch_intraday
from mnq_factory.metrics import parameter_variants, profit_factor, summarize_backtests
from mnq_factory.scorecard import Scorecard, evaluate, in_sample_statuses
from mnq_factory.strategies.wave8_rth import Wave8UltraSelectiveRth


IS = (date(2020, 1, 1), date(2023, 12, 31))
OOS = (date(2024, 1, 1), date(2026, 11, 26))
IS_TRIALS = 16
MAX_TRIALS = 20
COSTS = Costs()
STRATEGY = Wave8UltraSelectiveRth()


class ReleaseProvider:
    timeframe = "15m"
    timezone = "UTC"

    def __init__(self, path: Path):
        self.path = path

    def load(self, start: date, end: date) -> pd.DataFrame:
        def boundary(day):
            return (pd.Timestamp(day) - pd.Timedelta(hours=6)).tz_localize(EXCHANGE_TZ).tz_convert("UTC").isoformat(sep=" ")

        first = boundary(start)
        following = boundary(pd.Timestamp(end) + pd.Timedelta(days=1))
        with gzip.open(self.path, "rt", newline="") as stream:
            rows = csv.DictReader(stream)
            inside = takewhile(lambda row: row["ts"] < following, rows)
            records = list(dropwhile(lambda row: row["ts"] < first, inside))
        return pd.DataFrame(records, columns=rows.fieldnames).assign(source="local OHLCV")


def load(root, period):
    provider = ReleaseProvider(root / "mnq_15m_2020_2026.csv.gz")
    return fetch_intraday(provider, *period, "15m")


def roll_sessions(root, end):
    dates = pd.read_csv(root / "mnq_roll_dates.csv", usecols=["ts"]).ts.iloc[1:]
    return tuple(day for value in dates
                 if (day := (pd.Timestamp(value) + pd.offsets.BDay(0)).date()) <= end)


def grid():
    # One balanced half-fraction per direction policy, with complementary parity.
    axes = ((20, 50), (2, 4), (.25, .35), (.35, .50))
    for bits in product((0, 1), repeat=len(axes)):
        trend, window, threshold, stop = (values[bit] for values, bit in zip(axes, bits))
        yield dict(trend_sma_days=trend, or_bars=window, min_or_move_atr=threshold, stop_atr_mult=stop,
                   allow_short=sum(bits) % 2 == 0, max_or_range_atr=1.0)


def simulations(bars, orders):
    return tuple(backtest(bars, orders.side, costs, stop_price=orders.stop)
                 for costs in (COSTS, COSTS.doubled()))


def trial_line(trial_id, p, m):
    win_years = sum(year["return"] > 0 for year in m["annual"])
    sharpe = f"{m['sharpe']:.3f}" if m["sharpe"] is not None else "n/a"
    return (f"| {trial_id} | {p['trend_sma_days']} / {p['or_bars']} / {p['min_or_move_atr']:.2f} / "
            f"{p['stop_atr_mult']:.2f} / {p['allow_short']} / {p['max_or_range_atr']:.1f} | {m['trade_count']} | "
            f"{m['trade_count'] / m['years_elapsed']:.1f} | {m['annual_return']:.2%} | {m['max_drawdown']:.2%} | "
            f"{m['return_drawdown']:.3f} | {m['pf']:.3f} | {m['stress_pf']:.3f} | {sharpe} | "
            f"{m['recovery_days']} | {win_years}/{len(m['annual'])} |")


def select(root, work):
    bars = load(root, IS)
    rolls = roll_sessions(root, IS[1])
    print("| Trial | SMA / OR bars / min move / stop ATR / shorts / max OR | Trades | Trades/yr | Ann. ret. | "
          "Max DD | R/DD | PF | PF 2× | Sharpe | Recovery d | Win years |")
    print("|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    with (work / "is-trials.jsonl").open("x") as ledger:
        for trial_id, params in enumerate(grid(), 1):
            orders = STRATEGY.orders(bars, params, rolls)
            baseline, stress = simulations(bars, orders)
            metrics = summarize_backtests(bars, baseline, stress, COSTS, IS_TRIALS)
            print(json.dumps(dict(trial_id=trial_id, params=params, metrics=metrics)), file=ledger, flush=True)
            print(trial_line(trial_id, params, metrics), flush=True)


def plateau(bars, params, rolls):
    # Test both axial neighbors of each primary parameter within the trial cap.
    variants = [variant for axis in STRATEGY.primary_params for variant in parameter_variants(params, (axis,))]
    if IS_TRIALS + len(variants) > MAX_TRIALS:
        raise ValueError("IS grid plus plateau exceeds the registered trial cap")
    neighbors = []
    for variant in variants:
        result = STRATEGY.run(bars, variant, rolls, COSTS)
        neighbors.append(dict(parameters=variant, pf=profit_factor(result.trades.net_pnl), changed=1))
    pfs = [neighbor["pf"] for neighbor in neighbors]
    return dict(neighbor_count=len(pfs), fraction_pf_130=sum(pf >= 1.30 for pf in pfs) / len(pfs),
                fraction_pf_140=sum(pf >= 1.40 for pf in pfs) / len(pfs),
                isolated=not any(pf >= 1.30 for pf in pfs), no_axial_cliff=all(pf >= 1.30 for pf in pfs),
                neighbors=neighbors)


def combine(before, after):
    return BacktestResult(pd.concat([before.trades, after.trades], ignore_index=True),
                          pd.concat([before.daily_pnl, after.daily_pnl]))


def slice_metrics(bars, metrics):
    return dict(start=bars.session.iloc[0].date().isoformat(), end=bars.session.iloc[-1].date().isoformat(),
                trades=metrics["trade_count"], pf=metrics["pf"], annual_return=metrics["annual_return"])


def retention(before, after):
    if before <= 0:
        return None
    if math.isinf(before):
        return float(math.isinf(after))
    return after / before


def evaluate_trial(root, work, trial_id):
    trials = [json.loads(line) for line in (work / "is-trials.jsonl").read_text().splitlines()]
    if [(row["trial_id"], row["params"]) for row in trials] != list(enumerate(grid(), 1)):
        raise ValueError("IS ledger must contain the complete predeclared grid")
    trial = trials[trial_id - 1]
    redlines = [metric for metric, status in in_sample_statuses(trial["metrics"]).items()
                if status == "redline"]
    if redlines:
        raise ValueError(f"IS trial {trial_id} breached V1.2 redlines: {', '.join(redlines)}")
    params = trial["params"]
    with (work / "locked-winner.json").open("x") as lock:
        json.dump(dict(trial_id=trial_id, params=params, is_trials=IS_TRIALS), lock, indent=2)

    before_bars = load(root, IS)
    before_rolls = roll_sessions(root, IS[1])
    stability = plateau(before_bars, params, before_rolls)
    total_trials = IS_TRIALS + stability["neighbor_count"]
    (work / "is-plateau.json").write_text(json.dumps(stability, indent=2))
    before_orders = STRATEGY.orders(before_bars, params, before_rolls)
    before, before_stress = simulations(before_bars, before_orders)
    after_bars = load(root, OOS)
    full_bars = pd.concat([before_bars, after_bars])
    full_bars.attrs["timeframe"] = "15m"
    rolls = roll_sessions(root, OOS[1])
    after_orders = STRATEGY.orders(full_bars, params, rolls).loc[after_bars.index]
    after, after_stress = simulations(after_bars, after_orders)

    before_m, after_m, full_m = (
        summarize_backtests(b, base, stress, COSTS, total_trials)
        for b, base, stress in ((before_bars, before, before_stress), (after_bars, after, after_stress),
                                (full_bars, combine(before, after), combine(before_stress, after_stress)))
    )
    full_m.update(parameters=params, registered_trials=IS_TRIALS, plateau=stability, oos=dict(
        in_sample=slice_metrics(before_bars, before_m), out_of_sample=slice_metrics(after_bars, after_m),
        pf_retention=retention(before_m["pf"], after_m["pf"]),
        return_retention=retention(before_m["annual_return"], after_m["annual_return"]),
    ))
    statuses, gates, verdict = evaluate(full_m)
    card = Scorecard(STRATEGY.name, full_bars.session.iloc[0].date(), full_bars.session.iloc[-1].date(),
                     len(full_bars), full_bars.source.value_counts().to_dict(), COSTS, full_m, statuses, gates,
                     verdict, None, "15m", full_bars.session.nunique(),
                     sum(b.attrs["filtered_out_of_session"] for b in (before_bars, after_bars)),
                     int(contract_switches(full_bars).sum()))
    with (work / "oos-result.json").open("x") as output:
        json.dump(dict(card=card.to_dict(), in_sample=before_m, out_of_sample=after_m), output, indent=2)
    markdown = card.format_markdown()
    (work / "scorecard.md").write_text(markdown)
    print(markdown)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="phase", required=True)
    for name in ("select", "evaluate"):
        command = commands.add_parser(name)
        command.add_argument("data", type=Path)
        command.add_argument("work", type=Path)
    commands.choices["evaluate"].add_argument("--trial", type=int, choices=range(1, IS_TRIALS + 1), required=True)
    args = parser.parse_args()
    if args.phase == "select":
        select(args.data, args.work)
    else:
        evaluate_trial(args.data, args.work, args.trial)


if __name__ == "__main__":
    main()
