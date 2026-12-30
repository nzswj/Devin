"""Four intraday engines trading a single MNQ slot with next-open execution.

On Globex-aligned hourly data 09:00 straddles the RTH open. The first
fully RTH bar (10:00) supplies the opening range and open proxy; on
RTH-aligned hourly data both come from the 09:30 bar.
"""

from collections.abc import Mapping
import math
from numbers import Real

import pandas as pd

from ..arbiter import ArbiterConfig, ArbiterResult, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, Costs
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopManager
from ..strategy import Strategy, register_strategy
from .vol_channel_breakout import RTH_OPEN, _is_early_close, _prior_daily


_ENGINES = (
    EngineSpec("orb", priority=1, group="breakout", max_trades_per_day=1),
    EngineSpec("trend_pullback", priority=2, group="trend", max_trades_per_day=2),
    EngineSpec("vol_expansion", priority=3, group="breakout", max_trades_per_day=1),
    EngineSpec("vwap_reversion", priority=4, group="reversion", max_trades_per_day=1),
)


def _cross(previous: float, close: float, level: float, side: int) -> bool:
    return side * (previous - level) <= 0 < side * (close - level)


@register_strategy
class MultiEngineIntraday(Strategy):
    name = "multi_engine_intraday"
    default_params = {
        "daily_atr_window": 14,
        "daily_ema_window": 20,
        "intraday_atr_window": 14,
        "orb_atr_mult": 0.10,
        "pullback_ema": 8,
        "slow_ema": 21,
        "vol_k": 0.60,
        "vwap_z": 1.75,
        "stop_atr_mult": 1.25,
    }
    primary_params = ("orb_atr_mult", "pullback_ema", "vol_k", "vwap_z")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        return self._run(bars, params).signals

    def _run(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> ArbiterResult:
        interval = {"15m": 15, "60m": 60}.get(bars.attrs.get("timeframe", "15m"))
        if interval is None or not {"session", "volume"}.issubset(bars.columns):
            raise ValueError("multi_engine_intraday requires 15m or 60m bars with session and volume")
        validate_bars(bars)
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minutes = et.hour * 60 + et.minute
        utc = bars.index.tz_convert("UTC")
        if not utc.equals(utc.floor("min")) or (
            minutes % (15 if interval == 15 else 30) != 0
        ).any():
            raise ValueError("timestamps must be aligned to the configured bar interval")
        days = session_dates(bars)
        if not days.equals((et.tz_localize(None) + pd.Timedelta(hours=6)).normalize()):
            raise ValueError("session dates must follow the 18:00 ET Globex boundary")
        volume = bars["volume"]
        if not volume.map(math.isfinite).all() or (volume < 0).any():
            raise ValueError("volume must be finite and nonnegative")
        unknown = params.keys() - self.default_params.keys()
        if unknown:
            raise ValueError(f"unknown parameters: {', '.join(sorted(unknown))}")
        p = dict(self.default_params, **params)
        for key, value in p.items():
            if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{key} must be finite and positive")
            if (key.endswith("_window") or key in ("pullback_ema", "slow_ema")) and int(value) != value:
                raise ValueError(f"{key} must be an integer")
        if p["pullback_ema"] >= p["slow_ema"]:
            raise ValueError("pullback_ema must be shorter than slow_ema")

        prior = _prior_daily(bars, int(p["daily_atr_window"]), int(p["daily_ema_window"]))
        open_, high, low, close, vol = bars[["open", "high", "low", "close", "volume"]].to_numpy().T
        prior_close, daily_atr, daily_ema = prior.to_numpy().T
        closing = bars["close"]
        fast = closing.ewm(span=p["pullback_ema"], min_periods=int(p["pullback_ema"]), adjust=False).mean().to_numpy()
        slow = closing.ewm(span=p["slow_ema"], min_periods=int(p["slow_ema"]), adjust=False).mean().to_numpy()
        tr = pd.concat([
            bars["high"] - bars["low"],
            (bars["high"] - closing.shift()).abs(),
            (bars["low"] - closing.shift()).abs(),
        ], axis=1).max(axis=1)
        window = int(p["intraday_atr_window"])
        atr = tr.ewm(alpha=1 / window, min_periods=window, adjust=False).mean().to_numpy()

        arbiter = SingleSlotArbiter(_ENGINES, ArbiterConfig(
            group_max_daily_losses={"breakout": 2, "trend": 2, "reversion": 1},
            group_loss_halt_dollars={"breakout": 400.0, "trend": 400.0, "reversion": 250.0},
            blackout_calendar=RollBlackoutCalendar.quarterly_cme_equity_rolls(
                days[0].year, days[-1].year, days_before=1, days_after=0,
            ),
            flatten_on_blackout=True,
            costs=Costs(),
        ))
        stop = StagedStopManager()
        session = day_open = None
        range_end = range_count = 0
        range_high, range_low = -math.inf, math.inf
        turnover = session_volume = 0.0
        range_bars = 2 if interval == 15 else 1
        minute_of_day = minutes.to_numpy()

        def requests(i: int, owner: str | None, side: int, fill_day: pd.Timestamp) -> dict[str, int]:
            nonlocal session, day_open, range_end, range_count, range_high, range_low, turnover, session_volume
            day, minute = days[i], minute_of_day[i]
            if day != session:
                session, day_open = day, None
                range_end = range_count = 0
                range_high, range_low = -math.inf, math.inf
                turnover = session_volume = 0.0

            if day_open is None and (minute == RTH_OPEN or (interval == 60 and minute == 600)):
                day_open = open_[i]
                range_end = minute + range_bars * interval
            next_range_bar = range_end - (range_bars - range_count) * interval
            if day_open is not None and range_count < range_bars and minute == next_range_bar:
                range_count += 1
                range_high = max(range_high, high[i])
                range_low = min(range_low, low[i])
            if minute >= RTH_OPEN:
                session_volume += vol[i]
                turnover += (high[i] + low[i] + close[i]) / 3 * vol[i]
            vwap = turnover / session_volume if session_volume else math.nan

            early = _is_early_close(day.date())
            last_exit = 12 * 60 + 45 if early else 15 * 60 + 45
            flat_signal = last_exit - (last_exit - minute) % interval - interval
            flatten = minute >= flat_signal or fill_day != day
            if owner is not None:
                if not stop.is_active:
                    risk = max(TICK_SIZE, p["stop_atr_mult"] * atr[i - 1])
                    stop.open_position(side, open_[i], open_[i] - side * risk)
                if (
                    stop.on_bar(high[i], low[i], close[i]).stopped
                    or flatten
                    or (owner == "vwap_reversion" and side * (close[i] - vwap) >= 0)
                ):
                    stop.reset()
                    return {}
                return {owner: side}

            stop.reset()
            entry_cutoff = 12 * 60 if early else 15 * 60
            if flatten or minute >= entry_cutoff or day_open is None or not atr[i] > 0 or i == 0:
                return {}

            direction = int(prior_close[i] > daily_ema[i]) - int(prior_close[i] < daily_ema[i])
            previous, current = close[i - 1], close[i]
            decisions = {}
            if direction and daily_atr[i] > 0:
                edge = range_high if direction == 1 else range_low
                if range_count == range_bars and minute >= range_end and _cross(
                    previous, current, edge + direction * p["orb_atr_mult"] * daily_atr[i], direction,
                ):
                    decisions["orb"] = direction
                if (
                    direction * (fast[i] - slow[i]) > 0
                    and direction * ((low[i] if direction == 1 else high[i]) - fast[i - 1]) <= 0
                    and direction * (current - fast[i - 1]) > 0
                ):
                    decisions["trend_pullback"] = direction
                if _cross(previous, current, day_open + direction * p["vol_k"] * daily_atr[i], direction):
                    decisions["vol_expansion"] = direction
            if minute >= 11 * 60 and session_volume > 0:
                stretch = (current - vwap) / atr[i]
                if stretch <= -p["vwap_z"] and current > open_[i]:
                    decisions["vwap_reversion"] = 1
                elif stretch >= p["vwap_z"] and current < open_[i]:
                    decisions["vwap_reversion"] = -1
            return decisions

        return arbiter.arbitrate_dynamic(bars, requests)
