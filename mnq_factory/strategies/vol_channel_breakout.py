"""15-minute volatility channel breakout using prior Globex session data.

Bars are start-stamped. Stops and targets are checked against bar extremes
and request a next-open exit, not a fill at the threshold. The 15:30 ET bar
requests a flat position at the 15:45 ET open on a regular session; there is
no 15:55 timestamp. For scheduled CME Equity Index 13:00 ET holiday halts,
entries stop at noon and the 12:30 ET bar requests a 12:45 ET exit.
If a bar is missing, the engine fills at the next available open instead.
"""

from collections.abc import Mapping
from datetime import date, timedelta
import math

import pandas as pd

from ..data import contract_switches, session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..strategy import Strategy, register_strategy


RTH_OPEN = 9 * 60 + 30
ENTRY_CUTOFF = 15 * 60
FLAT_SIGNAL = 15 * 60 + 30
EARLY_ENTRY_CUTOFF = 12 * 60
EARLY_FLAT_SIGNAL = 12 * 60 + 30


def _observed_weekday(holiday: date) -> date:
    return holiday + timedelta(days={5: -1, 6: 1}.get(holiday.weekday(), 0))


def _is_early_close(day: date) -> bool:
    year, month, day_of_month, weekday = day.year, day.month, day.day, day.weekday()
    if month == 7:
        return (day_of_month == 3 and weekday < 5) or day == _observed_weekday(date(year, 7, 4))
    if month == 6:
        return year >= 2022 and day == _observed_weekday(date(year, 6, 19))
    if month == 11:
        return (weekday == 3 and 22 <= day_of_month <= 28) or (weekday == 4 and 23 <= day_of_month <= 29)
    if month == 12:
        return day_of_month == 24 and weekday < 5
    return weekday == 0 and (
        (month in (1, 2) and 15 <= day_of_month <= 21)
        or (month == 5 and day_of_month >= 25)
        or (month == 9 and day_of_month <= 7)
    )


def _prior_daily(bars: pd.DataFrame, atr_window: int, ema_window: int) -> pd.DataFrame:
    daily = bars.groupby("session").agg({"high": "max", "low": "min", "close": "last"})
    close = daily["close"]
    prior_close = close.shift()
    true_range = pd.concat([
        daily["high"] - daily["low"],
        (daily["high"] - prior_close).abs(),
        (daily["low"] - prior_close).abs(),
    ], axis=1).max(axis=1).astype(float)
    atr_seed = true_range.rolling(atr_window).mean().iloc[:atr_window]
    atr_input = pd.concat([atr_seed, true_range.iloc[atr_window:]])
    daily["atr"] = atr_input.ewm(alpha=1 / atr_window, adjust=False).mean()
    daily["ema"] = close.ewm(span=ema_window, min_periods=ema_window, adjust=False).mean()
    return daily[["close", "atr", "ema"]].shift().reindex(session_dates(bars))


@register_strategy
class VolChannelBreakout(Strategy):
    name = "vol_channel_breakout"
    default_params = {
        "atr_window": 14,
        "ema_window": 50,
        "k_long": 0.6,
        "k_short": 0.8,
        "use_daily_ema_filter": 1,
        "sl_mult": 1.0,
        "tp_mult": 2.0,
    }
    primary_params = ("k_long", "k_short", "sl_mult", "tp_mult")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "15m") != "15m":
            raise ValueError("vol_channel_breakout requires 15m intraday bars")
        validate_bars(bars)
        utc = bars.index.tz_convert("UTC")
        off_grid = utc != utc.floor("15min")
        switches = contract_switches(bars)
        rolls = switches.to_numpy() if switches is not None else [False] * len(bars)
        if off_grid.any() and (switches is None or not rolls[off_grid].all()):
            raise ValueError("vol_channel_breakout requires 15m-aligned timestamps")
        for key in ("atr_window", "ema_window"):
            value = params[key]
            if not math.isfinite(value) or value < 1 or int(value) != value:
                raise ValueError(f"{key} must be a positive integer")
        for key in self.primary_params:
            if not math.isfinite(params[key]) or params[key] <= 0:
                raise ValueError(f"{key} must be finite and positive")
        use_filter = params["use_daily_ema_filter"]
        if use_filter not in (0, 1):
            raise ValueError("use_daily_ema_filter must be 0 or 1")

        prior = _prior_daily(bars, int(params["atr_window"]), int(params["ema_window"]))
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minutes = et.hour * 60 + et.minute
        rows = bars[["open", "high", "low", "close"]].itertuples(index=False, name=None)
        daily_rows = prior.itertuples(index=False, name=None)
        k_long, k_short = params["k_long"], params["k_short"]
        sl_mult, tp_mult = params["sl_mult"], params["tp_mult"]

        targets = []
        position = 0
        entry_price = entry_atr = day_open = session = None
        for day, minute, roll, (opening, high, low, close), (prev_close, atr, ema) in zip(
            prior.index, minutes, rolls, rows, daily_rows
        ):
            new_session = day != session
            if new_session:
                session, day_open = day, None
                if _is_early_close(day.date()):
                    entry_cutoff, flat_signal = EARLY_ENTRY_CUTOFF, EARLY_FLAT_SIGNAL
                else:
                    entry_cutoff, flat_signal = ENTRY_CUTOFF, FLAT_SIGNAL
            in_entry_window = RTH_OPEN <= minute < entry_cutoff
            if in_entry_window and day_open is None:
                day_open = opening

            if minute >= flat_signal or (new_session and position):
                position = 0
                entry_price = None
            elif position:
                if entry_price is None or roll:
                    entry_price, entry_atr = opening, atr
                if position == 1:
                    exit_position = (
                        low <= entry_price - sl_mult * entry_atr
                        or high >= entry_price + tp_mult * entry_atr
                    )
                else:
                    exit_position = (
                        high >= entry_price + sl_mult * entry_atr
                        or low <= entry_price - tp_mult * entry_atr
                    )
                if exit_position:
                    position = 0
                    entry_price = None
            elif in_entry_window and atr > 0:
                if close > day_open + k_long * atr and (not use_filter or prev_close > ema):
                    position = 1
                elif close < day_open - k_short * atr and (not use_filter or prev_close < ema):
                    position = -1
            targets.append(position)

        return pd.Series(targets, index=bars.index, dtype=int)
