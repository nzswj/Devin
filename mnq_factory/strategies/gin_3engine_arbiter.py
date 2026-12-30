"""Clean-sheet G, I and N signals with one raw-minute execution slot."""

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


G, I, N = "engine_g", "engine_i", "engine_n"
WINDOWS = {G: (time(9, 35), time(10, 15)), I: (time(10), time(13, 30)),
           N: (time(10, 30), time(14, 30))}
RTH_OPEN, RTH_CLOSE = time(9, 30), time(16)
FLATTEN_AT, NO_NEW_ENTRY_AFTER = time(16, 40), time(14, 30)


def _atr(high, low, close):
    previous = close.shift()
    tr = pd.concat((high - low, (high - previous).abs(), (low - previous).abs()), axis=1).max(axis=1)
    return tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()


@dataclass(frozen=True)
class GINSignals:
    bars: pd.DataFrame
    orders: dict[str, EngineOrders]
    atr: pd.Series


@dataclass(frozen=True)
class GIN3EngineArbiter1m:
    name: ClassVar[str] = "gin_3engine_arbiter_1m"
    primary_params: ClassVar[tuple[str, ...]] = ("g_stop_atr", "i_stop_atr", "n_stop_atr", "trail_atr_mult")
    priority: tuple[str, ...] = (G, I, N)
    max_stop_pct_of_B: float = .020
    g_gap_min: float = .20
    g_drive_atr: float = 1.15
    g_eff_min: float = .60
    g_stop_atr: float = 1.35
    i_nr_ratio: float = .55
    i_exp_mult: float = 1.20
    i_stop_atr: float = 1.35
    n_trend_atr: float = .55
    n_pb_atr: float = .30
    n_stop_atr: float = 1.35
    trail_atr_mult: float = 2.00

    def __post_init__(self):
        if len(self.priority) != len(WINDOWS) or set(self.priority) != WINDOWS.keys():
            raise ValueError("priority must contain G, I and N exactly once")
        if not 0 < self.max_stop_pct_of_B <= .020:
            raise ValueError("max_stop_pct_of_B must be in (0, 0.020]")
        if not 0 < self.i_nr_ratio < .60:
            raise ValueError("i_nr_ratio must be in (0, 0.60)")
        if not 0 < self.g_eff_min <= 1:
            raise ValueError("g_eff_min must be in (0, 1]")
        for name in (*self.primary_params, "g_gap_min", "g_drive_atr", "i_exp_mult", "n_trend_atr", "n_pb_atr"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")

    def prepare(self, bars_5m: pd.DataFrame) -> GINSignals:
        validate_bars(bars_5m)
        if bars_5m.attrs.get("timeframe") != "5m" or "session" not in bars_5m:
            raise ValueError("expected normalized 5m session bars")
        adjusted = back_adjust_bars(bars_5m)
        clock = adjusted.index.tz_convert(EXCHANGE_TZ).time
        close_clock = (adjusted.index + pd.Timedelta(minutes=5)).tz_convert(EXCHANGE_TZ).time
        days = adjusted["session"]
        rth = (clock >= RTH_OPEN) & (clock < RTH_CLOSE)
        op, hi, lo, cl = (adjusted[key] for key in ("open", "high", "low", "close"))
        atr = _atr(hi, lo, cl)
        ema = cl.ewm(span=20, adjust=False, min_periods=20).mean()
        volume = adjusted["volume"].where(rth)
        typical = (hi + lo + cl) / 3
        vwap = (typical * volume).groupby(days).cumsum() / volume.groupby(days).cumsum().where(lambda v: v > 0)
        rth_open = days.map(op.loc[clock == RTH_OPEN].groupby(days).first())
        session_range = hi.where(rth).groupby(days).cummax() - lo.where(rth).groupby(days).cummin()
        daily = adjusted.loc[rth].groupby("session").agg(high=("high", "max"), low=("low", "min"),
                                                          close=("close", "last"))
        prev_close = days.map(daily["close"].shift())
        daily_ema = days.map(daily["close"].ewm(span=10, adjust=False, min_periods=10).mean().shift())
        daily_atr = days.map(_atr(daily["high"], daily["low"], daily["close"]).shift())
        gap = (rth_open - prev_close) / daily_atr.where(daily_atr > 0)
        drive = cl - rth_open
        efficiency = drive / session_range.clip(lower=np.finfo(float).eps)
        bull, bear = cl > op, cl < op
        prior = days.eq(days.shift()) & rth & (pd.Series(rth, index=days.index).shift(fill_value=False))
        prior &= adjusted.index.to_series().diff().eq(pd.Timedelta(minutes=5))
        bar_range = hi - lo
        compression = prior & (bar_range.shift() < self.i_nr_ratio * atr.shift())
        expansion = compression & (bar_range >= self.i_exp_mult * atr)
        above, below = (cl > vwap) & (cl > ema), (cl < vwap) & (cl < ema)
        upper = np.maximum(vwap, ema)
        lower = np.minimum(vwap, ema)
        long_touch = (lo - upper).abs() <= self.n_pb_atr * atr
        short_touch = (hi - lower).abs() <= self.n_pb_atr * atr
        trend = ((drive.abs() >= self.n_trend_atr * daily_atr)
                 | ((ema - vwap).abs() >= self.n_trend_atr * atr))
        conditions = {
            G: (((gap >= self.g_gap_min) | (prev_close > daily_ema)) & (drive >= self.g_drive_atr * atr)
                 & (efficiency >= self.g_eff_min) & bull,
                ((gap <= -self.g_gap_min) | (prev_close < daily_ema)) & (-drive >= self.g_drive_atr * atr)
                 & (-efficiency >= self.g_eff_min) & bear, self.g_stop_atr),
            I: (expansion & (cl > hi.shift()) & above,
                expansion & (cl < lo.shift()) & below, self.i_stop_atr),
            N: (trend & (drive > 0) & (long_touch | (prior & long_touch.shift(fill_value=False))) & above & bull,
                trend & (drive < 0) & (short_touch | (prior & short_touch.shift(fill_value=False))) & below & bear,
                self.n_stop_atr),
        }
        orders = {}
        for name, (long, short, stop) in conditions.items():
            start, end = WINDOWS[name]
            eligible = rth & (close_clock >= start) & (close_clock <= end) & (close_clock < NO_NEW_ENTRY_AFTER)
            eligible &= atr.gt(0)
            entries = pd.Series(np.select((eligible & long, eligible & short), (1, -1), default=0),
                                index=adjusted.index)
            orders[name] = EngineOrders(entries, (stop * atr).where(entries.ne(0)), None)
        return GINSignals(bars_5m, orders, atr)

    def replay(self, bars_1m: pd.DataFrame, signals: GINSignals, roll_sessions,
               costs: Costs = Costs()) -> BacktestResult:
        capital = yearly_capital(bars_1m)
        if not all(math.isfinite(b) and b > 0 for b in capital):
            raise ValueError("annual B must be finite and positive for every session")
        limits = {day: SessionRiskLimits(capital[day.year], max_losses=1, max_stop_pct=self.max_stop_pct_of_B)
                  for day in session_dates(bars_1m).unique()}
        arbiter = SingleSlotArbiter(
            tuple(EngineSpec(name, priority, max_trades_per_day=1, group="gin", entry_window=WINDOWS[name])
                  for priority, name in enumerate(self.priority)),
            ArbiterConfig(group_max_daily_losses={"gin": 1}, blackout_calendar=RollBlackoutCalendar(roll_sessions),
                          costs=costs),
        )
        return backtest_magnified(
            bars_1m, signals.bars, costs=costs, arbiter=arbiter, engine_orders=signals.orders,
            engine_atrs=dict.fromkeys(WINDOWS, signals.atr),
            staged_stop_config=StagedStopConfig(stage1_trigger_r=1., stage1_lock_r=0., stage2_trigger_r=2.,
                                                stage2_lock_r=1., atr_trail_mult=self.trail_atr_mult,
                                                atr_trail_activate_r=2.),
            flatten_at=FLATTEN_AT, no_new_entry_after=NO_NEW_ENTRY_AFTER, session_risk_limits=limits,
        )
