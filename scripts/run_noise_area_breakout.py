"""Run the predeclared Noise Area grid on 2020–2023 Databento MNQ only."""

import argparse
from itertools import product
from pathlib import Path

import pandas as pd

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import Costs, backtest
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import (
    daily_returns,
    drawdown,
    elapsed_years,
    profit_factor,
    sharpe,
    trim_winners,
    yearly_capital,
)
from mnq_factory.strategies.noise_area_breakout import (
    BAR_MINUTES,
    RTH_OPEN,
    NoiseAreaBreakoutStrategy,
    _rth_clock,
)


START = pd.Timestamp("2020-01-01", tz=EXCHANGE_TZ)
END = pd.Timestamp("2024-01-01", tz=EXCHANGE_TZ)
GRID = (
    *product(("vwap", "vwap_band", "staged_stop"), (0.8, 1.0, 1.2, 1.5)),
    ("staged_stop", 1.8),
    ("staged_stop", 2.0),
    ("vwap", 1.8),
    ("vwap", 2.0),
)


def load_is_bars(path: Path, timeframe: str) -> pd.DataFrame:
    chunks = []
    for chunk in pd.read_csv(path, chunksize=50_000):
        timestamps = pd.to_datetime(chunk.pop("ts"), utc=True)
        chunk.index = pd.DatetimeIndex(timestamps, name="timestamp")
        chunks.append(chunk.loc[(timestamps >= START).to_numpy() & (timestamps < END).to_numpy()])
        if (timestamps >= END).any():
            break
    if not chunks:
        raise ValueError(f"no rows in {path}")
    bars = pd.concat(chunks)
    et = bars.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    bars["session"] = (et + pd.Timedelta(hours=6)).normalize()
    bars = bars.loc[
        (bars["session"].dt.dayofweek < 5)
        & bars["session"].between(START.tz_localize(None), END.tz_localize(None), inclusive="left")
        & (et.hour != 17)
    ].copy()
    if bars.empty or not bars.index.is_monotonic_increasing or not bars.index.is_unique:
        raise ValueError(f"expected ordered, unique IS bars in {path}")
    bars.attrs["timeframe"] = timeframe
    return bars


def roll_calendar(bars: pd.DataFrame, reference_bars: pd.DataFrame, path: Path) -> RollBlackoutCalendar:
    rolls = pd.read_csv(path, parse_dates=["ts"])
    rolls = rolls.loc[rolls["ts"].between(
        START.tz_localize(None), END.tz_localize(None), inclusive="left",
    )]
    for data in (bars, reference_bars):
        changes = data.loc[data["symbol"].ne(data["symbol"].shift())]
        utc_dates = changes.index.tz_convert("UTC").tz_localize(None).normalize()
        if not utc_dates.equals(pd.DatetimeIndex(rolls["ts"])) or (
            changes["symbol"].tolist() != rolls["symbol"].tolist()
        ):
            raise ValueError(f"{data.attrs['timeframe']} contract transitions disagree with {path.name}")
    # The CSV dates describe UTC changes, and its first entry seeds the series.
    switches = bars.loc[bars["symbol"].ne(bars["symbol"].shift()), "session"].iloc[1:]
    return RollBlackoutCalendar(switches)


def require_flatten_bars(bars: pd.DataFrame) -> None:
    minute, flat = _rth_clock(bars)
    rth_days = pd.Index(bars.loc[(minute >= RTH_OPEN) & (minute <= flat), "session"].unique())
    for offset in (0, BAR_MINUTES):
        missing = rth_days.difference(bars.loc[minute == flat - offset, "session"])
        if len(missing):
            raise ValueError(f"missing scheduled flatten bar(s): {missing.date.tolist()}")


def trial(bars, strategy, params, costs, capital):
    targets = strategy.generate_signals(bars, params)
    baseline = backtest(bars, targets, costs)
    # A single-contract trade's net P&L changes by exactly one extra round trip.
    pnl = baseline.trades["net_pnl"]
    stressed = pnl - baseline.trades["cost"]
    entry_days = baseline.trades["entry_date"].dt.tz_convert(EXCHANGE_TZ).dt.date
    exit_days = baseline.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.date
    if not entry_days.equals(exit_days):
        raise ValueError("IS backtest unexpectedly held a position across ET days")
    returns = daily_returns(baseline, capital)
    annual = returns.sum() / elapsed_years(returns.index)
    dd, _, _ = drawdown(returns)
    ratio = annual / dd if dd else (float("inf") if annual > 0 else 0)
    daily_sharpe = sharpe(returns)
    return (
        len(pnl), f"{annual:.2%}", f"{dd:.2%}", f"{ratio:.3f}",
        f"{profit_factor(pnl):.3f}", f"{daily_sharpe:.3f}" if daily_sharpe is not None else "n/a",
        f"{profit_factor(stressed):.3f}", f"{trim_winners(pnl)['pf']:.3f}",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path.home() / "data" / "mnq_databento")
    args = parser.parse_args()
    bars = load_is_bars(args.data_dir / "mnq_5m_2020_2026.csv.gz", "5m")
    reference = load_is_bars(args.data_dir / "mnq_15m_2020_2026.csv.gz", "15m")
    calendar = roll_calendar(bars, reference, args.data_dir / "mnq_roll_dates.csv")
    require_flatten_bars(bars)
    strategy = NoiseAreaBreakoutStrategy(calendar)
    costs = Costs()
    capital = yearly_capital(bars)
    print(f"IS: {bars['session'].min().date()} to {bars['session'].max().date()} ET"
          f"; N={len(GRID)}; {len(bars):,} 5m bars; 15m for roll cross-check only.")
    print("| Trial | TF | Exit | k | Lookback | Trades | Ann. Return | Max DD | Ret/DD | PF | Daily Sharpe | 2x PF | Trim PF |")
    print("|---:|:---|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for number, (mode, k) in enumerate(GRID, 1):
        params = {"exit_mode": mode, "k": k, "lookback_days": 14}
        result = trial(bars, strategy, params, costs, capital)
        cells = (number, "5m", mode, k, params["lookback_days"], *result)
        print("| " + " | ".join(map(str, cells)) + " |")


if __name__ == "__main__":
    main()
