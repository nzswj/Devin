"""Five-minute, start-stamped RTH targets for the locked Wave 3 Track 1 strategy."""

from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..data import validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .vol_channel_breakout import _is_early_close


BAR_MINUTES = 5
RTH_OPEN = 9 * 60 + 30
RTH_CLOSE = 16 * 60
FLAT_BY = 15 * 60 + 55
EARLY_FLAT_BY = 12 * 60 + 30
ENGINE_ORDER = ("gap_cont", "orb", "pm_trend")


@register_strategy
class RthOrbGapStrategy(Strategy):
    name = "rth_orb_gap"
    default_params = {
        "stop_r20": 0.20,
        "pm_move_r20": 0.85,
        "pm_eff_min": 0.55,
        "be_r": 0.75,
        "lock1_r": 1.50,
        "or_max_r20": 0.30,
        "or_buf_r20": 0.05,
        "orb_minutes": 15,
        "max_trades_per_day": 1,
        "engines": ("orb", "pm_trend"),
        "min_gap_r20": 0.35,
    }
    primary_params = ("stop_r20", "pm_move_r20", "pm_eff_min")

    def __init__(self, blackout_calendar: RollBlackoutCalendar | None = None) -> None:
        self._blackout_calendar = blackout_calendar

    def generate_signals(
        self, bars: pd.DataFrame, params: Mapping[str, int | float | tuple[str, ...]],
    ) -> pd.Series:
        """Require RTH inputs. Stops request the next open, not a threshold fill."""
        if not {"session", "volume"}.issubset(bars) or bars.attrs.get("timeframe", "5m") != "5m":
            raise ValueError("rth_orb_gap requires 5m RTH OHLCV bars with ET session labels")
        validate_bars(bars)
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minutes = np.asarray(et.hour * 60 + et.minute)
        sessions = et.tz_localize(None).normalize()
        if (
            not bars.index.equals(bars.index.tz_convert("UTC").floor("5min").tz_convert(bars.index.tz))
            or not (sessions == pd.DatetimeIndex(bars["session"])).all()
            or not ((RTH_OPEN <= minutes) & (minutes < RTH_CLOSE)).all()
        ):
            raise ValueError("rth_orb_gap requires five-minute bar starts inside their ET RTH session")
        volume = bars["volume"].to_numpy(dtype=float)
        if not np.isfinite(volume).all() or (volume < 0).any():
            raise ValueError("volume must be finite and nonnegative")

        engines = params["engines"]
        if (
            not isinstance(engines, tuple) or not engines or len(set(engines)) != len(engines)
            or not set(engines).issubset(ENGINE_ORDER)
        ):
            raise ValueError("engines must be a nonempty tuple of unique registered engine names")
        orb_minutes = params["orb_minutes"]
        cap = params["max_trades_per_day"]
        if orb_minutes not in (15, 30) or type(cap) is not int or not 1 <= cap <= len(engines):
            raise ValueError("use a 15m/30m opening range and a valid daily trade cap")
        for key in ("stop_r20", "pm_move_r20", "or_max_r20", "min_gap_r20", "or_buf_r20"):
            if not math.isfinite(params[key]) or params[key] <= 0:
                raise ValueError(f"{key} must be finite and positive")
        if not 0 < params["pm_eff_min"] <= 1:
            raise ValueError("pm_eff_min must be in (0, 1]")
        stop_config = StagedStopConfig(stage1_trigger_r=params["be_r"], stage2_trigger_r=params["lock1_r"])

        groups = bars.groupby(sessions, sort=False)
        daily = groups.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
        ranges = daily.high - daily.low
        prior_close = daily.close.shift()
        blackouts = set()
        if "symbol" in bars:
            symbols = bars["symbol"]
            if symbols.isna().any():
                raise ValueError("contract symbols must not be missing")
            switched = symbols.ne(symbols.shift()).fillna(False).to_numpy(dtype=bool)
            if len(switched):
                switched[0] = False
            blackouts.update(sessions[switched].unique())
            ranges = ranges.where(groups["symbol"].nunique().eq(1))
            prior_close = prior_close.where(groups["symbol"].first().eq(groups["symbol"].last().shift()))
        if self._blackout_calendar is not None:
            blackouts.update(day for day in daily.index if self._blackout_calendar.is_blackout(day))

        r20 = ranges.rolling(20, min_periods=20).mean().shift()
        prices = bars[["open", "high", "low", "close"]].to_numpy(dtype=float)
        requests = {name: np.zeros(len(bars), dtype=np.int8) for name in engines}
        cutoffs = np.empty(len(bars), dtype=int)
        for day, locations in groups.indices.items():
            flat_by = EARLY_FLAT_BY if _is_early_close(day.date()) else FLAT_BY
            cutoffs[locations] = flat_by
            m = minutes[locations]
            scale = r20.at[day]
            if m[0] != RTH_OPEN or not math.isfinite(scale) or scale <= 0 or day in blackouts:
                continue
            o, h, l, c = prices[locations].T
            close_minutes = m + BAR_MINUTES
            move = (c - o[0]) / scale
            intraday_range = (np.maximum.accumulate(h) - np.minimum.accumulate(l)) / scale
            clean = abs(move) / np.maximum(intraday_range, np.finfo(float).eps) >= params["pm_eff_min"]
            candidates = {}
            if "gap_cont" in engines:
                gap = (o[0] - prior_close.at[day]) / scale
                candidates["gap_cont"] = np.where(
                    (m == RTH_OPEN) & (abs(gap) >= params["min_gap_r20"]) & (gap * move > 0),
                    np.sign(gap), 0,
                )
            if "orb" in engines:
                opening = m < RTH_OPEN + orb_minutes
                oh, ol = max(h[opening]), min(l[opening])
                prior = np.r_[np.nan, c[:-1]]
                buffer = params["or_buf_r20"]
                up = ((c - oh) / scale > buffer) & ((prior - oh) / scale <= buffer) & (move > 0)
                down = ((ol - c) / scale > buffer) & ((ol - prior) / scale <= buffer) & (move < 0)
                candidates["orb"] = np.where(
                    (opening.sum() == orb_minutes // BAR_MINUTES) & ((oh - ol) / scale <= params["or_max_r20"])
                    & clean & (close_minutes > 615) & (close_minutes <= 690),
                    np.where(up, 1, np.where(down, -1, 0)), 0,
                )
            if "pm_trend" in engines:
                v = volume[locations]
                cumulative_volume = np.cumsum(v)
                vwap = np.divide(np.cumsum((h + l + c) * v / 3), cumulative_volume,
                                 out=np.full(len(v), np.nan), where=cumulative_volume > 0)
                candidates["pm_trend"] = np.where(
                    (close_minutes > 780) & (close_minutes <= 870) & clean
                    & (abs(move) >= params["pm_move_r20"]) & (move * (c - vwap) > 0), np.sign(move), 0,
                )

            # Entry windows are disjoint, so a rejected request cannot inherit a stale fill.
            order = (("gap_cont", 615), ("orb", 735), ("pm_trend", flat_by))
            accepted = 0
            for name, scheduled_exit in order:
                if name not in candidates:
                    continue
                cutoff = min(scheduled_exit, flat_by)
                eligible = np.flatnonzero((candidates[name] != 0) & (close_minutes < cutoff))
                if not len(eligible):
                    continue
                i = eligible[0]
                side = int(candidates[name][i])
                requests[name][locations[i]] = side
                if i + 1 == len(m):
                    break
                if m[i + 1] != close_minutes[i]:
                    raise ValueError(f"missing contiguous entry fill on {day.date()}")
                stop = StagedStopManager(stop_config)
                price = o[i + 1]
                stop.open_position(side, price, price - side * params["stop_r20"] * scale)
                for j in range(i + 1, len(m)):
                    if close_minutes[j] >= cutoff or stop.on_bar(h[j], l[j], c[j]).stopped:
                        break
                    requests[name][locations[j]] = side
                accepted += 1
                if accepted == cap:
                    break

        calendar = RollBlackoutCalendar(blackouts)
        specs = [EngineSpec(name, ENGINE_ORDER.index(name), max_trades_per_day=1) for name in engines]
        arbiter = SingleSlotArbiter(specs, ArbiterConfig(blackout_calendar=calendar))
        signals = arbiter.arbitrate(bars, {k: pd.Series(v, index=bars.index) for k, v in requests.items()}).signals
        targets = signals.to_numpy() != 0
        pending = (targets | np.r_[False, targets[:-1]])[:-1]
        if (pending & ((sessions[:-1] != sessions[1:]) | (minutes[1:] > cutoffs[:-1]))).any():
            raise ValueError("missing RTH bars would carry exposure past the scheduled flatten")
        if (pending[:-1] & (cutoffs[1:-1] == EARLY_FLAT_BY) & (sessions[1:-1] != sessions[2:])).any():
            raise ValueError("missing early-close RTH bars would leave exposure until the final bar")
        return signals
