import math

import numpy as np
import pandas as pd
from pandas.tseries.holiday import GoodFriday, USFederalHolidayCalendar
from pandas.tseries.offsets import BDay

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, TICK_SIZE, backtest
from ..data import session_dates
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopManager


CENTER = {"opening_atr": 0.25, "reversion_atr": 1.5, "trend_atr": 0.5, "stop_atr": 1.5}
ENGINES = tuple(
    EngineSpec(name, priority, max_trades_per_day=1)
    for priority, name in enumerate(("opening_breakout", "midday_reversion", "afternoon_pullback"))
)


def roll_blackouts(bars: pd.DataFrame, rolls: pd.DataFrame) -> RollBlackoutCalendar:
    dates = pd.DatetimeIndex(pd.to_datetime(rolls["ts"], format="%Y-%m-%d"))
    if dates.hasnans or not dates.is_unique or not dates.is_monotonic_increasing or not rolls["symbol"].is_unique:
        raise ValueError("roll registry must have ordered unique dates and symbols")
    switches = bars["symbol"].ne(bars["symbol"].shift())
    contracts = bars.loc[switches, "symbol"]
    if not contracts.is_unique or not contracts.isin(rolls["symbol"]).all():
        raise ValueError("price history must contain one contiguous run per registered contract")
    return RollBlackoutCalendar(dates.union(dates + BDay()).union(session_dates(bars)[switches][1:]))


def _holiday_cutoff(sessions: pd.DatetimeIndex) -> np.ndarray:
    holidays = USFederalHolidayCalendar().holidays(sessions.min(), sessions.max())
    thanksgiving = holidays[(holidays.month == 11) & (holidays.dayofweek == 3) & (holidays.day >= 22)]
    holidays = holidays.union(thanksgiving + BDay()).union(GoodFriday.dates(sessions.min(), sessions.max()))
    conservative = sessions.isin(holidays) | ((sessions.month == 7) & (sessions.day == 3))
    conservative |= (sessions.month == 12) & (sessions.day == 24)
    return np.where(conservative, 12 * 60 + 30, 15 * 60 + 45)


def features(globex: pd.DataFrame) -> pd.DataFrame:
    et = globex.index.tz_convert(EXCHANGE_TZ)
    minute = et.hour * 60 + et.minute
    mask = (minute >= 9 * 60 + 30) & (minute < 16 * 60)
    bars = globex.loc[mask].copy()
    bars["minute"] = minute[mask]
    bars["cutoff"] = _holiday_cutoff(session_dates(bars))
    session = bars["session"]
    close, high, low = bars["close"], bars["high"], bars["low"]
    previous = close.groupby(session).shift()
    true_range = pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
    bars["atr"] = true_range.groupby(session).transform(lambda x: x.rolling(14, min_periods=3).mean())
    bars["vwap"] = (((high + low + close) / 3 * bars["volume"]).groupby(session).cumsum()
                    / bars["volume"].groupby(session).cumsum())
    for span in (8, 21):
        bars[f"ema{span}"] = close.groupby(session).transform(lambda x: x.ewm(span=span, adjust=False).mean())
    opening_range = bars.groupby(session).cumcount().lt(3)
    bars["or_high"] = high.where(opening_range).groupby(session).cummax().groupby(session).ffill().mask(opening_range)
    bars["or_low"] = low.where(opening_range).groupby(session).cummin().groupby(session).ffill().mask(opening_range)
    return bars


def engine_targets(bars: pd.DataFrame, params: dict[str, float]) -> dict[str, pd.Series]:
    minute, atr, close = bars["minute"], bars["atr"], bars["close"]
    prior_close = close.groupby(bars["session"]).shift()
    fast = bars["ema8"]
    prior_fast = fast.groupby(bars["session"]).shift()
    separation = fast - bars["ema21"]
    opening_buffer = atr * params["opening_atr"]
    vwap_delta = close - bars["vwap"]
    reversion_distance = atr * params["reversion_atr"]
    trend_distance = atr * params["trend_atr"]
    setups = (
        (585, 685, close > bars["or_high"] + opening_buffer, close < bars["or_low"] - opening_buffer),
        (685, 815, (vwap_delta < -reversion_distance) & (close > prior_close),
         (vwap_delta > reversion_distance) & (close < prior_close)),
        (815, 945, (separation > trend_distance) & (prior_close <= prior_fast) & (close > fast),
         (separation < -trend_distance) & (prior_close >= prior_fast) & (close < fast)),
    )
    targets = {}
    for engine, (start, end, long, short) in zip(ENGINES, setups):
        limit = bars["cutoff"].clip(upper=end)
        active = (minute >= start) & (minute < limit - 10)
        eligible = active & (minute < limit - 15) & atr.gt(0)
        event = pd.Series(np.select([eligible & long, eligible & short], [1, -1]), index=bars.index)
        triggered = event.ne(0)
        first = triggered & triggered.groupby(bars["session"]).cumsum().eq(1)
        held = event.where(first).groupby(bars["session"]).ffill()
        targets[engine.name] = held.where(active).fillna(0).astype(int)
    return targets


def simulate(
    bars: pd.DataFrame, params: dict[str, float], calendar: RollBlackoutCalendar, costs: Costs = Costs(),
) -> BacktestResult:
    atr, high, low, close = (bars[c].to_numpy() for c in ("atr", "high", "low", "close"))
    manager = StagedStopManager()

    def close_on_bar(i: int, side: int, opening: float, just_entered: bool) -> bool:
        if just_entered:
            manager.reset()
            raw_ticks = params["stop_atr"] * atr[i - 1] / TICK_SIZE
            nearest_tick = round(raw_ticks)
            if math.isclose(raw_ticks, nearest_tick, rel_tol=0.0, abs_tol=4 * math.ulp(raw_ticks)):
                raw_ticks = nearest_tick
            ticks = max(1, math.ceil(raw_ticks))
            manager.open_position(side, opening, opening - side * ticks * TICK_SIZE)
        return manager.on_bar(high[i], low[i], close[i]).stopped

    targets = SingleSlotArbiter(ENGINES, ArbiterConfig(blackout_calendar=calendar, costs=costs)).arbitrate(
        bars, engine_targets(bars, params), close_on_bar=close_on_bar,
    ).signals
    result = backtest(bars, targets, costs)
    entry, exit = (bars.index.get_indexer(result.trades[c]) for c in ("entry_date", "exit_date"))
    sessions, symbols = bars["session"].to_numpy(), bars["symbol"].to_numpy()
    occupied = targets.shift(fill_value=0).ne(0)
    discontinuous = bars["session"].ne(bars["session"].shift()) | bars["symbol"].ne(bars["symbol"].shift())
    # Even a trade exiting on the first new-session or new-contract open carried exposure across the gap.
    if ((occupied.shift(fill_value=False) & discontinuous).any()
            or (sessions[entry] != sessions[exit]).any() or (symbols[entry] != symbols[exit]).any()):
        raise ValueError("intraday strategy carried exposure across a session or contract boundary")
    return result
