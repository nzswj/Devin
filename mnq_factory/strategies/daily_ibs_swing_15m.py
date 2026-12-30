"""Daily RTH IBS swing with next-open execution on start-stamped 15m bars."""

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
import math

import numpy as np
import pandas as pd

from ..arbiter import RollBlackoutCalendar
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .vol_channel_breakout import EARLY_FLAT_SIGNAL, FLAT_SIGNAL, RTH_OPEN, _is_early_close


def _roll_blackout(
    bars: pd.DataFrame, sessions: pd.DatetimeIndex, roll_dates: frozenset[date] | None,
) -> np.ndarray:
    if "symbol" in bars:
        symbols = bars["symbol"]
        if symbols.isna().any() or symbols.eq("").any():
            raise ValueError("roll handling requires a symbol on every bar")
        switched = symbols.ne(symbols.shift()).to_numpy(dtype=bool)
        switched[0] = False
        return sessions.isin(sessions[switched])
    if roll_dates is not None:
        # The manifest dates refer to UTC, not to Globex session labels.
        # The next calendar day's session can start on the manifest date.
        dates = roll_dates | {day + timedelta(days=1) for day in roll_dates}
        return np.isin(sessions.date, list(dates))
    calendar = RollBlackoutCalendar.quarterly_cme_equity_rolls(
        sessions[0].year, sessions[-1].year,
    )
    dates = [day for day in sessions.unique() if calendar.is_blackout(day)]
    return sessions.isin(dates)


def _daily_signals(
    bars: pd.DataFrame, sessions: pd.DatetimeIndex, minutes: np.ndarray,
    decision: np.ndarray, params: Mapping[str, int | float],
) -> pd.DataFrame:
    rth = (minutes >= RTH_OPEN) & (minutes <= decision)
    daily = bars.loc[rth].groupby(sessions[rth]).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"},
    )
    completed = sessions[minutes == decision]
    daily = daily.loc[daily.index.isin(completed)]
    close = daily["close"]
    span = daily["high"] - daily["low"]
    daily["ibs"] = (close - daily["low"]) / span.where(span > 0)
    daily["sma"] = close.rolling(int(params["trend_sma"])).mean()
    previous = close.shift()
    true_range = pd.concat(
        [span, (daily["high"] - previous).abs(), (daily["low"] - previous).abs()], axis=1,
    ).max(axis=1)
    daily["atr"] = true_range.rolling(int(params["atr_window"])).mean()
    daily["previous_high"] = daily["high"].shift()
    daily["previous_low"] = daily["low"].shift()
    if "rsi_entry" in params:
        change = close.diff().dropna()
        gain, loss = change.clip(lower=0), -change.clip(upper=0)
        averages = []
        for values in (gain, loss):
            seeded = values.rolling(2).mean().iloc[:2]
            averages.append(pd.concat([seeded, values.iloc[2:]]).ewm(alpha=0.5, adjust=False).mean())
        gain, loss = averages
        daily["rsi"] = (100 * gain / (gain + loss)).mask(gain + loss == 0, 50)
    else:
        daily["rsi"] = np.nan
    return daily


