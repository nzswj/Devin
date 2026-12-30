"""Wave 16 Trial 09 plus PR #17 momentum, sharing one raw-1m execution slot."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import math
from typing import ClassVar

import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, SessionRiskLimits, backtest_magnified
from ..data import session_dates
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .macro_trend_60m import MacroTrend60mStrategy
from .mtf_5m_15m_60m_arbiter import (
    BREAKOUT, FLATTEN_AT, MACRO, NO_NEW_ENTRY_AFTER, OPENING, MultiTimeframeArbiter1m, MultiTimeframeSignals,
)
from .opening_hour_eod_runner import ENTRY_WINDOW
from .pr15_pr17_low_corr_arbiter import MOMENTUM, Pr15Pr17LowCorrArbiter1m


TIMEFRAMES = {OPENING: "5m", BREAKOUT: "15m", MOMENTUM: "15m", MACRO: "60m"}
_BASE = MultiTimeframeArbiter1m(macro=MacroTrend60mStrategy(16, 1.35, 2.20, 3.))


@dataclass(frozen=True)
class MultiTimeframe4SleeveArbiter1m:
    name: ClassVar[str] = "mtf_4sleeve_arbiter_1m"
    primary_params: ClassVar[tuple[str, ...]] = ("noise_mult", "stop_range_mult")
    priority: tuple[str, ...] = (OPENING, BREAKOUT, MOMENTUM, MACRO)
    max_stop_pct_of_B: float = .020
    max_losses_per_session: int = 1
    noise_mult: float = 1.30
    stop_range_mult: float = .15

    def __post_init__(self) -> None:
        if len(self.priority) != len(TIMEFRAMES) or set(self.priority) != TIMEFRAMES.keys():
            raise ValueError("priority must contain each of the four engines exactly once")
        if not 0 < self.max_stop_pct_of_B <= .020:
            raise ValueError("max_stop_pct_of_B must be in (0, 0.020]")
        if type(self.max_losses_per_session) is not int or self.max_losses_per_session < 1:
            raise ValueError("max_losses_per_session must be a positive integer")
        for name in self.primary_params:
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")

    def prepare(self, bars_5m: pd.DataFrame, bars_15m: pd.DataFrame, bars_60m: pd.DataFrame) -> MultiTimeframeSignals:
        opening, atr_5m = _BASE.opening.orders(bars_5m)
        dual = Pr15Pr17LowCorrArbiter1m(
            breakout_stop_atr=_BASE.breakout_stop_atr, compression=_BASE.compression,
            momentum_band_mult=self.noise_mult, momentum_stop_atr=self.stop_range_mult,
        )
        orders_15m, atr_15m = dual.orders(bars_15m)
        macro, atr_60m = _BASE.macro.prepare(bars_60m)
        return MultiTimeframeSignals(
            {OPENING: bars_5m, BREAKOUT: bars_15m, MOMENTUM: bars_15m, MACRO: bars_60m},
            {OPENING: opening, BREAKOUT: orders_15m[BREAKOUT], MOMENTUM: orders_15m[MOMENTUM], MACRO: macro},
            {OPENING: atr_5m, BREAKOUT: atr_15m, MOMENTUM: atr_15m, MACRO: atr_60m},
        )

    def replay(self, bars_1m: pd.DataFrame, signals: MultiTimeframeSignals, roll_sessions,
               costs: Costs = Costs()) -> BacktestResult:
        capital = yearly_capital(bars_1m)
        if any(not math.isfinite(b) or b <= 0 for b in capital):
            raise ValueError("annual B must be finite and positive for every session")
        limits = {
            day: SessionRiskLimits(capital[day.year], self.max_losses_per_session, self.max_stop_pct_of_B)
            for day in session_dates(bars_1m).unique()
        }
        macro_cutoff = datetime.combine(date.min, _BASE.macro.no_new_entry_after)
        windows = {OPENING: ENTRY_WINDOW, MACRO: (_BASE.macro.entry_start, (macro_cutoff - timedelta(seconds=1)).time())}
        arbiter = SingleSlotArbiter(
            tuple(EngineSpec(name, priority, None if name == MACRO else 1, entry_window=windows.get(name))
                  for priority, name in enumerate(self.priority)),
            ArbiterConfig(blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        return backtest_magnified(
            bars_1m, signals.bars[BREAKOUT], costs=costs, arbiter=arbiter, engine_orders=signals.orders,
            engine_signal_bars=signals.bars, engine_atrs=signals.atrs,
            engine_stop_configs={
                OPENING: StagedStopConfig(atr_trail_mult=_BASE.opening.trail_atr_mult, atr_trail_activate_r=2.),
                BREAKOUT: StagedStopConfig(1.75, 0., 2.75, .75, 2.75, 1.75),
                MOMENTUM: StagedStopConfig(1.50, 0., 3., 1.),
                MACRO: StagedStopConfig(1., 0., 2., 1., _BASE.macro.trail_atr_mult),
            },
            flatten_at=FLATTEN_AT, no_new_entry_after=NO_NEW_ENTRY_AFTER, session_risk_limits=limits,
        )
