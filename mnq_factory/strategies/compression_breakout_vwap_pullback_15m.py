"""Long-only, volatility-capped compression breakout and VWAP pullback."""

from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .vol_channel_breakout import _is_early_close


ENGINES = (EngineSpec("compression_breakout", 0), EngineSpec("vwap_trend_pullback", 1))
COOLDOWN_BARS = 24
MAX_HOLD_BARS = 192


def _wilder(values: pd.Series, window: int) -> pd.Series:
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def _stop_config(break_even: float, trail: float) -> StagedStopConfig:
    return StagedStopConfig(stage1_trigger_r=break_even, stage2_trigger_r=break_even + 1,
                            stage2_lock_r=0.75, atr_trail_mult=trail, atr_trail_activate_r=break_even)


def _schedule(bars: pd.DataFrame, sessions: pd.DatetimeIndex) -> tuple[np.ndarray, np.ndarray]:
    local = bars.index.tz_convert(EXCHANGE_TZ)
    minutes = np.asarray(local.hour * 60 + local.minute)
    early = {day: _is_early_close(day.date()) for day in sessions.unique()}
    partial = [early[day] for day in sessions]
    last_fill = np.where(partial, 12 * 60 + 15, 15 * 60)
    carry_check = np.where(partial, 12 * 60 + 30, 15 * 60 + 30)
    rth_close = np.where(partial, 13 * 60, 16 * 60)
    carry_window = (minutes >= carry_check) & (minutes < rth_close)
    carry_window[carry_window] = ~sessions[carry_window].duplicated()
    return (minutes >= 9 * 60 + 30) & (minutes < last_fill), carry_window


def _blackout(bars: pd.DataFrame, sessions: pd.DatetimeIndex, switches: np.ndarray) -> RollBlackoutCalendar:
    if "roll_dates" not in bars.attrs:
        raise ValueError("compression breakout requires explicit roll dates (use --roll-dates)")
    dates = pd.DatetimeIndex(bars.attrs["roll_dates"])
    if dates.hasnans or dates.tz is not None or not dates.equals(dates.normalize()):
        raise ValueError("roll dates must be timezone-naive calendar dates")
    roll_sessions = dates + pd.to_timedelta(np.where(dates.day_of_week >= 5, 7 - dates.day_of_week, 0), unit="D")
    blocked = roll_sessions.union(roll_sessions - pd.offsets.BDay(1))
    if not sessions[switches].isin(blocked).all() or not sessions[switches - 1].isin(blocked).all():
        raise ValueError("contract switch outside the configured roll blackout")
    return RollBlackoutCalendar(blocked)


