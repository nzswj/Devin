"""Replay three strategy families in one slot on raw one-minute bars."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
import math
from typing import ClassVar

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, SessionRiskLimits, backtest_magnified
from ..data import session_dates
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


def prior_day_regimes(bars_5m: pd.DataFrame) -> pd.DataFrame:
    """Compute prior-closed-session 20d RTH efficiency and realized volatility."""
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
    return pd.DataFrame({"er20": er, "ann_vol20": vol}).reindex(days.unique()).ffill().shift()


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

    def __post_init__(self) -> None:
        if self.max_losses_per_day is not None and (
            type(self.max_losses_per_day) is not int or self.max_losses_per_day < 1
        ):
            raise ValueError("max_losses_per_day must be a positive integer")
        for key in ("max_stop_pct_of_b", "chop_min_er20", "vol_regime_max_ann_vol", "dd_throttle_pct"):
            value = getattr(self, key)
            if value is not None and (not math.isfinite(value) or value <= 0 or (key == "chop_min_er20" and value > 1)):
                raise ValueError(f"invalid {key}")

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
        return ThreeEngineSignals(bars_15m, bars_5m, orders, atr_15m, atr_5m, prior_day_regimes(bars_5m))

    def run(self, bars_1m: pd.DataFrame, roll_sessions, costs: Costs = Costs()) -> BacktestResult:
        return self.replay(bars_1m, self.prepare(bars_1m), roll_sessions, costs)

    def _engine_specs(self) -> tuple[EngineSpec, ...]:
        return (
            EngineSpec(MOMENTUM, 0, 1, GROUP),
            EngineSpec(BREAKOUT, 1, 1, GROUP, "pr15"),
            EngineSpec(PULLBACK, 2, 1, GROUP, "pr15"),
            EngineSpec(OPENING, 3, 1, entry_window=ENTRY_WINDOW),
        )

    def _five_minute_engines(self) -> tuple[str, ...]:
        return (OPENING,)

    def _engine_stop_configs(self) -> dict[str, StagedStopConfig]:
        return {
            MOMENTUM: StagedStopConfig(1.50, 0.0, 3.00, 1.0),
            BREAKOUT: StagedStopConfig(1.75, 0.0, 2.75, 0.75, 2.75, 1.75),
            PULLBACK: StagedStopConfig(1.25, 0.0, 2.25, 0.75, 1.90, 1.25),
            OPENING: StagedStopConfig(atr_trail_mult=self.opening_trail_atr_mult, atr_trail_activate_r=2.0),
        }

    def replay(self, bars_1m: pd.DataFrame, signals: ThreeEngineSignals, roll_sessions,
               costs: Costs = Costs()) -> BacktestResult:
        orders = dict(signals.orders)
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
            self._engine_specs(),
            ArbiterConfig(
                group_max_daily_losses={GROUP: 1}, blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs,
            ),
        )
        return backtest_magnified(
            bars_1m, signals.bars_15m, costs=costs, arbiter=arbiter, engine_orders=orders, atr=signals.atr_15m,
            engine_signal_bars=dict.fromkeys(self._five_minute_engines(), signals.bars_5m),
            engine_atrs=dict.fromkeys(self._five_minute_engines(), signals.atr_5m),
            engine_stop_configs=self._engine_stop_configs(),
            flatten_at=FLATTEN_AT, no_new_entry_after=NO_NEW_ENTRY_AFTER, session_risk_limits=limits,
            dd_throttle_pct=self.dd_throttle_pct,
        )