@register_strategy
class DailyIbsSwing15m(Strategy):
    name = "daily_ibs_swing_15m"
    default_params = {
        "ibs_entry": 0.35, "ibs_exit": 0.65, "trend_sma": 100,
        "atr_window": 14, "atr_stop": 1.25, "max_hold": 4,
    }
    primary_params = ("ibs_entry", "ibs_exit")

    def __init__(self, roll_dates: Iterable[date] | None = None) -> None:
        """Use per-bar symbols when present, else supplied UTC switch dates (no initial seed)."""
        self._roll_dates = (
            None if roll_dates is None else frozenset(pd.Timestamp(day).date() for day in roll_dates)
        )
        if self._roll_dates is not None and any(pd.isna(day) for day in self._roll_dates):
            raise ValueError("roll dates must not be missing")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "15m") != "15m":
            raise ValueError(f"{self.name} requires 15m intraday bars")
        ibs_exit = params.get("ibs_exit", math.inf)
        short_entry = params.get("short_entry", math.inf)
        if not 0 <= params["ibs_entry"] <= 1 or (
            "ibs_exit" in params and not params["ibs_entry"] < ibs_exit <= 1
        ):
            raise ValueError("IBS thresholds must be ordered within [0, 1]")
        if "short_entry" in params and not params["ibs_entry"] < short_entry <= 1:
            raise ValueError("short_entry must be above ibs_entry and at most 1")
        rsi_entry = params.get("rsi_entry", 100)
        rsi_exit = params.get("rsi_exit", math.inf)
        if ("rsi_entry" in params) != ("rsi_exit" in params) or (
            "rsi_entry" in params and not 0 <= rsi_entry < rsi_exit <= 100
        ):
            raise ValueError("RSI thresholds must be paired and ordered within [0, 100]")
        max_atr_pct = params.get("max_atr_pct", math.inf)
        if "max_atr_pct" in params and (not math.isfinite(max_atr_pct) or max_atr_pct <= 0):
            raise ValueError("max_atr_pct must be finite and positive")
        overnight = params.get("overnight", 0)
        if overnight not in (0, 1):
            raise ValueError("overnight must be 0 or 1")
        catastrophe_only = params.get("catastrophe_only", 0)
        if catastrophe_only not in (0, 1):
            raise ValueError("catastrophe_only must be 0 or 1")
        for key in ("trend_sma", "atr_window", "max_hold"):
            value = params[key]
            if not math.isfinite(value) or value < 1 or int(value) != value:
                raise ValueError(f"{key} must be a positive integer")
        if not math.isfinite(params["atr_stop"]) or params["atr_stop"] <= 0:
            raise ValueError("atr_stop must be finite and positive")
        if bars.empty:
            return pd.Series(0, index=bars.index, dtype=int)
        validate_bars(bars)
        utc = bars.index.tz_convert("UTC")
        if not utc.equals(utc.floor("15min")):
            raise ValueError(f"{self.name} requires 15m-aligned timestamps")

        sessions = session_dates(bars)
        day_id, days = pd.factorize(sessions)
        et = utc.tz_convert(EXCHANGE_TZ)
        minutes = (et.hour * 60 + et.minute).to_numpy()
        early = np.array([_is_early_close(day.date()) for day in days])[day_id]
        decision = np.where(early, EARLY_FLAT_SIGNAL, FLAT_SIGNAL)
        daily = _daily_signals(bars, sessions, minutes, decision, params)
        daily = daily.reindex(days)[["ibs", "sma", "atr", "previous_high", "previous_low", "rsi"]].to_numpy()

        blocked = _roll_blackout(bars, sessions, self._roll_dates)
        # A flat target must execute while the expiring contract is still quoted.
        extended = np.r_[blocked, False, False]
        safe = ~(extended[:-2] | extended[1:-1] | extended[2:])
        next_same_day = np.r_[day_id[1:] == day_id[:-1], False]
        next_quarter = np.r_[utc[1:] - utc[:-1] == pd.Timedelta(minutes=15), False]
        morning_exit = (minutes == RTH_OPEN - 15) & next_same_day & next_quarter
        morning_days = np.zeros(len(days) + 1, dtype=bool)
        morning_days[day_id[morning_exit]] = True
        stop_config = (
            StagedStopConfig(stage1_lock_r=-1, stage2_lock_r=-1) if catastrophe_only else
            StagedStopConfig(atr_trail_mult=1.25, atr_trail_activate_r=1.0)
        )
        manager = StagedStopManager(stop_config)
        targets = np.zeros(len(bars), dtype=int)
        entry_day = None
        trade_atr = 0.0
        for i, (opening, high, low, close) in enumerate(
            bars[["open", "high", "low", "close"]].itertuples(index=False, name=None)
        ):
            day = day_id[i]
            at_decision = minutes[i] == decision[i]
            exact_fill = next_same_day[i] and next_quarter[i]
            side = targets[i - 1] if i else 0
            if side:
                if not manager.is_active:
                    manager.open_position(side, opening, opening - side * params["atr_stop"] * trade_atr)
                    entry_day = day
                stopped = manager.on_bar(high, low, close, trade_atr).stopped
                if overnight:
                    exit_signal = day > entry_day and morning_exit[i]
                else:
                    exit_signal = day - entry_day + 1 >= params["max_hold"] and (
                        minutes[i] >= decision[i] or not next_same_day[i]
                    )
                    if at_decision and exact_fill:
                        ibs, _, _, previous_high, previous_low, rsi = daily[day]
                        if side == 1:
                            exit_signal |= ibs >= ibs_exit or close > previous_high or rsi >= rsi_exit
                        else:
                            exit_signal |= close < previous_low
                if safe[i] and not (stopped or exit_signal):
                    targets[i] = side
                else:
                    manager.reset()
            elif safe[i] and at_decision and exact_fill and not early[i]:
                if overnight and not morning_days[day + 1]:
                    continue
                ibs, sma, atr, _, _, rsi = daily[day]
                if not 0 < atr <= max_atr_pct * close:
                    continue
                if (ibs <= params["ibs_entry"] and close > sma
                        and ("rsi_entry" not in params or rsi <= rsi_entry)):
                    targets[i] = 1
                    trade_atr = atr
                elif ibs >= short_entry and close < sma:
                    targets[i] = -1
                    trade_atr = atr

        return pd.Series(targets, index=bars.index)
