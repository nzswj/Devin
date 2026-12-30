from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import RollBlackoutCalendar
from ..backtest import TICK_SIZE
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .vol_channel_breakout import _is_early_close


RTH_OPEN = 9 * 60 + 30
REGULAR_FLAT = 15 * 60 + 55
EARLY_FLAT = 12 * 60 + 55
BAR_MINUTES = 5


def _rth_clock(bars: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    et = bars.index.tz_convert(EXCHANGE_TZ)
    minute = (et.hour * 60 + et.minute).to_numpy()
    sessions = session_dates(bars)
    flat_by_session = {
        day: EARLY_FLAT if _is_early_close(day.date()) else REGULAR_FLAT
        for day in sessions.unique()
    }
    return minute, sessions.map(flat_by_session).to_numpy()


def _indicators(
    bars: pd.DataFrame, minute: np.ndarray, flat: np.ndarray, k: float, lookback: int,
) -> pd.DataFrame:
    mask = (minute >= RTH_OPEN) & (minute <= flat)
    rth = bars.loc[mask]
    if rth.empty:
        return pd.DataFrame(
            index=bars.index,
            columns=["sigma", "upper_ref", "lower_ref", "ub", "lb", "vwap"],
            dtype=float,
        )
    days = session_dates(rth)
    sessions = days.unique()
    day_open = rth["open"].loc[minute[mask] == RTH_OPEN]
    day_open.index = days[minute[mask] == RTH_OPEN]
    open_today = day_open.reindex(days).to_numpy()
    prev_close = rth.groupby(days)["close"].last().shift().reindex(days).to_numpy()

    slots = pd.MultiIndex.from_arrays([days, minute[mask]], names=["session", "minute"])
    moves = pd.Series(np.abs(rth["close"].to_numpy() / open_today - 1), index=slots)
    daily_slots = moves.unstack("minute").reindex(sessions)
    sigma = daily_slots.shift().rolling(lookback).mean().stack().reindex(slots).to_numpy()

    upper_ref = np.maximum(open_today, prev_close)
    lower_ref = np.minimum(open_today, prev_close)
    volume = rth["volume"]
    typical_price = (rth["high"] + rth["low"] + rth["close"]) / 3
    cumulative_volume = volume.groupby(days).cumsum()
    vwap = (typical_price * volume).groupby(days).cumsum() / cumulative_volume.where(cumulative_volume > 0)
    return pd.DataFrame({
        "sigma": sigma, "upper_ref": upper_ref, "lower_ref": lower_ref,
        "ub": upper_ref * (1 + k * sigma), "lb": lower_ref * (1 - k * sigma),
        "vwap": vwap,
    }, index=rth.index).reindex(bars.index)


@register_strategy
class NoiseAreaBreakoutStrategy(Strategy):
    """Zarattini–Aziz–Barbon noise bands with next-open MNQ execution."""

    name = "noise_area_breakout"
    default_params = {
        "k": 1.0, "lookback_days": 14, "exit_mode": "vwap_band",
        "max_entries_per_day": 1, "one_per_direction": False,
        "initial_stop_mult": 1.0, "trail_mult": 1.0,
    }
    primary_params = ("k", "lookback_days")

    def __init__(self, blackout_calendar: RollBlackoutCalendar | None = None) -> None:
        self._blackout_calendar = blackout_calendar

    @classmethod
    def param_grid_keys(cls) -> tuple[str, ...]:
        return cls.primary_params

    @staticmethod
    def _clock(bars: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        if "session" not in bars or bars.attrs.get("timeframe", "5m") != "5m":
            raise ValueError("noise_area_breakout requires 5m intraday bars")
        validate_bars(bars)
        if not bars.index.equals(bars.index.tz_convert("UTC").floor("5min").tz_convert(bars.index.tz)):
            raise ValueError("noise_area_breakout requires 5m-aligned timestamps")
        if "volume" not in bars or not np.isfinite(bars["volume"]).all() or (bars["volume"] < 0).any():
            raise ValueError("volume must be finite and nonnegative")
        return _rth_clock(bars)

    @staticmethod
    def _parameters(params: Mapping[str, int | float | str]) -> dict:
        values = dict(NoiseAreaBreakoutStrategy.default_params, **params)
        for key in ("lookback_days", "max_entries_per_day"):
            value = values[key]
            if isinstance(value, bool) or not math.isfinite(value) or value < 1 or int(value) != value:
                raise ValueError(f"{key} must be a positive integer")
        for key in ("k", "initial_stop_mult", "trail_mult"):
            if not math.isfinite(values[key]) or values[key] <= 0:
                raise ValueError(f"{key} must be finite and positive")
        if not isinstance(values["one_per_direction"], bool):
            raise ValueError("one_per_direction must be a bool")
        if values["exit_mode"] not in ("vwap", "vwap_band", "staged_stop"):
            raise ValueError("exit_mode must be vwap, vwap_band or staged_stop")
        return values

    def indicators(self, bars: pd.DataFrame, params: Mapping[str, int | float | str]) -> pd.DataFrame:
        values = self._parameters(params)
        minute, flat = self._clock(bars)
        return _indicators(bars, minute, flat, values["k"], int(values["lookback_days"]))

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float | str]) -> pd.Series:
        values = self._parameters(params)
        minute, flat = self._clock(bars)
        stats = _indicators(bars, minute, flat, values["k"], int(values["lookback_days"]))
        sessions = session_dates(bars)
        days, unique_days = pd.factorize(sessions)
        calendar = self._blackout_calendar
        blocked = {i for i, day in enumerate(unique_days) if calendar and calendar.is_blackout(day)}
        if "symbol" in bars:
            if bars["symbol"].isna().any():
                raise ValueError("symbol must not be missing")
            symbols = bars["symbol"].to_numpy()
            blocked.update(days[1:][symbols[1:] != symbols[:-1]])

        mode = values["exit_mode"]
        cap = int(values["max_entries_per_day"])
        per_direction = values["one_per_direction"]
        stop = StagedStopManager(StagedStopConfig(atr_trail_mult=values["trail_mult"]))
        prices = bars[["open", "high", "low", "close"]].to_numpy()
        bands = stats[["sigma", "upper_ref", "ub", "lb", "vwap"]].to_numpy()
        targets = np.zeros(len(bars), dtype=int)
        day, target = -1, 0
        entered: set[int] = set()
        entry_count = 0
        entry_risk = 0.0
        for i, (session, clock, cutoff) in enumerate(zip(days, minute, flat)):
            if session != day:
                day, entry_count, target = session, 0, 0
                entered.clear()
                stop.reset()
            if day in blocked or clock < RTH_OPEN or clock >= cutoff - BAR_MINUTES:
                target = 0
                stop.reset()
                continue

            opening, high, low, close = prices[i]
            sigma, upper_ref, ub, lb, vwap = bands[i]
            if target:
                if mode == "staged_stop":
                    if not stop.is_active:
                        stop.open_position(target, opening, opening - target * entry_risk)
                    exit_now = stop.on_bar(high, low, close, sigma * upper_ref).stopped
                elif mode == "vwap":
                    exit_now = target * (close - vwap) < 0
                else:
                    level = np.maximum(vwap, ub) if target == 1 else np.minimum(vwap, lb)
                    exit_now = target * (close - level) < 0
                if exit_now:
                    target = 0
            else:
                candidate = 1 if close > ub else -1 if close < lb else 0
                if candidate and (candidate not in entered if per_direction else entry_count < cap):
                    target = candidate
                    entered.add(candidate)
                    entry_count += 1
                    entry_risk = max(TICK_SIZE, values["initial_stop_mult"] * sigma * upper_ref)
            targets[i] = target
        return pd.Series(targets, index=bars.index, name="signals")
