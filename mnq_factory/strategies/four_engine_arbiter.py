"""Add the native 5m IBS mean-reversion sleeve to the Wave 13 arbiter."""

from dataclasses import dataclass, replace
from datetime import time
from typing import ClassVar

import pandas as pd

from ..arbiter import EngineSpec
from ..stops import StagedStopConfig
from .opening_drive_ibs_mr import IBS_MR, OpeningDriveIbsMr
from .three_engine_arbiter import FAMILIES as MOMENTUM_FAMILIES
from .three_engine_arbiter import ThreeEngineArbiter1m, ThreeEngineSignals


FAMILIES = {**MOMENTUM_FAMILIES, "IBS_MR": (IBS_MR,)}


@dataclass(frozen=True)
class FourEngineArbiter1m(ThreeEngineArbiter1m):
    name: ClassVar[str] = "four_engine_arbiter_1m"
    mr_stop_atr_mult: float = 1.0
    mr_target_r: float = 1.0
    mr_entry_window: tuple[time, time] = (time(10), time(14, 30))
    stretch_atr: float = 1.5
    ibs_thresh: float = .20
    max_session_eff: float = .55
    max_session_range_atr: float = .85
    max_gap_atr: float = .45
    mr_max_trades_per_day: int = 1
    mr_skip_if_momentum_traded_today: bool = True

    def __post_init__(self) -> None:
        super().__post_init__()
        self._mr_sleeve()
        if not isinstance(self.mr_entry_window, tuple) or len(self.mr_entry_window) != 2:
            raise ValueError("mr_entry_window must be an ordered pair of ET times")
        if type(self.mr_max_trades_per_day) is not int or self.mr_max_trades_per_day < 1:
            raise ValueError("mr_max_trades_per_day must be a positive integer")
        if type(self.mr_skip_if_momentum_traded_today) is not bool:
            raise ValueError("mr_skip_if_momentum_traded_today must be bool")
        self._engine_specs()

    def _mr_sleeve(self) -> OpeningDriveIbsMr:
        return OpeningDriveIbsMr(
            mr_stop_atr=self.mr_stop_atr_mult, mr_reward_r=self.mr_target_r,
            stretch_atr=self.stretch_atr, ibs_thresh=self.ibs_thresh, max_session_eff=self.max_session_eff,
            max_session_range_atr=self.max_session_range_atr, max_gap_atr=self.max_gap_atr,
        )

    def prepare(self, bars_1m: pd.DataFrame) -> ThreeEngineSignals:
        return self.add_mr(super().prepare(bars_1m))

    def add_mr(self, signals: ThreeEngineSignals) -> ThreeEngineSignals:
        orders, _ = self._mr_sleeve().orders(signals.bars_5m)
        return replace(signals, orders={**signals.orders, IBS_MR: orders[IBS_MR]})

    def _engine_specs(self) -> tuple[EngineSpec, ...]:
        momentum = super()._engine_specs()
        exclude = tuple(engine.name for engine in momentum) if self.mr_skip_if_momentum_traded_today else ()
        return (*momentum, EngineSpec(
            IBS_MR, len(momentum), self.mr_max_trades_per_day, entry_window=self.mr_entry_window,
            skip_after_daily_fills=exclude,
        ))

    def _five_minute_engines(self) -> tuple[str, ...]:
        return (*super()._five_minute_engines(), IBS_MR)

    def _engine_stop_configs(self) -> dict[str, StagedStopConfig]:
        trigger = self.mr_target_r + 1
        return {**super()._engine_stop_configs(), IBS_MR: StagedStopConfig(trigger, 0, trigger, 0)}
