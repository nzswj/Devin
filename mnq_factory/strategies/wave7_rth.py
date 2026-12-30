from collections.abc import Iterable
from datetime import date
import math

import numpy as np
import pandas as pd

from ..backtest import BacktestResult, Costs, MULTIPLIER, TICK_SIZE, backtest, backtest_magnified
from ..data import contract_switches, validate_bars
from ..intraday import EXCHANGE_TZ
from ..metrics import yearly_capital
from .vol_channel_breakout import _is_early_close


class Wave7Rth:
    """One 5m RTH entry per session, with a fixed stop and optional profit limit."""

    def __init__(self, archetype: str, stop_b_pct: float, entry_scale: float, reward_r: float):
        if archetype not in ("momentum", "compression"):
            raise ValueError("unknown Wave 7 archetype")
        if not 0.008 <= round(stop_b_pct, 8) <= 0.015 or not 0 < entry_scale < 2 or reward_r not in (0, 2, 3):
            raise ValueError("invalid Wave 7 stop fraction or reward multiple")
        self.archetype = archetype
        self.stop_b_pct = stop_b_pct
        self.entry_scale = entry_scale
        self.reward_r = reward_r

    def run(
        self, bars: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs = Costs(),
        *, bars_1m: pd.DataFrame | None = None, capital: pd.Series | None = None,
    ) -> BacktestResult:
        orders = self.orders(bars, roll_sessions, costs, capital=capital)
        if bars_1m is not None:
            return backtest_magnified(
                bars_1m, bars, orders.side, costs, stop_price=orders.stop, target_price=orders.limit,
            )
        return backtest(bars, orders.side, costs, stop_price=orders.stop, target_price=orders.limit)

    def orders(
        self, bars: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs = Costs(),
        *, capital: pd.Series | None = None,
    ) -> pd.DataFrame:
        validate_bars(bars)
        if (bars.attrs.get("timeframe") != "5m" or not {"session", "symbol", "volume"}.issubset(bars)):
            raise ValueError("Wave 7 requires 5m session bars with contract symbols and volume")
        opening, high, low = (bars[k].to_numpy(dtype=float) for k in ("open", "high", "low"))
        clock = bars.index.tz_convert(EXCHANGE_TZ)
        minute = np.asarray(clock.hour * 60 + clock.minute)
        utc = bars.index.tz_convert("UTC")
        off_grid = utc != utc.floor("5min")
        switches = contract_switches(bars)
        if off_grid.any() and (switches is None or not switches.to_numpy()[off_grid].all()):
            raise ValueError("Wave 7 requires 5m-aligned bars")
        if capital is None:
            capital = yearly_capital(bars)
        blocked = set(pd.to_datetime(list(roll_sessions)))
        first_switch = pd.Series(np.flatnonzero(switches), index=bars.session[switches]).groupby(level=0).first()
        side = np.zeros(len(bars), dtype=int)
        stop = np.full(len(bars), np.nan)
        limit = np.full(len(bars), np.nan)
        rth = bars.iloc[np.flatnonzero((minute >= 570) & (minute <= 950))]
        for session, session_bars in rth.groupby("session"):
            if session in blocked or _is_early_close(session.date()):
                continue
            rows = bars.index.get_indexer(session_bars.index)
            roll = first_switch.get(session, len(bars))
            rows = rows[rows < roll]
            if not np.array_equal(minute[rows[:6]], np.arange(570, 600, 5)):
                continue
            direction = self._entry_direction(bars.iloc[rows])
            signal_minutes = minute[rows[:-1]]
            candidates = np.flatnonzero((direction[:-1] != 0) & (signal_minutes >= 595) & (signal_minutes < 810))
            if not candidates.size:
                continue
            signal = candidates[0]
            direction = int(direction[signal])
            entry = rows[signal + 1]
            flat = rows[-1] if minute[rows[-1]] == 950 else roll
            if flat == len(bars) or minute[flat] > 950:
                raise ValueError(f"missing 15:50 ET flat bar on {session.date()}")
            range_points = high[rows[:6]].max() - low[rows[:6]].min()
            cap_points = (self.stop_b_pct * capital[session.year] - 2 * costs.per_side) / MULTIPLIER
            risk = math.floor(min(range_points * 0.5, cap_points) / TICK_SIZE) * TICK_SIZE
            if risk < TICK_SIZE:
                continue
            stop_level = opening[entry] - direction * risk
            target_level = opening[entry] + direction * self.reward_r * risk if self.reward_r else np.nan
            live = slice(entry, flat)
            touched = ((low[live] <= stop_level) | (high[live] >= target_level) if direction == 1
                       else (high[live] >= stop_level) | (low[live] <= target_level))
            hits = np.flatnonzero(touched)
            exit_signal = entry + hits[0] if hits.size else flat - 1
            side[entry - 1:exit_signal] = direction
            stop[entry:exit_signal + 1], limit[entry:exit_signal + 1] = stop_level, target_level
        return pd.DataFrame({"side": side, "stop": stop, "limit": limit}, index=bars.index)

    def _entry_direction(self, rth: pd.DataFrame) -> np.ndarray:
        high, low, close, volume = (rth[k] for k in ("high", "low", "close", "volume"))
        vwap = (((high + low + close) / 3 * volume).cumsum() / volume.cumsum().replace(0, np.nan))
        if self.archetype == "momentum":
            top, bottom = high.iloc[:6].max(), low.iloc[:6].min()
            midpoint = (top + bottom) / 2
            half_width = self.entry_scale * (top - bottom) / 2
            long = close > midpoint + half_width
            short = close < midpoint - half_width
        else:
            channel_high = high.shift().rolling(6).max()
            channel_low = low.shift().rolling(6).min()
            prior_range = high.shift().rolling(18).max() - low.shift().rolling(18).min()
            compressed = (channel_high - channel_low) <= self.entry_scale * prior_range
            long = (compressed & (close > channel_high)) | ((close.shift() <= vwap.shift()) & (close > high.shift()))
            short = (compressed & (close < channel_low)) | ((close.shift() >= vwap.shift()) & (close < low.shift()))
        long &= close > vwap
        short &= close < vwap
        return np.where(long, 1, np.where(short, -1, 0))