@register_strategy
class CompressionBreakoutVwapPullback15m(Strategy):
    name = "compression_breakout_vwap_pullback_15m"
    default_params = {
        "channel": 20, "compression": 0.85, "volatility_cap": 0.0045, "trend_ema": 240,
        "pullback_depth_atr": 0.75, "breakout_stop_atr": 3.00, "breakout_break_even_r": 1.75,
        "breakout_trail_atr": 2.75, "pullback_stop_atr": 1.90, "pullback_break_even_r": 1.25,
        "pullback_trail_atr": 1.90, "pullback_trend_exit": 0,
    }
    primary_params = ("channel", "compression", "volatility_cap", "pullback_stop_atr")

    def _indicators(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.DataFrame:
        chunks = []
        for _, block in bars.groupby(bars["symbol"].ne(bars["symbol"].shift()).cumsum(), sort=False):
            opening, high, low, close, volume, session = (
                block[k] for k in ("open", "high", "low", "close", "volume", "session")
            )
            previous = close.shift()
            tr = pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
            atr = _wilder(tr, 14)
            ema_length = int(params["trend_ema"])
            ema = close.ewm(span=ema_length, adjust=False, min_periods=ema_length).mean()
            trending = (close > ema) & (ema > ema.shift(24))
            ibs = (close - low) / (high - low).where(high > low)
            squeeze = (atr / _wilder(tr, 60)).shift().rolling(4).min() < params["compression"]
            upper = high.shift().rolling(int(params["channel"])).max()
            breakout = trending & squeeze & (close > upper) & (ibs >= 0.70)

            vwap = (((high + low + close) / 3) * volume).groupby(session).cumsum()
            vwap /= volume.groupby(session).cumsum().replace(0, np.nan)
            delta = close.diff()
            gains, losses = _wilder(delta.clip(lower=0), 2), _wilder(-delta.clip(upper=0), 2)
            rsi = 100 * gains / (gains + losses)
            deep = (vwap - close >= params["pullback_depth_atr"] * atr) & ((rsi < 15) | (ibs < 0.25))
            reclaim = (close > (high.shift() + low.shift()) / 2) & (close - previous > 0.10 * atr.shift())
            pullback = (trending & session.eq(session.shift()) & deep.shift(1, fill_value=False)
                        & reclaim & (close > opening) & (ibs >= 0.65))
            chunks.append(pd.DataFrame({
                ENGINES[0].name: breakout.astype(int), ENGINES[1].name: pullback.astype(int),
                "atr": atr, "ema": ema,
            }, index=block.index))
        return pd.concat(chunks)

    def _requests(self, bars, params, proposals, can_enter, carry_check, blocked):
        opening, high, low, close, sessions = (bars[k].to_numpy() for k in ("open", "high", "low", "close", "session"))
        atr, ema = proposals["atr"].to_numpy(), proposals["ema"].to_numpy()
        raw = proposals[[engine.name for engine in ENGINES]].to_numpy()
        permitted = (atr > 0) & (atr / close <= params["volatility_cap"])
        requests = np.zeros_like(raw)
        owners = np.full(len(bars), -1, dtype=int)
        managers = tuple(StagedStopManager(_stop_config(params[f"{engine}_break_even_r"], params[f"{engine}_trail_atr"]))
                         for engine in ("breakout", "pullback"))
        initial = params["breakout_stop_atr"], params["pullback_stop_atr"]
        owner, last_session, earliest = None, None, 0
        for i in range(len(bars)):
            if owner is not None:
                stop = managers[owner]
                if i == fill:
                    distance = max(TICK_SIZE, initial[owner] * atr[i - 1])
                    stop.open_position(1, opening[i], opening[i] - distance)
                    last_session = sessions[i]
                stopped = stop.on_bar(high[i], low[i], close[i], atr[i]).stopped
                trend_break = owner == 1 and params["pullback_trend_exit"] and close[i] < ema[i]
                loser_at_checkpoint = carry_check[i] and close[i] <= opening[fill]
                if stopped or trend_break or blocked[i] or loser_at_checkpoint or i - fill + 1 >= MAX_HOLD_BARS:
                    owner = None
                    stop.reset()
                    earliest = i + 1 + COOLDOWN_BARS
                else:
                    requests[i, owner] = 1
                    owners[i] = owner
            elif i >= earliest and can_enter[i] and not blocked[i] and permitted[i] and raw[i].any():
                if last_session is not None and last_session == sessions[i]:
                    continue
                requests[i] = raw[i]
                owner, fill = (0 if raw[i, 0] else 1), i + 1
                owners[i] = owner
        return requests, owners

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "15m") != "15m":
            raise ValueError("compression breakout requires 15m Globex bars")
        validate_bars(bars)
        utc = bars.index.tz_convert("UTC")
        if not utc.equals(utc.floor("15min")):
            raise ValueError("compression breakout requires 15m-aligned timestamps")
        if "symbol" not in bars or bars["symbol"].isna().any():
            raise ValueError("compression breakout requires dated contract symbols")
        if "volume" not in bars or not np.isfinite(bars["volume"]).all() or (bars["volume"] < 0).any():
            raise ValueError("compression breakout requires finite nonnegative volume")
        for key, value in params.items():
            if not math.isfinite(value) or (value not in (0, 1) if key == "pullback_trend_exit" else value <= 0):
                raise ValueError(f"invalid compression breakout parameter: {key}")
            if key in ("channel", "trend_ema") and int(value) != value:
                raise ValueError(f"{key} must be a positive integer")
        sessions = session_dates(bars)
        switches = np.flatnonzero(bars["symbol"].ne(bars["symbol"].shift()).to_numpy())[1:]
        calendar = _blackout(bars, sessions, switches)
        blackout = [day for day in sessions.unique() if calendar.is_blackout(day)]
        roll = sessions.isin(blackout)
        blocked = roll | np.r_[roll[1:], roll[-1]]
        can_enter, carry_check = _schedule(bars, sessions)
        requests, expected = self._requests(bars, params, self._indicators(bars, params), can_enter, carry_check, blocked)
        arbiter = SingleSlotArbiter(ENGINES, ArbiterConfig(blackout_calendar=calendar))
        result = arbiter.arbitrate(bars, {
            spec.name: pd.Series(requests[:, j], index=bars.index) for j, spec in enumerate(ENGINES)
        })
        names = np.array([*(spec.name for spec in ENGINES), None], dtype=object)
        if not np.array_equal(result.active_engine.to_numpy(), names[expected]):
            raise RuntimeError("slot allocation disagrees with staged-stop fills")
        return result.signals
