"""Run the frozen Wave 6 Track 3 IS experiment; never run the factory's OOS split."""

import argparse
import csv
import gzip
from itertools import takewhile
import json
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import Costs, backtest
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import (
    daily_returns, deflated_sharpe, drawdown, elapsed_years, parameter_variants,
    profit_factor, sharpe, trim_winners, yearly_capital,
)
from mnq_factory.strategies.daily_ibs_swing_15m import DailyIbsSwing15m


def load_is_bars(path):
    # The 2024-01-01 Globex session can start at 18:00 ET the prior evening.
    with gzip.open(path, "rt", newline="") as stream:
        rows = list(csv.DictReader(takewhile(
            lambda line: line.split(",", 1)[0] < "2023-12-31 23:00:00" or line.startswith("ts,"),
            stream,
        )))
    bars = pd.DataFrame(rows)
    bars.index = pd.DatetimeIndex(pd.to_datetime(bars.pop("ts"), utc=True), name="timestamp")
    for column in ("open", "high", "low", "close", "volume"):
        bars[column] = pd.to_numeric(bars[column])
    et = bars.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    sessions = (et + pd.Timedelta(hours=6)).normalize()
    bars["session"] = sessions
    bars = bars.loc[(sessions.dayofweek < 5) & (et.hour != 17)
                    & (sessions >= "2020-01-01") & (sessions <= "2023-12-31")].copy()
    bars.attrs["timeframe"] = "15m"
    return bars


def load_is_roll_dates(path):
    with path.open(newline="", encoding="utf-8") as stream:
        rows = csv.DictReader(stream)
        next(rows)  # The first record labels the starting contract.
        return [
            row["ts"] for row in takewhile(lambda row: row["ts"] < "2024-01-01", rows)
        ]


def summarize(bars, result, trials):
    capital = yearly_capital(bars)
    returns = daily_returns(result, capital)
    annual = returns.groupby(returns.index.year).sum()
    years = elapsed_years(returns.index)
    annual_return = float(returns.sum() / years)
    max_dd, recovery, underwater = drawdown(returns)
    pnl = result.trades["net_pnl"]
    cost = 2 * Costs().per_side
    return {
        "trades": len(pnl),
        "years_elapsed": years,
        "net_usd": float(pnl.sum()),
        "annual_return": annual_return,
        "monthly_return": annual_return / 12,
        "max_dd": max_dd,
        "return_dd": annual_return / max_dd if max_dd else None,
        "pf": profit_factor(pnl),
        "sharpe": sharpe(returns),
        "dsr": deflated_sharpe(returns, trials),
        "mean_net_usd": float(pnl.mean()) if len(pnl) else None,
        "trade_cost_multiple": float(pnl.mean()) / cost if len(pnl) else None,
        "round_trip_cost": cost,
        "longest_recovery_days": int(recovery),
        "underwater_at_end": underwater,
        "profitable_years": int((annual > 0).sum()),
        "worst_year_return": float(annual.min()),
        "net_return_without_best_year": float(annual.drop(annual.idxmax()).sum()),
        "trimmed": trim_winners(pnl),
        "annual": [
            {"year": int(year), "capital_usd": float(capital[year]), "return": float(value),
             "pnl_usd": float(returns.loc[returns.index.year == year].sum() * capital[year])}
            for year, value in annual.items()
        ],
    }


def roll_crossings(bars, trades):
    switches = bars.index[bars["symbol"].ne(bars["symbol"].shift())][1:]
    return int(sum(
        switches.searchsorted(trade.entry_date, side="right")
        != switches.searchsorted(trade.exit_date, side="right")
        for trade in trades.itertuples()
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    parser.add_argument("--roll-dates", type=Path, help="defaults to mnq_roll_dates.csv beside the bars")
    args = parser.parse_args()
    strategy = DailyIbsSwing15m(load_is_roll_dates(args.roll_dates or args.bars.with_name("mnq_roll_dates.csv")))
    center = dict(strategy.default_params)
    grid = [center, *parameter_variants(center, strategy.primary_params)]
    n_is = len(grid)
    if n_is > 15:
        raise ValueError("IS trial budget exceeded")
    bars = load_is_bars(args.bars)
    costs = Costs()
    ledger = []
    for i, config in enumerate(grid, start=1):
        signals = strategy.generate_signals(bars, config)
        result = backtest(bars, signals, costs)
        stress = backtest(bars, signals, costs.doubled())
        crossings = roll_crossings(bars, result.trades)
        if crossings:
            raise RuntimeError(f"Trial {i} held {crossings} trades across contract switches")
        ledger.append({
            "trial": i, "parameters": config,
            **summarize(bars, result, n_is),
            "stress_pf": profit_factor(stress.trades["net_pnl"]),
            "stress_net_usd": float(stress.trades["net_pnl"].sum()),
            "roll_crossings": crossings,
        })
    neighbors = ledger[1:]
    axial = [
        row for row in neighbors if sum(row["parameters"][k] != center[k]
                                       for k in strategy.primary_params) == 1
    ]
    print(json.dumps({
        "first_session": str(bars["session"].min().date()),
        "last_session": str(bars["session"].max().date()),
        "bars": len(bars),
        "sessions": bars["session"].nunique(),
        "roll_switches": int(bars["symbol"].ne(bars["symbol"].shift()).sum() - 1),
        "N_is": n_is,
        "plateau_center_trial": 1,
        "plateau_neighbor_count": len(neighbors),
        "plateau_fraction_pf_130": sum(row["pf"] >= 1.30 for row in neighbors) / len(neighbors),
        "plateau_fraction_pf_140": sum(row["pf"] >= 1.40 for row in neighbors) / len(neighbors),
        "plateau_no_axial_cliff": all(row["pf"] >= 1.30 for row in axial),
        "trials": ledger,
    }, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
