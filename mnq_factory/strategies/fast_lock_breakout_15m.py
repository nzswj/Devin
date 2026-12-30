from collections.abc import Mapping
from datetime import date, time
import math

import numpy as np
import pandas as pd

from ..arbiter import RollBlackoutCalendar
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .vol_channel_breakout import RTH_OPEN, _is_early_close


_LATE_HOLIDAY_BARS = frozenset(map(date.fromisoformat, (
    "2020-11-27", "2020-12-24", "2021-11-26", "2022-11-25", "2023-07-03", "2023-11-24",
)))
_BAR = pd.Timedelta(minutes=15)


def _true_range(high, low, previous):
    return pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)


def _prior_daily_atr(bars, sessions, length):
    daily = bars.groupby(sessions).agg({"high": "max", "low": "min", "close": "last"})
    tr = _true_range(daily["high"], daily["low"], daily["close"].shift())
    seed = tr.rolling(length).mean().iloc[:length]
    atr = pd.concat([seed, tr.iloc[length:]]).ewm(alpha=1 / length, adjust=False).mean()
    return atr.shift().reindex(sessions).set_axis(bars.index)


@register_strategy
class FastLockBreakout15m(Strategy):
    """Symmetric RTH opening-range breakout; stop touches request next-open exits."""

    name = "fast_lock_breakout_15m"
    default_params = {
        "opening_bars": 3, "daily_atr_bars": 20, "atr_fast": 6,
        "vol_lo": 0.25, "vol_hi": 0.90, "stop_atr": 1.5,
        "stage1_r": 0.8, "stage2_r": 1.5, "stage2_lock_r": 0.75, "trail_atr": 1.25,
    }
    primary_params = ("vol_lo", "vol_hi", "stop_atr", "trail_atr")

    def __init__(
        self,
        blackout_calendar: RollBlackoutCalendar | None = None,
        early_close_last_bars: Mapping[date, time] | None = None,
    ) -> None:
        """Supply the data vendor's roll dates and any early-close timestamp overrides."""
        self._calendar = blackout_calendar
        self._early_last_bars = dict(early_close_last_bars or {})
        for stamp in self._early_last_bars.values():
            if (stamp.tzinfo is not None or stamp.second or stamp.microsecond or stamp.minute % 15
                    or not time(10, 0) <= stamp < time(15, 45)):
                raise ValueError("early close override must be an ET 15m bar start between 10:00 and 15:45")

    def _last_bar(self, day: date) -> int:
        stamp = self._early_last_bars.get(day)
        if stamp is not None:
            return stamp.hour * 60 + stamp.minute
        if day in _LATE_HOLIDAY_BARS:
            return 13 * 60
        return 12 * 60 + 45 if _is_early_close(day) else 15 * 60 + 45

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "15m") != "15m":
            raise ValueError("fast_lock_breakout_15m requires 15m intraday bars")
        validate_bars(bars)
        idx = bars.index
        utc = idx.tz_convert("UTC")
        if not utc.equals(utc.floor("15min")):
            raise ValueError("expected timestamps aligned to 15m bar starts")
        for key in ("opening_bars", "daily_atr_bars", "atr_fast"):
            value = params[key]
            if not math.isfinite(value) or value < 1 or int(value) != value:
                raise ValueError(f"{key} must be a positive integer")
        if (not all(math.isfinite(params[k]) for k in ("vol_lo", "vol_hi", "stop_atr"))
                or not 0 < params["vol_lo"] <= params["vol_hi"] or params["stop_atr"] <= 0):
            raise ValueError("expected positive stop ATR and an ordered positive volatility band")

        manager = StagedStopManager(StagedStopConfig(
            stage1_trigger_r=params["stage1_r"], stage1_lock_r=0.0,
            stage2_trigger_r=params["stage2_r"], stage2_lock_r=params["stage2_lock_r"],
            atr_trail_mult=params["trail_atr"], atr_trail_activate_r=params["stage1_r"],
        ))
        et = idx.tz_convert(EXCHANGE_TZ)
        minute = et.hour * 60 + et.minute
        in_rth = (RTH_OPEN <= minute) & (minute < 16 * 60)
        rth = bars.loc[in_rth]
        if rth.empty:
            return pd.Series(0, index=idx, dtype=int)
        minute = minute[in_rth]
        sessions = session_dates(rth)
        if not sessions.equals(pd.DatetimeIndex(et[in_rth].tz_localize(None).normalize(), name="date")):
            raise ValueError("RTH session dates must match the date in ET")
        calendar = self._calendar
        if calendar is None:
            calendar = RollBlackoutCalendar.quarterly_cme_equity_rolls(sessions[0].year, sessions[-1].year)
        group = rth.groupby(sessions, sort=False)
        high, low, close = (rth[col] for col in ("high", "low", "close"))
        tr = _true_range(high, low, group["close"].shift())
        atr = tr.ewm(span=params["atr_fast"], adjust=False, min_periods=int(params["atr_fast"])).mean()
        prior_atr = _prior_daily_atr(rth, sessions, int(params["daily_atr_bars"]))
        opening_end = RTH_OPEN + int(params["opening_bars"]) * 15
        forming = minute < opening_end
        upper = high.where(forming).groupby(sessions).cummax().groupby(sessions).ffill()
        lower = low.where(forming).groupby(sessions).cummin().groupby(sessions).ffill()
        count = pd.Series(forming, index=rth.index).groupby(sessions).cumsum()
        eligible = (~forming & count.eq(params["opening_bars"])
                    & ((upper - lower) / prior_atr).between(params["vol_lo"], params["vol_hi"]))
        breakout = np.select([close > upper, close < lower], [1, -1], default=0)

        target, pending_risk = 0, 0.0
        previous_day = previous_stamp = None
        order_due = False
        targets = np.zeros(len(rth), dtype=int)
        for i, (stamp, day, t, op, hi, lo, cl, bar_atr, valid, direction) in enumerate(zip(
            rth.index, sessions, minute, rth["open"], high, low, close, atr, eligible, breakout,
        )):
            if order_due and stamp != previous_stamp + _BAR:
                raise ValueError("missing consecutive 15m RTH bar while a position or order is active")
            previous_stamp = stamp
            if day != previous_day:
                flat_signal = self._last_bar(day.date()) - 15
                last_entry = min(14 * 60 + 30, flat_signal - 15)
                blackout = calendar.is_blackout(day)
                entered = False
                previous_day = day
            previous_target = target
            if blackout or t >= flat_signal:
                manager.reset()
                target = 0
            elif target:
                if not manager.is_active:
                    manager.open_position(target, op, op - target * pending_risk)
                    entered = True
                if manager.on_bar(hi, lo, cl, bar_atr).stopped:
                    target = 0
            elif not entered and 10 * 60 <= t + 15 <= last_entry and valid and direction and bar_atr > 0:
                target = int(direction)
                pending_risk = params["stop_atr"] * bar_atr
            order_due = bool(target or previous_target)
            targets[i] = target
        if order_due and previous_stamp != idx[-1]:
            raise ValueError("missing consecutive 15m RTH bar while a position or order is active")
        return pd.Series(targets, index=rth.index).reindex(idx, fill_value=0)
