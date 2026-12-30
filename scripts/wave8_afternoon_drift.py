"""Select the Wave 8 afternoon drift configuration or score its locked holdout."""

import argparse
from dataclasses import asdict, replace
from datetime import date
import gzip
from io import StringIO
from itertools import product, takewhile
import json
import math
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import BacktestResult, Costs, backtest
from mnq_factory.intraday import EXCHANGE_TZ, LocalFileProvider, fetch_intraday
from mnq_factory.metrics import parameter_variants, summarize_backtests
from mnq_factory.scorecard import Scorecard, _json_value, evaluate
from mnq_factory.strategies.wave8_afternoon_drift import Params, Wave8AfternoonDrift


CENTERS = tuple(Params(allow_short, ret, stop)
                for allow_short, ret, stop in product((True, False), (.35, .55, .75), (.35, .50)))
AXES = ("min_ret_atr", "stop_atr")
N = 20
COSTS = Costs()
IS = (date(2020, 1, 1), date(2023, 12, 31))
OOS = (date(2024, 1, 1), date(2026, 12, 31))
RELEASE_END = date(2026, 11, 26)
DATA = Path("/home/ubuntu/data/mnq_databento")


class ReleaseProvider(LocalFileProvider):
    def load(self, start, end):
        cutoff = (pd.Timestamp(end, tz=EXCHANGE_TZ) + pd.Timedelta(hours=17)).tz_convert("UTC")
        last = cutoff.strftime("%Y-%m-%d %H:%M:%S")
        with gzip.open(self.path, "rt") as source:
            header = next(source)
            lines = takewhile(lambda line: line.split(",", 1)[0] < last, source)
            return pd.read_csv(StringIO(header + "".join(lines))).assign(source="local OHLCV")


def load(root, end):
    provider = ReleaseProvider(root / "mnq_15m_2020_2026.csv.gz", "15m")
    return fetch_intraday(provider, IS[0], min(end, RELEASE_END), "15m")


def read_rolls(root, end):
    dates = pd.read_csv(root / "mnq_roll_dates.csv", usecols=["ts"]).ts.iloc[1:]
    rolls = ((pd.Timestamp(d) + pd.offsets.BDay(0)).date() for d in dates)
    return tuple(d for d in rolls if d <= end)


def simulations(bars, strategy, params, period=slice(None)):
    orders = strategy.orders(bars, params)
    return tuple(backtest(bars.iloc[period], orders.side.iloc[period], costs,
                          stop_price=orders.stop.iloc[period], target_price=orders.limit.iloc[period])
                 for costs in (COSTS, COSTS.doubled()))


def neighbors(center):
    axes = {key: getattr(center, key) for key in AXES}
    return tuple(replace(center, **variant) for variant in parameter_variants(axes, AXES))


def is_deficiencies(metrics):
    rows, gates, _ = evaluate(dict(metrics,
        plateau=dict(fraction_pf_130=None, fraction_pf_140=None, isolated=False, no_axial_cliff=False),
        oos=dict(out_of_sample=None, pf_retention=None, return_retention=None),
    ))
    redlines = sum(value == "redline" for key, value in rows.items() if key not in ("plateau", "oos"))
    failures = sum(value == "fail" for key, value in gates.items() if key != "6_parameter_plateau")
    return redlines, failures


def ranking(row):
    m = row["metrics"]
    misses = int(m["max_drawdown"] > .20) + int(m["recovery_days"] > 180)
    return -(row["redlines"] + row["gate_failures"]), -misses, m["pf"], m["return_drawdown"]


def trial_line(row):
    p, m = row["params"], row["metrics"]
    sharpe = f"{m['sharpe']:.3f}" if m["sharpe"] is not None else "n/a"
    return (f"| {row['trial']} | {row['kind']} | {'yes' if p['allow_short'] else 'no'} | "
            f"{p['min_ret_atr']:.3f} | {p['stop_atr']:.3f} | {m['trade_count']} | "
            f"{m['annual_return']:.2%} | {m['max_drawdown']:.2%} | {m['recovery_days']} | "
            f"{m['pf']:.3f} | {m['stress_pf']:.3f} | {m['return_drawdown']:.3f} | {sharpe} | "
            f"{row['redlines']} | {row['gate_failures']} |")


def plateau(rows, center):
    pfs = [row["metrics"]["pf"] for row in rows]
    axial = [row["metrics"]["pf"] for row in rows
             if sum(row["params"][key] != getattr(center, key) for key in AXES) == 1]
    return dict(neighbor_count=len(pfs), fraction_pf_130=sum(pf >= 1.30 for pf in pfs) / len(pfs),
                fraction_pf_140=sum(pf >= 1.40 for pf in pfs) / len(pfs),
                isolated=not any(pf >= 1.30 for pf in axial), no_axial_cliff=all(pf >= 1.30 for pf in axial))


