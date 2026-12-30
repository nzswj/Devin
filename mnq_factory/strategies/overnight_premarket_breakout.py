from collections.abc import Iterable, Mapping
from datetime import date
import math
from pathlib import Path

import numpy as np
import pandas as pd

from ..arbiter import RollBlackoutCalendar
from ..data import validate_bars
from ..intraday import EXCHANGE_TZ, OHLCV
from ..stops import StagedStopManager
from ..strategy import Strategy, register_strategy


_BAR = pd.Timedelta(minutes=15)
_OPEN = 2 * 60
_LAST_ENTRY = 8 * 60 + 30
_FLAT_BAR = 9 * 60
_FLAT_FILL = _FLAT_BAR + 15


def _exchange_clock(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    return index.tz_convert(EXCHANGE_TZ).tz_localize(None)


def _minute(clock: pd.DatetimeIndex) -> np.ndarray:
    return (60 * clock.hour + clock.minute).to_numpy()


def _check_interval(index: pd.DatetimeIndex) -> None:
    if not index.equals(index.floor(_BAR)):
        raise ValueError("overnight_premarket_breakout requires 15-minute bar starts")


def load_databento_15m_with_rolls(
    bars_path: str | Path, rolls_path: str | Path,
) -> tuple[pd.DataFrame, tuple[pd.Timestamp, ...]]:
    """Return UTC start-stamped bars and the Globex dates of actual contract switches.

    The roll CSV uses UTC calendar dates; its first row identifies the starting
    contract, not a switch. Missing execution bars are flagged before scoring;
    the affected sessions remain in the daily benchmark and equity series.
    """
    raw = pd.read_csv(bars_path, dtype={"symbol": "string"})
    required = {"ts", "symbol", *OHLCV}
    if not required.issubset(raw.columns) or raw["symbol"].isna().any():
        raise ValueError("Databento bars require ts, symbol and OHLCV")
    stamps = raw.pop("ts").astype("string")
    if not stamps.str.endswith(("+00:00", "Z"), na=False).all():
        raise ValueError("Databento timestamps must have UTC offsets")
    raw.index = pd.DatetimeIndex(pd.to_datetime(stamps, format="mixed", utc=True), name="timestamp")
    clock = _exchange_clock(raw.index)
    raw["session"] = (clock + pd.Timedelta(hours=6)).normalize()
    in_session = (raw["session"].dt.dayofweek < 5) & (clock.hour != 17)
    bars = raw.loc[in_session].copy()
    validate_bars(bars)
    _check_interval(bars.index)
    if not np.isfinite(bars["volume"]).all() or (bars["volume"] < 0).any():
        raise ValueError("Databento volume must be finite and nonnegative")

    rolls = pd.read_csv(rolls_path, dtype="string")
    if not {"ts", "symbol"}.issubset(rolls.columns):
        raise ValueError("Databento roll CSV requires ts and symbol")
    switches = bars.loc[bars["symbol"].ne(bars["symbol"].shift()).fillna(True), ["symbol", "session"]]
    observed = list(zip(switches.index.strftime("%Y-%m-%d"), switches["symbol"]))
    if observed != list(zip(rolls["ts"], rolls["symbol"])):
        raise ValueError("roll CSV must match the UTC dates and symbols of the Databento runs")
    roll_sessions = tuple(switches["session"].iloc[1:].drop_duplicates())

    scheduled = set(range(_OPEN, _LAST_ENTRY + 1, 15))
    unavailable = []
    for day, clocks in pd.Series(_minute(clock[in_session]), index=bars.index).groupby(bars["session"]):
        present = set(clocks)
        if (scheduled & present) and (
            not {_FLAT_BAR, _FLAT_FILL}.issubset(present)
            or any(minute not in present and minute - 15 in present for minute in scheduled)
        ):
            unavailable.append(day)
    bars["source"] = "Databento MNQ"
    bars.attrs.update(
        timeframe="15m", filtered_out_of_session=int((~in_session).sum()),
        unavailable_premarket_sessions=tuple(unavailable),
    )
    return bars, roll_sessions


@register_strategy
class OvernightPremarketBreakout(Strategy):
    """Trial 20: buy below the completed Asian low; never re-enter that session."""

    name = "overnight_premarket_breakout"
    default_params = {"atr_window": 14, "entry_buffer_atr": 0.0, "stop_atr_mult": 3.5}
    primary_params = ("atr_window", "entry_buffer_atr", "stop_atr_mult")

    def __init__(self, roll_session_dates: Iterable[date | pd.Timestamp] = ()) -> None:
        self.roll_calendar = RollBlackoutCalendar(roll_session_dates)

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "15m") != "15m":
            raise ValueError("overnight_premarket_breakout requires 15-minute intraday bars")
        validate_bars(bars)
        _check_interval(bars.index.tz_convert("UTC"))
        window, buffer, multiple = (params[key] for key in self.primary_params)
        if isinstance(window, bool) or not math.isfinite(window) or window < 1 or int(window) != window:
            raise ValueError("atr_window must be a positive integer")
        if not math.isfinite(buffer) or buffer < 0 or not math.isfinite(multiple) or multiple <= 0:
            raise ValueError("entry_buffer_atr must be nonnegative and stop_atr_mult positive")

        minutes = _minute(_exchange_clock(bars.index))
        sessions = pd.DatetimeIndex(bars["session"])
        opening, high, low, close = (bars[column] for column in ("open", "high", "low", "close"))
        previous = close.shift()
        if "symbol" in bars:
            previous = previous.where(bars["symbol"].eq(bars["symbol"].shift()))
        true_range = pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
        if "symbol" in bars:
            atr = true_range.groupby(bars["symbol"], sort=False).transform(
                lambda values: values.shift().rolling(int(window)).mean()
            )
        else:
            atr = true_range.shift().rolling(int(window)).mean()
        asian = (minutes >= 18 * 60) | (minutes <= _OPEN - 15)
        asian_low = low.loc[asian].groupby(bars["session"]).min().reindex(sessions).to_numpy()
        enter = close.to_numpy() < asian_low - buffer * atr.to_numpy()
        roll_days = [day for day in sessions.unique() if self.roll_calendar.is_blackout(day)]
        blocked = sessions.isin(roll_days) | sessions.isin(bars.attrs.get("unavailable_premarket_sessions", ()))

        stop = StagedStopManager()
        targets = np.zeros(len(bars), dtype=int)
        session = fill_due = exit_due = None
        used, risk = False, 0.0
        for i, (stamp, day, minute, skip, op, hi, lo, cl, vol, buy) in enumerate(zip(
            bars.index, sessions, minutes, blocked, opening, high, low, close, atr, enter,
        )):
            if exit_due is not None:
                if stamp != exit_due:
                    raise ValueError(f"missing scheduled 09:15 ET flatten fill at {exit_due}")
                exit_due = None
            if day != session:
                if stop.is_active or fill_due is not None:
                    raise ValueError("position crossed a Globex session")
                session, used = day, False
            if fill_due is not None:
                if stamp != fill_due or skip:
                    raise ValueError(f"missing scheduled entry fill at {fill_due}")
                stop.open_position(1, op, op - risk)
                fill_due = None
            if stop.is_active:
                if minute == _FLAT_BAR:
                    exit_due = stamp + _BAR
                    stop.reset()
                elif minute > _FLAT_BAR:
                    raise ValueError("missing scheduled 09:00 ET flatten signal bar")
                elif not stop.on_bar(hi, lo, cl).stopped:
                    targets[i] = 1
            elif not skip and not used and _OPEN <= minute + 15 <= _LAST_ENTRY and buy and vol > 0:
                used = True
                fill_due = stamp + _BAR
                risk = multiple * vol
                targets[i] = 1
        return pd.Series(targets, index=bars.index)
