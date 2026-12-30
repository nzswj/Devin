"""Three causal 5m breakout runners sharing one raw 1m execution slot."""

from dataclasses import dataclass
from datetime import time
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, BacktestResult, Costs, SessionRiskLimits, backtest_magnified
from ..data import session_dates
from ..intraday import EXCHANGE_TZ, aggregate_minutes, dual_price_bars
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .opening_drive_ibs_mr import _atr
from .opening_hour_eod_runner import ENTRY_WINDOW, FLATTEN_AT, OpeningHourEodRunnerStrategy
from .vol_channel_breakout import _is_early_close


MACRO, OPEN, POWER = "macro_0830", "open_0930", "power_1400"
WINDOWS = (
    (MACRO, (time(8, 30), time(9, 15))),
    (OPEN, ENTRY_WINDOW),
    (POWER, (time(13, 45), time(15))),
)
SLEEVES = tuple(name for name, _ in WINDOWS)
LOCKED_OPEN = OpeningHourEodRunnerStrategy(
    or_minutes=15, min_efficiency=.64, stop_atr_mult=1.55, trail_atr_mult=5.,
)


def _rth_vwap(adjusted, minute):
    rth = adjusted.loc[(minute >= 570) & (minute < 960)]
    typical = (rth["high"] + rth["low"] + rth["close"]) / 3
    volume = rth["volume"].groupby(rth["session"]).cumsum()
    return ((typical * rth["volume"]).groupby(rth["session"]).cumsum() / volume.where(volume > 0))


def _breakout_orders(adjusted, minute, atr, *, start, end, last, efficiency, stop, vwap=None):
    within = (minute >= start) & (minute <= last) & (minute % 5 == 0)
    bars, clock = adjusted.loc[within], minute[within]
    days = bars["session"]
    ranges = bars.loc[clock < end].groupby("session").agg(
        high=("high", "max"), low=("low", "min"), count=("close", "size"),
    )
    anchor = days.map(bars.loc[clock == start].set_index("session")["open"])
    grouped = bars.groupby("session")
    span = grouped["high"].cummax() - grouped["low"].cummin()
    close = bars["close"]
    snr = (close - anchor).abs() / span.where(span > 0)
    eligible = ((clock >= end) & (days.map(ranges["count"]) == (end - start) // 5)
                & (snr >= efficiency) & (atr.reindex(bars.index) > 0)
                & ~days.isin([day for day in days.unique() if _is_early_close(day.date())]))
    long = eligible & (close > days.map(ranges["high"]))
    short = eligible & (close < days.map(ranges["low"]))
    if vwap is not None:
        long &= close > vwap.reindex(close.index)
        short &= close < vwap.reindex(close.index)
    entries = pd.Series(np.select([long, short], [1, -1]), index=bars.index).reindex(adjusted.index, fill_value=0)
    risk = (np.floor(atr * stop / TICK_SIZE) * TICK_SIZE).clip(lower=TICK_SIZE)
    return EngineOrders(entries, risk.where(entries.ne(0)), None)


@dataclass(frozen=True)
class SessionRunnerSignals:
    bars_5m: pd.DataFrame
    orders: dict[str, EngineOrders]
    atr: pd.Series


@dataclass(frozen=True)
class SessionRunnerArbiter1m:
    name = "pure_5m_3window_session_runner"
    macro_min_efficiency: float = .55
    power_min_efficiency: float = .55
    new_sleeves_stop_atr_mult: float = 1.55
    new_sleeves_trail_atr_mult: float = 5.

    def __post_init__(self):
        for value in (self.macro_min_efficiency, self.power_min_efficiency):
            if not 0 < value <= 1:
                raise ValueError("minimum efficiency must be in (0, 1]")
        for value in (self.new_sleeves_stop_atr_mult, self.new_sleeves_trail_atr_mult):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("ATR multiples must be finite and positive")

    def prepare(self, bars_1m: pd.DataFrame) -> SessionRunnerSignals:
        bars = aggregate_minutes(bars_1m, "5m")
        opening, atr = LOCKED_OPEN.orders(bars)
        adjusted, _ = dual_price_bars(bars)
        et = adjusted.index.tz_convert(EXCHANGE_TZ)
        minute = et.hour * 60 + et.minute
        stop = self.new_sleeves_stop_atr_mult
        macro = _breakout_orders(adjusted, minute, atr, start=510, end=525, last=550,
                                 efficiency=self.macro_min_efficiency, stop=stop)
        power = _breakout_orders(adjusted, minute, atr, start=720, end=825, last=895,
                                 efficiency=self.power_min_efficiency, stop=stop, vwap=_rth_vwap(adjusted, minute))
        return SessionRunnerSignals(bars, {MACRO: macro, OPEN: opening, POWER: power}, atr)

    def run(self, bars_1m: pd.DataFrame, roll_sessions, costs: Costs = Costs()) -> BacktestResult:
        return self.replay(bars_1m, self.prepare(bars_1m), roll_sessions, costs)

    def replay(self, bars_1m: pd.DataFrame, signals: SessionRunnerSignals,
               roll_sessions, costs: Costs = Costs()) -> BacktestResult:
        capital = yearly_capital(bars_1m)
        if not (np.isfinite(capital) & (capital > 0)).all():
            raise ValueError("annual B must be finite and positive for every session")
        limits = {day: SessionRiskLimits(capital[day.year], max_losses=1, max_stop_pct=.02)
                  for day in session_dates(bars_1m).unique()}
        arbiter = SingleSlotArbiter(
            tuple(EngineSpec(name, priority, max_trades_per_day=1, entry_window=window)
                  for priority, (name, window) in enumerate(WINDOWS)),
            ArbiterConfig(blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        return backtest_magnified(
            bars_1m, signals.bars_5m, costs=costs, arbiter=arbiter, engine_orders=signals.orders, atr=signals.atr,
            staged_stop_config=StagedStopConfig(atr_trail_mult=self.new_sleeves_trail_atr_mult, atr_trail_activate_r=2.),
            engine_stop_configs={OPEN: StagedStopConfig(atr_trail_mult=LOCKED_OPEN.trail_atr_mult,
                                                       atr_trail_activate_r=2.)},
            flatten_at=FLATTEN_AT, session_risk_limits=limits,
        )
