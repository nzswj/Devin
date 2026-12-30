from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, ArbiterResult, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import Costs
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy


RTH_OPEN = 9 * 60 + 30
ENTRY_END = 14 * 60
RTH_FLAT = 15 * 60 + 55
ENGINES = ("expansion_breakout", "rth_mean_reversion")


def _true_range(high: pd.Series, low: pd.Series, previous: pd.Series) -> pd.Series:
    return pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)


def _prior_daily(grouped, sma_days: int) -> pd.DataFrame:
    daily = grouped.agg({"high": "max", "low": "min", "close": "last"})
    previous = daily["close"].shift()
    if "symbol" in grouped.obj:
        symbol = grouped["symbol"].last()
        previous = previous.where(symbol.eq(symbol.shift()))
    tr = _true_range(daily["high"], daily["low"], previous)
    seeded = pd.concat([tr.rolling(14).mean().iloc[:14], tr.iloc[14:]])
    return pd.DataFrame({
        "atr": seeded.ewm(alpha=1 / 14, adjust=False).mean().shift(),
        "trend": (daily["close"] - daily["close"].rolling(sma_days).mean()).shift(),
    })


@register_strategy
class DualRegimeRTHStrategy(Strategy):
    name = "dual_regime_rth"
    default_params = {
        "trend_sma_days": 20, "breakout_trend_filter": 1, "opening_range_minutes": 30,
        "min_or_ratio": 0.25, "breakout_buffer_atr": 0.80, "breakout_stop_atr": 3.5,
        "breakout_trail_atr": 4.0, "breakout_stop_daily_cap_atr": 0.0, "breakout_breakeven_r": 1.0,
        "mr_stretch_atr": 2.5, "mr_min_rejection_ibs": 0.65, "mr_stop_atr": 2.0,
        "mr_max_day_range_ratio": 1.20, "max_risk_pct_b": 0.025,
        "breakout_entry_end_minute": ENTRY_END,
    }
    primary_params = ("breakout_buffer_atr", "mr_stretch_atr")

    def __init__(
        self, blackout_calendar: RollBlackoutCalendar | None = None, costs: Costs = Costs(),
    ) -> None:
        self._calendar = blackout_calendar
        self._arbiter = SingleSlotArbiter(
            [EngineSpec(name, priority, max_trades_per_day=1) for priority, name in enumerate(ENGINES)],
            ArbiterConfig(blackout_calendar=blackout_calendar, costs=costs),
        )

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        return self.arbitrate(bars, params).signals

    def arbitrate(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> ArbiterResult:
        if "session" not in bars or bars.attrs.get("timeframe") != "5m" or "volume" not in bars:
            raise ValueError("dual_regime_rth requires 5m RTH OHLCV with session dates")
        validate_bars(bars)
        days = session_dates(bars)
        local = bars.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
        minute = local.hour * 60 + local.minute
        if (
            not local.equals(local.floor("5min"))
            or not local.normalize().equals(days)
            or ((minute < RTH_OPEN) | (minute > RTH_FLAT) | (local.day_of_week >= 5)).any()
        ):
            raise ValueError("expected start-stamped 09:30–15:55 ET weekday RTH bars")
        if not np.isfinite(bars["volume"]).all() or (bars["volume"] < 0).any():
            raise ValueError("volume must be finite and nonnegative")
        if params.keys() != self.default_params.keys() or not all(map(math.isfinite, params.values())):
            raise ValueError("expected exactly the finite dual-regime parameters")
        if (
            params["trend_sma_days"] < 2 or params["trend_sma_days"] % 1
            or params["opening_range_minutes"] not in (30, 60)
            or params["min_or_ratio"] < 0 or params["breakout_stop_daily_cap_atr"] < 0
            or params["breakout_trend_filter"] not in (0, 1)
            or not 0 < params["breakout_breakeven_r"] <= 2
            or not 0.5 < params["mr_min_rejection_ibs"] <= 1
            or not 0 < params["max_risk_pct_b"] <= 1
            or not 10 * 60 <= params["breakout_entry_end_minute"] <= ENTRY_END
            or params["breakout_entry_end_minute"] % 5
            or any(params[key] <= 0 for key in (
                "breakout_buffer_atr", "breakout_stop_atr", "breakout_trail_atr",
                "mr_stretch_atr", "mr_stop_atr", "mr_max_day_range_ratio",
            ))
        ):
            raise ValueError("invalid dual-regime parameter value")

        opening, high, low, close, volume = (bars[key] for key in ("open", "high", "low", "close", "volume"))
        grouped = bars.groupby(days, sort=False)
        day_high = high.groupby(days, sort=False).cummax()
        day_low = low.groupby(days, sort=False).cummin()
        daily = _prior_daily(grouped, int(params["trend_sma_days"]))
        daily_atr = days.map(daily["atr"].where(daily["atr"] > 0))
        trend = days.map(daily["trend"]) / daily_atr
        range_ratio = (day_high - day_low) / daily_atr

        previous = close.groupby(days, sort=False).shift()
        atr = _true_range(high, low, previous).rolling(14).mean()
        atr = atr.where(atr > 0)
        typical = (high + low + close) / 3
        cumulative_volume = volume.groupby(days, sort=False).cumsum()
        vwap = (typical * volume).groupby(days, sort=False).cumsum() / cumulative_volume.where(cumulative_volume > 0)
        stretch = (close - vwap) / atr
        ibs = (close - low) / (high - low).where(high > low)

        or_minutes = int(params["opening_range_minutes"])
        opening_range = minute < RTH_OPEN + or_minutes
        ready = (
            ~opening_range
            & pd.Series(opening_range, index=bars.index).groupby(days, sort=False).cumsum().eq(or_minutes // 5)
        )
        or_high = high.where(opening_range).groupby(days, sort=False).transform("max")
        or_low = low.where(opening_range).groupby(days, sort=False).transform("min")
        buffer = params["breakout_buffer_atr"] * atr
        upper, lower = or_high + buffer, or_low - buffer
        or_ratio = (or_high - or_low) / daily_atr
        expanding = ready & (or_ratio >= params["min_or_ratio"])
        use_trend = params["breakout_trend_filter"]
        breakout = np.select(
            [expanding & ((trend > 0) | (use_trend == 0)) & (close > upper) & (previous <= upper) & (stretch > 0),
             expanding & ((trend < 0) | (use_trend == 0)) & (close < lower) & (previous >= lower) & (stretch < 0)],
            [1, -1],
        )
        mean_reversion = (
            ready & (or_ratio < params["min_or_ratio"]) & (trend > 0)
            & (range_ratio <= params["mr_max_day_range_ratio"])
            & (close >= or_low) & (close <= or_high) & (close < vwap)
            & ((vwap - low) / atr >= params["mr_stretch_atr"]) & (ibs >= params["mr_min_rejection_ibs"])
        )

        # The final observed open is the scheduled exit in historical replay.
        cutoff = grouped.cumcount(ascending=False).le(1).to_numpy()
        blackout_days = {day for day in days.unique() if self._calendar and self._calendar.is_blackout(day)}
        blackout = days.isin(blackout_days)
        next_minute = pd.Series(minute, index=bars.index).groupby(days, sort=False).shift(-1)
        entry_window = next_minute.le(ENTRY_END).to_numpy()
        breakout = np.where(next_minute.le(params["breakout_entry_end_minute"]), breakout, 0)
        targets = np.zeros((len(ENGINES), len(bars)), dtype=int)
        stops = (
            StagedStopManager(StagedStopConfig(
                stage1_trigger_r=params["breakout_breakeven_r"],
                atr_trail_mult=params["breakout_trail_atr"], atr_trail_activate_r=1.0,
            )),
            StagedStopManager(),
        )
        stop_width = (params["breakout_stop_atr"], params["mr_stop_atr"])
        daily_cap = params["breakout_stop_daily_cap_atr"]
        risk_budget = 0.20 * close * params["max_risk_pct_b"]
        owner = None
        side = 0
        entered = [False, False]
        previous_vwap = vwap.groupby(days, sort=False).shift()
        rows = zip(opening, high, low, close, atr, daily_atr, previous_vwap, breakout, mean_reversion, risk_budget)
        for i, (o, h, l, c, a, daily_a, mean, brk, mr, budget) in enumerate(rows):
            if i == 0 or days[i] != days[i - 1]:
                entered = [False, False]
            if owner is not None:
                stop = stops[owner]
                if i == entry:
                    stop.open_position(side, o, o - side * risk_at_signal)
                    entered[owner] = True
                touched = stop.on_bar(h, l, c, a).stopped
                reverted = owner == 1 and h >= mean
                if cutoff[i] or blackout[i] or touched or reverted:
                    stop.reset()
                    owner = None
                else:
                    targets[owner, i] = side
            elif not cutoff[i] and not blackout[i] and entry_window[i]:
                for engine, request in enumerate((brk, mr)):
                    if request and not entered[engine]:
                        risk = stop_width[engine] * a
                        if engine == 0 and daily_cap:
                            risk = min(risk, daily_cap * daily_a)
                        if risk > budget:
                            continue
                        owner, side = engine, int(request)
                        risk_at_signal = risk
                        entry = i + 1
                        targets[owner, i] = side
                        break

        return self._arbiter.arbitrate(
            bars, {name: pd.Series(targets[i], index=bars.index) for i, name in enumerate(ENGINES)},
        )
