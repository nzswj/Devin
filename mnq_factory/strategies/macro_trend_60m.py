from dataclasses import dataclass
from datetime import time
import math
from typing import ClassVar

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, SessionRiskLimits, backtest_magnified
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ, back_adjust_bars
from ..metrics import yearly_capital
from ..stops import StagedStopConfig


@dataclass(frozen=True)
class MacroTrend60mStrategy:
    lookback: int
    stop_atr_mult: float
    trail_atr_mult: float
    reward_r: float

    name: ClassVar[str] = "macro_trend_60m"
    atr_period: ClassVar[int] = 14
    max_stop_pct_of_B: ClassVar[float] = 0.025
    max_losses_per_day: ClassVar[int] = 1
    entry_start: ClassVar[time] = time(8)
    no_new_entry_after: ClassVar[time] = time(14)
    flatten_at: ClassVar[time] = time(16, 40)

    def __post_init__(self) -> None:
        if type(self.lookback) is not int or self.lookback < 1:
            raise ValueError("lookback must be a positive integer")
        for name in ("stop_atr_mult", "trail_atr_mult", "reward_r"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")

    def prepare(self, bars_60m: pd.DataFrame) -> tuple[EngineOrders, pd.Series]:
        validate_bars(bars_60m)
        if bars_60m.attrs.get("timeframe") != "60m" or "session" not in bars_60m:
            raise ValueError("macro trend requires 60m Globex session bars")
        adjusted = back_adjust_bars(bars_60m)
        high, low, close = adjusted["high"], adjusted["low"], adjusted["close"]
        previous_close = close.shift()
        true_range = pd.concat(
            [high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1,
        ).max(axis=1)
        wilder = true_range.iloc[self.atr_period - 1:].copy()
        if not wilder.empty:
            wilder.iloc[0] = true_range.iloc[:self.atr_period].mean()
        atr = wilder.ewm(alpha=1 / self.atr_period, adjust=False).mean().reindex(bars_60m.index)
        upper = high.shift().rolling(self.lookback).max()
        lower = low.shift().rolling(self.lookback).min()
        clock = bars_60m.index.tz_convert(EXCHANGE_TZ).time
        eligible = (clock >= self.entry_start) & (clock < self.no_new_entry_after) & (atr > 0)
        entries = pd.Series(np.select([eligible & (close > upper), eligible & (close < lower)], [1, -1]),
                            index=bars_60m.index)
        return EngineOrders(entries, (atr * self.stop_atr_mult).where(entries.ne(0)), self.reward_r), atr

    def replay(
        self, bars_1m: pd.DataFrame, bars_60m: pd.DataFrame, roll_sessions, costs: Costs = Costs(),
    ) -> BacktestResult:
        orders, atr = self.prepare(bars_60m)
        capital = yearly_capital(bars_1m)
        limits = {
            day: SessionRiskLimits(
                benchmark=capital[day.year], max_losses=self.max_losses_per_day, max_stop_pct=self.max_stop_pct_of_B,
            )
            for day in session_dates(bars_1m).unique()
        }
        arbiter = SingleSlotArbiter(
            (EngineSpec(self.name, 0),),
            ArbiterConfig(blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        return backtest_magnified(
            bars_1m, bars_60m, costs=costs, atr=atr, arbiter=arbiter, engine_orders={self.name: orders},
            staged_stop_config=StagedStopConfig(
                stage1_trigger_r=1., stage1_lock_r=0., stage2_trigger_r=2., stage2_lock_r=1.,
                atr_trail_mult=self.trail_atr_mult,
            ),
            flatten_at=self.flatten_at, no_new_entry_after=self.no_new_entry_after, session_risk_limits=limits,
        )
