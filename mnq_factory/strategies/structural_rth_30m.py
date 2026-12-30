"""Structural breakout and VWAP reversion on complete 30-minute MNQ RTH bars."""

from datetime import date
from math import ceil, floor

import numpy as np
import pandas as pd
from pandas.tseries.holiday import (
    USLaborDay, USMartinLutherKingJr, USMemorialDay, USPresidentsDay, USThanksgivingDay,
)

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, BacktestResult, Costs, backtest
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager


START = date(2020, 1, 1)
END = date(2026, 11, 26)
ENGINES = (EngineSpec("trend", 0), EngineSpec("reversion", 1))
STOP_CONFIG = StagedStopConfig(atr_trail_mult=1.5, atr_trail_activate_r=1.0)
PRIMARY = ("breakout_atr", "deviation_atr")


def _early_close_days(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    # US equity futures holiday schedules; conservative 12:30 flat on these days.
    rules = (USMartinLutherKingJr, USPresidentsDay, USMemorialDay, USLaborDay, USThanksgivingDay)
    days = {day for rule in rules for day in rule.dates(start, end)}
    days.update(USThanksgivingDay.dates(start, end) + pd.Timedelta(days=1))
    days.add(pd.Timestamp("2025-01-09"))  # Carter national day of mourning
    for year in range(start.year, end.year + 1):
        for month, day in ((6, 19), (7, 4)):
            holiday = pd.Timestamp(year, month, day)
            observed = holiday + pd.Timedelta(days={5: -1, 6: 1}.get(holiday.dayofweek, 0))
            if month != 6 or year >= 2022:
                days.add(observed)
        for month, day in ((7, 3), (12, 24)):
            eve = pd.Timestamp(year, month, day)
            if eve.dayofweek < 5:
                days.add(eve)
    return pd.DatetimeIndex(sorted(days))


def resample_rth(raw: pd.DataFrame) -> pd.DataFrame:
    """Aggregate pairs of start-stamped local RTH bars; require scheduled coverage."""
    et = raw.index.tz_convert(EXCHANGE_TZ)
    minutes = et.hour * 60 + et.minute
    raw = raw.loc[(et.dayofweek < 5) & (minutes >= 570) & (minutes < 960)].copy()
    local = raw.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    raw["session"] = local.normalize()
    validate_bars(raw)
    if (local != local.floor("15min")).any() or raw["symbol"].isna().any():
        raise ValueError("expected aligned 15m timestamps and a contract symbol on every bar")
    early = raw["session"].isin(_early_close_days(raw["session"].min(), raw["session"].max()))
    raw = raw.loc[~early | (local.hour < 13)].copy()
    local = raw.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    opens = local.hour * 60 + local.minute
    session = raw["session"]
    counts = raw.groupby("session").size()
    expected = np.where(counts.index.isin(_early_close_days(session.min(), session.max())), 14, 26)
    if (counts != expected).any():
        raise ValueError(f"incomplete RTH sessions: {list(counts.index[counts != expected].date)}")
    if (raw.groupby("session")["symbol"].nunique() != 1).any():
        raise ValueError("cannot aggregate a session with a contract change inside RTH")
    bucket = (session + pd.to_timedelta(570 + (opens - 570) // 30 * 30, unit="min"))
    bars = raw.groupby(bucket.dt.tz_localize(EXCHANGE_TZ).dt.tz_convert("UTC")).agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"), symbol=("symbol", "first"),
        session=("session", "first"),
    ).rename_axis("timestamp")
    return bars


def roll_blackouts(rolls: pd.DataFrame, bars: pd.DataFrame) -> RollBlackoutCalendar:
    """Block the first RTH session on/after each release roll date."""
    sessions = session_dates(bars)
    days = sessions.unique()
    effective = {}
    for row in rolls.sort_values("ts").itertuples(index=False):
        roll = pd.Timestamp(row.ts)
        if days[0] <= roll <= days[-1]:
            day = days[days.searchsorted(roll)]
            effective[day] = row.symbol
    first = bars.groupby("session")["symbol"].first()
    switched = first.ne(first.shift()).iloc[1:]
    if any(effective.get(day) != first[day] for day in switched.index[switched]):
        raise ValueError("unexpected RTH contract switch outside the release roll calendar")
    return RollBlackoutCalendar(effective)


def simulate(
    bars: pd.DataFrame, calendar: RollBlackoutCalendar, params: dict, costs: Costs = Costs(),
) -> tuple[BacktestResult, BacktestResult]:
    """Return baseline and cost-doubled ledgers using one fixed execution path."""
    sessions = session_dates(bars)
    high, low, close = (bars[key] for key in ("high", "low", "close"))
    previous = close.groupby(sessions).shift()
    tr = pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
    contract = bars["symbol"].ne(bars["symbol"].shift()).cumsum()
    atr = tr.groupby(contract).transform(
        lambda values: values.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    )
    prior_high = high.groupby(sessions).transform(lambda s: s.shift().rolling(3, min_periods=2).max())
    prior_low = low.groupby(sessions).transform(lambda s: s.shift().rolling(3, min_periods=2).min())
    midpoint = (prior_high + prior_low) / 2
    volume = bars["volume"]
    vwap = (((high + low + close) / 3 * volume).groupby(sessions).cumsum()
            / volume.groupby(sessions).cumsum().replace(0, np.nan))

    # Exit at the last scheduled RTH bucket's open (15:30 ET or 12:30 ET).
    local = bars.index.tz_convert(EXCHANGE_TZ)
    minutes = local.hour * 60 + local.minute
    early = sessions.isin(_early_close_days(sessions[0], sessions[-1]))
    can_hold = minutes < np.where(early, 720, 900)
    ibs = (close - low) / (high - low).replace(0, np.nan)
    breakout = params["breakout_atr"] * atr
    deviation = params["deviation_atr"] * atr
    trend_long = (close > prior_high + breakout) & (close > vwap)
    trend_short = (close < prior_low - breakout) & (close < vwap)
    reversion_long = (close < vwap - deviation) & (ibs >= 0.65)
    reversion_short = (close > vwap + deviation) & (ibs <= 0.35)
    requests = {
        "trend": ((trend_long.astype(int) - trend_short.astype(int)) * can_hold),
        "reversion": ((reversion_long.astype(int) - reversion_short.astype(int)) * can_hold),
    }

    opens, highs, lows, closes, atrs, mids, means = (
        series.to_numpy() for series in (bars["open"], high, low, close, atr, midpoint, vwap)
    )
    manager = StagedStopManager(STOP_CONFIG)

    def stop_fill(i: int, engine: str, side: int, entry: float, entered: bool) -> float | None:
        if entered:
            manager.reset()
            risk = (1.25 if engine == "trend" else 1.0) * atrs[i - 1]
            manager.open_position(side, entry, entry - side * risk)
        stop = manager.on_bar(highs[i], lows[i], closes[i], atrs[i])
        if not stop.stopped:
            return None
        price = stop.stop_price_checked / TICK_SIZE
        if side == 1:
            return min(opens[i], floor(price) * TICK_SIZE)
        return max(opens[i], ceil(price) * TICK_SIZE)

    def should_hold(i: int, engine: str, side: int) -> bool:
        if not can_hold[i]:
            return False
        if engine == "trend":
            return bool(side * (closes[i] - mids[i]) > 0)
        return bool(side * (closes[i] - means[i]) < 0)

    arbiter = SingleSlotArbiter(ENGINES, ArbiterConfig(blackout_calendar=calendar, costs=costs))
    result = arbiter.arbitrate(bars, requests, stop_fill=stop_fill, should_hold=should_hold)
    baseline = backtest(bars, result.signals, costs, stop_fills=result.stop_fills)
    # No P&L-driven arbiter limits; stress reprices exactly the same fills.
    trades = baseline.trades.copy()
    trades["cost"] *= 2
    trades["net_pnl"] -= trades["cost"] / 2
    extra = pd.Series(0.0, index=baseline.daily_pnl.index)
    for column in ("entry_date", "exit_date"):
        days = trades[column].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None).dt.normalize()
        extra += days.value_counts().reindex(extra.index, fill_value=0) * costs.per_side
    return baseline, BacktestResult(trades, baseline.daily_pnl - extra)
