from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
import math

import numpy as np
import pandas as pd

from ..backtest import BacktestResult, Costs, backtest
from ..data import contract_switches, validate_bars
from ..intraday import EXCHANGE_TZ
from .vol_channel_breakout import _is_early_close


RTH_OPEN = 9 * 60 + 30
FIRST_SIGNAL = 13 * 60 + 15
LAST_SIGNAL = 15 * 60
FLAT_SIGNAL = 15 * 60 + 45
RTH_END = 16 * 60
BAR_MINUTES = 15
ATR_SESSIONS = 14
RTH_BARS = (RTH_END - RTH_OPEN) // BAR_MINUTES


@dataclass(frozen=True)
class Params:
    allow_short: bool = True
    min_ret_atr: float = 0.55
    stop_atr: float = 0.50
    max_vol_pct: float = 0.035
    max_exhaustion_atr: float = 1.8

    def __post_init__(self):
        for value in (self.min_ret_atr, self.stop_atr, self.max_vol_pct, self.max_exhaustion_atr):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("ATR thresholds and stop distance must be finite and positive")


@dataclass(frozen=True)
class OrderPlan:
    side: pd.Series
    stop: pd.Series
    limit: pd.Series


class Wave8AfternoonDrift:
    """One 15m afternoon continuation trade per session, flat by the 16:00 ET open."""

    def __init__(self, roll_sessions: Iterable[date] = ()):
        self.roll_sessions = set(pd.to_datetime(list(roll_sessions)))

    def run(self, bars: pd.DataFrame, params: Params, costs: Costs = Costs()) -> BacktestResult:
        orders = self.orders(bars, params)
        return backtest(bars, orders.side, costs, stop_price=orders.stop, target_price=orders.limit)

    def orders(self, bars: pd.DataFrame, params: Params) -> OrderPlan:
        validate_bars(bars)
        if bars.attrs.get("timeframe") != "15m" or not {"session", "symbol", "volume"}.issubset(bars):
            raise ValueError("Wave 8 requires 15m session bars with contract symbols and volume")
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minute = np.asarray(et.hour * 60 + et.minute)
        utc = bars.index.tz_convert("UTC")
        if (minute % BAR_MINUTES != 0).any() or not utc.equals(utc.floor("min")):
            raise ValueError("Wave 8 requires 15m-aligned bars")

        rolls = self.roll_sessions | set(bars.session[contract_switches(bars)])
        first_sessions = bars.groupby(bars.session.dt.year).session.first()
        early_closes = {session for session in bars.session.unique() if _is_early_close(session.date())}
        blocked = rolls | set(first_sessions) | early_closes
        in_rth = (minute >= RTH_OPEN) & (minute < RTH_END)
        rth = bars.loc[in_rth]
        groups = rth.groupby("session")
        daily = groups.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"),
                           symbol=("symbol", "first"), count=("close", "size"))
        complete = daily.loc[daily["count"].eq(RTH_BARS) & ~daily.index.isin(rolls | early_closes)]
        prior_close = complete.close.shift().where(complete.symbol.eq(complete.symbol.shift()))
        true_range = pd.concat(
            [complete.high - complete.low, (complete.high - prior_close).abs(), (complete.low - prior_close).abs()],
            axis=1,
        ).max(axis=1)
        # Forward-align completed observations to session rows, then shift off today's observation.
        atr = true_range.rolling(ATR_SESSIONS).mean().reindex(daily.index).ffill().shift()
        previous_rth_close = complete.close.reindex(daily.index).ffill().shift()
        daily_atr = rth.session.map(atr)
        daily_atr_pct = rth.session.map(atr / previous_rth_close)
        volume = rth.volume.groupby(rth.session).cumsum()
        notional = ((rth.high + rth.low + rth.close) / 3 * rth.volume).groupby(rth.session).cumsum()
        vwap = notional / volume.replace(0, np.nan)
        morning_ret_atr = (rth.close - groups.open.transform("first")) / daily_atr
        session_range_atr = (groups.high.cummax() - groups.low.cummin()) / daily_atr
        clock = minute[in_rth]
        eligible = (
            (clock >= FIRST_SIGNAL) & (clock <= LAST_SIGNAL)
            & (clock == RTH_OPEN + groups.cumcount() * BAR_MINUTES)
            & (daily_atr_pct <= params.max_vol_pct) & (session_range_atr <= params.max_exhaustion_atr)
            & ~rth.session.isin(blocked)
        )
        long = (morning_ret_atr >= params.min_ret_atr) & (rth.close > vwap) & (rth.close > rth.open)
        short = (morning_ret_atr <= -params.min_ret_atr) & (rth.close < vwap) & (rth.close < rth.open)
        signals = pd.Series(np.where(eligible & long, 1, np.where(eligible & short & params.allow_short, -1, 0)),
                            index=rth.index)

        side = np.zeros(len(bars), dtype=int)
        stop = np.full(len(bars), np.nan)
        limit = np.full(len(bars), np.nan)
        openings, closes, highs, lows = (bars[k].to_numpy() for k in ("open", "close", "high", "low"))
        candidates = rth.loc[signals.ne(0), "session"]
        entered = set()
        for signal in bars.index.get_indexer(candidates.index):
            timestamp = bars.index[signal]
            session = candidates.at[timestamp]
            if session in entered:
                continue
            direction = signals.at[timestamp]
            level = closes[signal] - direction * params.stop_atr * daily_atr.at[timestamp]
            if level <= 0:
                continue
            flat_time = timestamp + pd.Timedelta(minutes=int(RTH_END - minute[signal]))
            path = pd.date_range(timestamp, flat_time, freq="15min")
            rows = bars.index.get_indexer(path)
            if rows[1] != signal + 1:
                continue
            if (rows[2:] == -1).any():
                raise ValueError(f"missing 15m execution bar through 16:00 ET on {session.date()}")
            entry, flat = rows[1], rows[-1]
            live = slice(entry, flat)
            hits = np.flatnonzero(lows[live] <= level if direction == 1 else highs[live] >= level)
            exit_signal = entry + hits[0] if hits.size else flat - 1
            side[signal:exit_signal] = direction
            stop[entry:exit_signal + 1] = level
            entered.add(session)
        return OrderPlan(pd.Series(side, index=bars.index), pd.Series(stop, index=bars.index),
                         pd.Series(limit, index=bars.index))
