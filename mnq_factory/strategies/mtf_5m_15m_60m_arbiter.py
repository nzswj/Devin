"""Native 5m, 15m and 60m signals competing for one raw-1m execution slot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import math
from typing import ClassVar

import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, SessionRiskLimits, backtest_magnified
from ..data import session_dates
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .macro_trend_60m import MacroTrend60mStrategy
from .opening_hour_eod_runner import ENGINE as OPENING, ENTRY_WINDOW, OpeningHourEodRunnerStrategy
from .pr15_pr17_low_corr_arbiter import BREAKOUT, Pr15Pr17LowCorrArbiter1m


MACRO = MacroTrend60mStrategy.name
TIMEFRAMES = {OPENING: "5m", BREAKOUT: "15m", MACRO: "60m"}
NO_NEW_ENTRY_AFTER = time(16, 25)
FLATTEN_AT = time(16, 40)


@dataclass(frozen=True)
class MultiTimeframeSignals:
    bars: Mapping[str, pd.DataFrame]
    orders: Mapping[str, EngineOrders]
    atrs: Mapping[str, pd.Series]


@dataclass(frozen=True)
class MultiTimeframeArbiter1m:
    name: ClassVar[str] = "mtf_5m_15m_60m_arbiter_1m"
    opening: OpeningHourEodRunnerStrategy = OpeningHourEodRunnerStrategy(
        or_minutes=15, min_efficiency=.64, stop_atr_mult=1.55, trail_atr_mult=5.,
    )
    macro: MacroTrend60mStrategy = MacroTrend60mStrategy(18, 1.5, 2., 3.)
    breakout_stop_atr: float = 3.
    compression: float = .85
    priority: tuple[str, ...] = (OPENING, BREAKOUT, MACRO)
    max_stop_pct_of_B: float = .020
    max_losses: int = 1

    def __post_init__(self) -> None:
        if len(self.priority) != len(TIMEFRAMES) or set(self.priority) != TIMEFRAMES.keys():
            raise ValueError("priority must contain each of the three engines exactly once")
        if not 0 < self.max_stop_pct_of_B <= .020:
            raise ValueError("max_stop_pct_of_B must be in (0, 0.020]")
        if type(self.max_losses) is not int or self.max_losses < 1:
            raise ValueError("max_losses must be a positive integer")
        for name in ("breakout_stop_atr", "compression"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")

    def prepare(self, bars_5m: pd.DataFrame, bars_15m: pd.DataFrame, bars_60m: pd.DataFrame) -> MultiTimeframeSignals:
        opening, atr_5m = self.opening.orders(bars_5m)
        base = Pr15Pr17LowCorrArbiter1m(breakout_stop_atr=self.breakout_stop_atr, compression=self.compression)
        orders_15m, atr_15m = base.orders(bars_15m)
        macro, atr_60m = self.macro.prepare(bars_60m)
        return MultiTimeframeSignals(
            {OPENING: bars_5m, BREAKOUT: bars_15m, MACRO: bars_60m},
            {OPENING: opening, BREAKOUT: orders_15m[BREAKOUT], MACRO: macro},
            {OPENING: atr_5m, BREAKOUT: atr_15m, MACRO: atr_60m},
        )

    def replay(self, bars_1m: pd.DataFrame, signals: MultiTimeframeSignals, roll_sessions,
               costs: Costs = Costs()) -> BacktestResult:
        capital = yearly_capital(bars_1m)
        if any(not math.isfinite(b) or b <= 0 for b in capital):
            raise ValueError("annual B must be finite and positive for every session")
        limits = {
            day: SessionRiskLimits(capital[day.year], self.max_losses, self.max_stop_pct_of_B)
            for day in session_dates(bars_1m).unique()
        }
        macro_cutoff = datetime.combine(date.min, self.macro.no_new_entry_after)
        macro_last_fill = (macro_cutoff - timedelta(seconds=1)).time()
        windows = {OPENING: ENTRY_WINDOW, MACRO: (self.macro.entry_start, macro_last_fill)}
        arbiter = SingleSlotArbiter(
            tuple(EngineSpec(name, priority, None if name == MACRO else 1, entry_window=windows.get(name))
                  for priority, name in enumerate(self.priority)),
            ArbiterConfig(blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        return backtest_magnified(
            bars_1m, signals.bars[BREAKOUT], costs=costs, arbiter=arbiter, engine_orders=signals.orders,
            engine_signal_bars=signals.bars, engine_atrs=signals.atrs,
            engine_stop_configs={
                OPENING: StagedStopConfig(atr_trail_mult=self.opening.trail_atr_mult, atr_trail_activate_r=2.),
                BREAKOUT: StagedStopConfig(1.75, 0., 2.75, .75, 2.75, 1.75),
                MACRO: StagedStopConfig(1., 0., 2., 1., self.macro.trail_atr_mult),
            },
            flatten_at=FLATTEN_AT, no_new_entry_after=NO_NEW_ENTRY_AFTER, session_risk_limits=limits,
        )