def select(root):
    path = root / "wave8_select.json"
    with path.open("x") as output:
        bars = load(root, IS[1])
        strategy = Wave8AfternoonDrift(read_rolls(root, IS[1]))
        rows = []
        print("| # | Kind | Short | Min ret/ATR | Stop/ATR | Trades | Annual | Max DD | Recovery d | "
              "PF | 2× PF | R/DD | Sharpe | Redlines | Failed gates |", flush=True)
        print("|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|", flush=True)

        def trial(params, kind):
            baseline, stress = simulations(bars, strategy, params)
            metrics = summarize_backtests(bars, baseline, stress, COSTS, N)
            redlines, gate_failures = is_deficiencies(metrics)
            row = dict(trial=len(rows) + 1, kind=kind, params=asdict(params), metrics=metrics,
                       redlines=redlines, gate_failures=gate_failures)
            rows.append(row)
            print(trial_line(row), flush=True)

        for params in CENTERS:
            trial(params, "center")
        winner = max(rows, key=ranking)
        params = Params(**winner["params"])
        for near in neighbors(params):
            trial(near, "neighbor")
        result = dict(n=len(rows), winner=winner["trial"], params=winner["params"], trials=rows,
                      plateau=plateau(rows[len(CENTERS):], params))
        json.dump(_json_value(result), output, indent=2, allow_nan=False)
    print(f"Locked center #{winner['trial']}; N={len(rows)}; plateau={json.dumps(result['plateau'])}")
    print(f"Saved {path}")


def locked_selection(root):
    lock = json.loads((root / "wave8_select.json").read_text())
    params = Params(**lock["params"])
    rows = lock["trials"]
    winner = lock["winner"]
    expected = (*CENTERS, *neighbors(params))
    if (lock["n"] != N or len(rows) != N or not 1 <= winner <= len(CENTERS)
            or params != CENTERS[winner - 1] or len(expected) != N
            or any(row["trial"] != i or row["params"] != asdict(p) for i, (row, p) in
                   enumerate(zip(rows, expected), 1))):
        raise ValueError("IS ledger does not match the locked Wave 8 configuration")
    return lock, params


def combine(before, after):
    return BacktestResult(pd.concat([before.trades, after.trades], ignore_index=True),
                          pd.concat([before.daily_pnl, after.daily_pnl]))


def retention(before, after):
    if before <= 0:
        return None
    if math.isinf(before):
        return float(math.isinf(after))
    return after / before


def segment(bars, metrics):
    return dict(start=bars.session.iloc[0].date().isoformat(), end=bars.session.iloc[-1].date().isoformat(),
                trades=metrics["trade_count"], pf=metrics["pf"], annual_return=metrics["annual_return"])


def holdout(root):
    lock, params = locked_selection(root)
    with (root / "wave8_holdout.json").open("x") as output:
        bars = load(root, OOS[1])
        split = bars.session.searchsorted(pd.Timestamp(OOS[0]))
        before, after = bars.iloc[:split], bars.iloc[split:]
        is_runs = simulations(before, Wave8AfternoonDrift(read_rolls(root, IS[1])), params)
        oos_runs = simulations(bars, Wave8AfternoonDrift(read_rolls(root, RELEASE_END)), params, slice(split, None))
        runs = tuple(combine(a, b) for a, b in zip(is_runs, oos_runs))
        is_m, oos_m, full = (summarize_backtests(data, *results, COSTS, lock["n"])
                             for data, results in ((before, is_runs), (after, oos_runs), (bars, runs)))
        full.update(parameters=lock["params"], registered_trials=lock["n"], plateau=lock["plateau"],
                    oos=dict(in_sample=segment(before, is_m), out_of_sample=segment(after, oos_m),
                             pf_retention=retention(is_m["pf"], oos_m["pf"]),
                             return_retention=retention(is_m["annual_return"], oos_m["annual_return"])))
        statuses, gates, verdict = evaluate(full)
        card = Scorecard("wave8_afternoon_drift", bars.session.iloc[0].date(), bars.session.iloc[-1].date(),
                         len(bars), bars.source.value_counts().to_dict(), COSTS, full, statuses, gates,
                         verdict, None, "15m", bars.session.nunique(), bars.attrs["filtered_out_of_session"],
                         bars.attrs["roll_jumps"])
        json.dump(_json_value(dict(card=card.to_dict(), is_metrics=is_m, oos_metrics=oos_m)), output,
                  indent=2, allow_nan=False)
    print(card.format_markdown())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("select", "holdout"))
    parser.add_argument("data", type=Path, nargs="?", default=DATA)
    args = parser.parse_args()
    (select if args.phase == "select" else holdout)(args.data)


if __name__ == "__main__":
    main()
