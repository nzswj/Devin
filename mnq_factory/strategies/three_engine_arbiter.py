"""Replay three strategy families in one slot on raw one-minute bars."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
import math
from typing import ClassVar

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, SessionRiskLimits, backtest_magnified
from ..data import contract_switches, session_dates
from ..intraday import EXCHANGE_TZ, aggregate_minutes, dual_price_bars
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .opening_hour_eod_runner import ENGINE as OPENING
from .opening_hour_eod_runner import ENTRY_WINDOW, OpeningHourEodRunnerStrategy
from .pr15_pr17_low_corr_arbiter import (
    BREAKOUT, FLATTEN_AT, GROUP, MOMENTUM, NO_NEW_ENTRY_AFTER, PULLBACK, Pr15Pr17LowCorrArbiter1m,
)
from .vol_channel_breakout import _is_early_close


FAMILIES = {"PR #15": (BREAKOUT, PULLBACK), "PR #17": (MOMENTUM,), "PR #36": (OPENING,)}


def prior_day_regimes(bars_5m: pd.DataFrame, trend_lookback_sessions: int = 20, *,
                      daily_ema_period: int | None = None) -> pd.DataFrame:
    """Compute RTH efficiency, realized volatility and trend through the prior close."""
    adjusted, raw = dual_price_bars(bars_5m)
    days = session_dates(raw)
    clock = raw.index.tz_convert(EXCHANGE_TZ)
    minute = clock.hour * 60 + clock.minute
    early = {day for day in days.unique() if _is_early_close(day.date())}
    rth = (minute >= 570) & (minute < np.where(days.isin(early), 780, 960))
    close = adjusted["close"].loc[rth].groupby(days[rth]).last()
    raw_close = raw["close"].loc[rth].groupby(days[rth]).last()
    change = close.diff()
    path = change.abs().rolling(20).sum()
    er = close.diff(20).abs() / path.mask(path.eq(0), 1)
    returns = change / raw_close.shift()
    vol = returns.rolling(20).std() * math.sqrt(252)
    trend = close.diff(trend_lookback_sessions) / raw_close.shift(trend_lookback_sessions)
    regimes = pd.DataFrame({"er20": er, "ann_vol20": vol, "trend_return": trend})
    prior = regimes.reindex(days.unique()).ffill().shift()
    if daily_ema_period is not None:
        # The close-minus-EMA spread is identical on either side of a uniform
        # roll adjustment. Keep the initial contract basis to exclude future gaps.
        switches = contract_switches(raw)
        roll_gap = (raw["open"] - raw["close"].shift()).where(switches, 0.0).cumsum() if switches is not None else 0.0
        causal_close = (raw["close"] - roll_gap).loc[rth].groupby(days[rth]).last()
        ema = causal_close.ewm(span=daily_ema_period, min_periods=daily_ema_period, adjust=False).mean()
        prior[f"ema{daily_ema_period}_gap"] = (causal_close - ema).reindex(prior.index).shift()
    return prior


def expanding_vol_pause(prior_vol: pd.Series, percentile: float, min_obs: int) -> pd.Series:
    threshold = prior_vol.expanding(min_periods=min_obs).quantile(percentile).shift()
    return prior_vol.gt(threshold)


@dataclass(frozen=True)
class ThreeEngineSignals:
    bars_15m: pd.DataFrame
    bars_5m: pd.DataFrame
    orders: Mapping[str, EngineOrders]
    atr_15m: pd.Series
    atr_5m: pd.Series
    regimes: pd.DataFrame


@dataclass(frozen=True)
class ThreeEngineArbiter1m:
    name: ClassVar[str] = "three_engine_arbiter_1m"
    breakout_stop_atr: float = 2.50
    pullback_stop_atr: float = 1.55
    momentum_stop_atr: float = 0.12
    opening_min_efficiency: float = 0.64
    opening_stop_atr_mult: float = 1.55
    opening_trail_atr_mult: float = 5.0
    max_losses_per_day: int | None = None
    max_stop_pct_of_b: float | None = None
    chop_min_er20: float | None = None
    vol_regime_max_ann_vol: float | None = None
    dd_throttle_pct: float | None = None
    vol_pause_expanding_pct: float | None = None
    vol_pause_min_obs: int = 60
    short_require_downtrend: bool = False
    trend_lookback_sessions: int = 20
    long_require_uptrend: bool = False
    daily_ema_period: int | None = None

    def __post_init__(self) -> None:
        if self.max_losses_per_day is not None and (
            type(self.max_losses_per_day) is not int or self.max_losses_per_day < 1
        ):
            raise ValueError("max_losses_per_day must be a positive integer")
        for key in ("max_stop_pct_of_b", "chop_min_er20", "vol_regime_max_ann_vol", "dd_throttle_pct"):
            value = getattr(self, key)
            if value is not None and (not math.isfinite(value) or value <= 0 or (key == "chop_min_er20" and value > 1)):
                raise ValueError(f"invalid {key}")
        if self.vol_pause_expanding_pct is not None and not 0 <= self.vol_pause_expanding_pct <= 1:
            raise ValueError("vol_pause_expanding_pct must be between 0 and 1")
        for key in ("vol_pause_min_obs", "trend_lookback_sessions"):
            value = getattr(self, key)
            if type(value) is not int or value < 1:
                raise ValueError(f"{key} must be a positive integer")
        for key in ("short_require_downtrend", "long_require_uptrend"):
            if type(getattr(self, key)) is not bool:
                raise ValueError(f"{key} must be a boolean")
        if self.daily_ema_period is not None and (type(self.daily_ema_period) is not int or self.daily_ema_period < 2):
            raise ValueError("daily_ema_period must be an integer of at least 2")
        if self.long_require_uptrend and self.daily_ema_period is None:
            raise ValueError("long_require_uptrend requires daily_ema_period")

    def prepare(self, bars_1m: pd.DataFrame) -> ThreeEngineSignals:
        bars_15m, bars_5m = (aggregate_minutes(bars_1m, tf) for tf in ("15m", "5m"))
        dual = Pr15Pr17LowCorrArbiter1m(
            breakout_stop_atr=self.breakout_stop_atr, pullback_stop_atr=self.pullback_stop_atr,
            momentum_stop_atr=self.momentum_stop_atr,
        )
        opening = OpeningHourEodRunnerStrategy(
            or_minutes=15, min_efficiency=self.opening_min_efficiency, stop_atr_mult=self.opening_stop_atr_mult,
            trail_atr_mult=self.opening_trail_atr_mult,
        )
        orders, atr_15m = dual.orders(bars_15m)
        orders[OPENING], atr_5m = opening.orders(bars_5m)
        regimes = prior_day_regimes(bars_5m, self.trend_lookback_sessions, daily_ema_period=self.daily_ema_period)
        return ThreeEngineSignals(bars_15m, bars_5m, orders, atr_15m, atr_5m, regimes)

    def run(self, bars_1m: pd.DataFrame, roll_sessions, costs: Costs = Costs()) -> BacktestResult:
        return self.replay(bars_1m, self.prepare(bars_1m), roll_sessions, costs)

    def replay(self, bars_1m: pd.DataFrame, signals: ThreeEngineSignals, roll_sessions,
               costs: Costs = Costs()) -> BacktestResult:
        orders = dict(signals.orders)
        if self.vol_pause_expanding_pct is not None or self.short_require_downtrend or self.long_require_uptrend:
            pause = (expanding_vol_pause(signals.regimes["ann_vol20"], self.vol_pause_expanding_pct,
                                         self.vol_pause_min_obs)
                     if self.vol_pause_expanding_pct is not None else None)
            ema_gap = (signals.regimes[f"ema{self.daily_ema_period}_gap"]
                       if self.daily_ema_period is not None and (self.long_require_uptrend or self.short_require_downtrend)
                       else None)
            non_downtrend = (signals.regimes["trend_return"].ge(0)
                             if self.short_require_downtrend and ema_gap is None else None)
            for name, order in orders.items():
                days = session_dates(signals.bars_5m if name == OPENING else signals.bars_15m)
                entries = order.entries
                if pause is not None:
                    entries = entries.mask(days.map(pause).fillna(False), 0)
                if non_downtrend is not None:
                    entries = entries.mask(entries.lt(0) & days.map(non_downtrend).fillna(False), 0)
                if ema_gap is not None:
                    trend = days.map(ema_gap)
                    if self.long_require_uptrend:
                        entries = entries.mask(entries.gt(0) & ~(trend > 0), 0)
                    if self.short_require_downtrend:
                        entries = entries.mask(entries.lt(0) & ~(trend < 0), 0)
                orders[name] = replace(order, entries=entries)
        if self.chop_min_er20 is not None:
            chop = session_dates(signals.bars_15m).map(signals.regimes["er20"]) < self.chop_min_er20
            for name in (BREAKOUT, MOMENTUM):
                order = orders[name]
                orders[name] = replace(order, entries=order.entries.mask(chop, 0))

        limits = None
        if any(value is not None for value in (
            self.max_losses_per_day, self.max_stop_pct_of_b, self.vol_regime_max_ann_vol, self.dd_throttle_pct,
        )):
            capital = yearly_capital(bars_1m)
            limits = {}
            for day in session_dates(bars_1m).unique():
                benchmark = capital[day.year]
                if not math.isfinite(benchmark) or benchmark <= 0:
                    raise ValueError("annual B must be finite and positive for every session")
                losses, cap = self.max_losses_per_day, self.max_stop_pct_of_b
                if (self.vol_regime_max_ann_vol is not None
                        and signals.regimes.at[day, "ann_vol20"] > self.vol_regime_max_ann_vol):
                    losses, cap = 1, min(cap, 0.015) if cap is not None else 0.015
                limits[day] = SessionRiskLimits(benchmark, losses, cap)

        arbiter = SingleSlotArbiter(
            (
                EngineSpec(MOMENTUM, 0, 1, GROUP),
                EngineSpec(BREAKOUT, 1, 1, GROUP, "pr15"),
                EngineSpec(PULLBACK, 2, 1, GROUP, "pr15"),
                EngineSpec(OPENING, 3, 1, entry_window=ENTRY_WINDOW),
            ),
            ArbiterConfig(
                group_max_daily_losses={GROUP: 1}, blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs,
            ),
        )
        return backtest_magnified(
            bars_1m, signals.bars_15m, costs=costs, arbiter=arbiter, engine_orders=orders, atr=signals.atr_15m,
            engine_signal_bars={OPENING: signals.bars_5m}, engine_atrs={OPENING: signals.atr_5m},
            engine_stop_configs={
                MOMENTUM: StagedStopConfig(1.50, 0.0, 3.00, 1.0),
                BREAKOUT: StagedStopConfig(1.75, 0.0, 2.75, 0.75, 2.75, 1.75),
                PULLBACK: StagedStopConfig(1.25, 0.0, 2.25, 0.75, 1.90, 1.25),
                OPENING: StagedStopConfig(atr_trail_mult=self.opening_trail_atr_mult, atr_trail_activate_r=2.0),
            },
            flatten_at=FLATTEN_AT, no_new_entry_after=NO_NEW_ENTRY_AFTER, session_risk_limits=limits,
            dd_throttle_pct=self.dd_throttle_pct,
        )
