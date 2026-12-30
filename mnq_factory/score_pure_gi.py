import argparse
from datetime import date
import json
import math
from pathlib import Path

import pandas as pd

from .backtest import BacktestResult, Costs, backtest
from .calibrate_pure_gi import IS_END, IS_START, wide_stop_grid
from .databento_loader import load_databento_rth
from .metrics import holdout_retention, summarize_results, yearly_capital
from .scorecard import evaluate
from .strategies.pure_gi_opening import PureGIOpeningStrategy


OOS_START = date(2024, 1, 1)
OOS_END = date(2026, 11, 26)
FROZEN_TRIAL = 20


def _slice(result: BacktestResult, *, is_sample: bool) -> BacktestResult:
    entry_dates = result.trades["entry_date"].dt.tz_localize(None)
    cutoff = pd.Timestamp(OOS_START)
    trades = result.trades.loc[(entry_dates < cutoff) == is_sample]
    daily_pnl = result.daily_pnl.loc[(result.daily_pnl.index < cutoff) == is_sample]
    return BacktestResult(trades, daily_pnl)


def score_frozen(data_dir: Path, ledger: dict) -> dict:
    n = ledger["N"]
    registry = ledger["trials"]
    if (
        n != FROZEN_TRIAL or [row["trial"] for row in registry] != list(range(1, n + 1))
        or (ledger["is_start"], ledger["is_end"]) != (IS_START.isoformat(), IS_END.isoformat())
        or registry[-1]["parameters"] != wide_stop_grid()[-1]
    ):
        raise ValueError("expected the frozen trial 20 in the original 2020–2023 ledger")
    params = registry[-1]["parameters"]
    costs = Costs(**ledger["costs"])
    bars, calendar = load_databento_rth(data_dir, IS_START, OOS_END)
    if bars["session"].iloc[-1].date() != OOS_END:
        raise ValueError("Databento release does not reach the frozen OOS end date")
    capital = yearly_capital(bars)
    strategy = PureGIOpeningStrategy(calendar, costs)
    result = backtest(bars, strategy.generate_signals(bars, params), costs)
    entries = result.trades["entry_date"]
    exits = result.trades["exit_date"]
    if not entries.dt.normalize().equals(exits.dt.normalize()) or (exits.dt.hour * 60 + exits.dt.minute > 955).any():
        raise ValueError("frozen strategy produced an overnight or late exit")

    def summarize(sample: BacktestResult) -> dict:
        # Costs never change G+I signals; reprice the same fills without another OOS run.
        extra_cost = 2 * (costs.doubled().per_side - costs.per_side)
        stress_pnl = sample.trades["net_pnl"] - extra_cost
        days = sample.daily_pnl.index
        metrics = summarize_results(sample, capital, costs, stress_pnl, n)
        return {
            "start": days[0].date().isoformat(), "end": days[-1].date().isoformat(),
            "sessions": len(days), **metrics,
        }

    before = summarize(_slice(result, is_sample=True))
    after = summarize(_slice(result, is_sample=False))
    expected = registry[-1]["metrics"]
    for key in ("annual_return", "pf", "stress_pf"):
        if not math.isclose(before[key], expected[key], rel_tol=1e-12):
            raise ValueError(f"frozen IS {key} differs from trial 20")
    if before["trade_count"] != expected["trades"]:
        raise ValueError("frozen IS trade count differs from trial 20")
    full = {
        **summarize(result), "parameters": params, "registered_trials": n,
        "plateau": {
            "neighbor_count": 0, "fraction_pf_130": None, "fraction_pf_140": None,
            "isolated": False, "no_axial_cliff": False, "neighbors": [],
        },
        "oos": holdout_retention(before, after),
    }
    statuses, gates, verdict = evaluate(full)
    return {
        "trial": FROZEN_TRIAL, "N": n, "costs": ledger["costs"], "bars": len(bars),
        "plateau_note": "Trial 20 neighborhood was not run; the trial 5 plateau is not transferable.",
        "full": full, "metric_statuses": statuses, "gates": gates, "verdict": verdict,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Score frozen trial 20 on the untouched calendar holdout.")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
    with args.output.open("x", encoding="utf-8") as output:
        report = score_frozen(args.data_dir, ledger)
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
