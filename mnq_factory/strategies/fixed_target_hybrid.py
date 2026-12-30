from dataclasses import dataclass
from datetime import time
from typing import ClassVar

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, FixedBracket, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, Costs, SessionRiskLimits, backtest_magnified
from ..data import session_dates
from ..intraday import EXCHANGE_TZ, aggregate_minutes
from ..metrics import yearly_capital


FADE, DRIVE = "vwap_fade", "opening_drive"
FADE_WINDOW = time(10), time(14, 30)
DRIVE_WINDOW = time(9, 35), time(10, 30)
FLAT = time(16, 40)


def _tick(price, rounder):
    return rounder(price / TICK_SIZE) * TICK_SIZE


@dataclass(frozen=True)
class FixedTargetHybrid1m:
    name: ClassVar[str] = "fixed_target_hybrid_1m"
    fade_stretch: float = 2.0
    fade_stop_buffer_atr: float = 0.10
    drive_min_body: float = 0.65

    def __post_init__(self):
        if not (2 <= self.fade_stretch <= 2.5 and self.fade_stop_buffer_atr > 0
                and np.isfinite(self.fade_stop_buffer_atr) and 0 < self.drive_min_body <= 1):
            raise ValueError("invalid fixed-target hybrid parameters")

    def prepare(self, bars_5m):
        days = session_dates(bars_5m)
        local = bars_5m.index.tz_convert(EXCHANGE_TZ)
        minute = local.hour * 60 + local.minute
        rth = bars_5m.loc[(minute >= 570) & (minute < 960)]
        days_rth = days[(minute >= 570) & (minute < 960)]
        o, h, low, c, v = (rth[column] for column in ("open", "high", "low", "close", "volume"))
        opening_bar = rth.index.tz_convert(EXCHANGE_TZ).time == time(9, 30)

        def opening_values(values):
            return values.where(opening_bar).groupby(days_rth).ffill()

        # Volume-weighted RTH typical price and dispersion, reset each session.
        origin = opening_values(o)
        typical = (h + low + c) / 3 - origin
        weight = v.groupby(days_rth).cumsum().where(lambda total: total > 0)
        mean = (typical * v).groupby(days_rth).cumsum() / weight
        vwap = origin + mean
        deviation = ((typical.pow(2) * v).groupby(days_rth).cumsum() / weight - mean.pow(2)).clip(lower=0).pow(.5)
        previous = c.groupby(days_rth).shift()
        true_range = pd.concat([h - low, (h - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
        atr = true_range.groupby(days_rth).transform(lambda x: x.rolling(6, min_periods=6).mean())
        span = (h - low).where(h > low)
        close_location = (c - low) / span
        stretch = self.fade_stretch * np.maximum(deviation, atr)
        fade_long = (vwap - low >= stretch) & (c > o) & (close_location >= .60) & (c < vwap)
        fade_short = (h - vwap >= stretch) & (c < o) & (close_location <= .40) & (c > vwap)
        buffer = (atr * self.fade_stop_buffer_atr).clip(lower=TICK_SIZE)
        fade_stop = _tick(low - buffer, np.floor).where(fade_long, _tick(h + buffer, np.ceil)).where(
            fade_long | fade_short
        )
        fade_target = _tick(vwap, np.round).where(fade_long | fade_short)

        body = (c - o) / span
        or_high, or_low = opening_values(h), opening_values(low)
        drive_long = (c > or_high) & (previous <= or_high) & (c > vwap) & (body >= self.drive_min_body)
        drive_short = (c < or_low) & (previous >= or_low) & (c < vwap) & (body <= -self.drive_min_body)
        drive_stop = (low - TICK_SIZE).where(drive_long, h + TICK_SIZE).where(drive_long | drive_short)

        def entries(long, short):
            return (long.astype(int) - short.astype(int)).reindex(bars_5m.index, fill_value=0)

        return {
            FADE: EngineOrders(entries(fade_long, fade_short), None, None, fixed_bracket=FixedBracket(
                fade_stop.reindex(bars_5m.index), fade_target.reindex(bars_5m.index), 1.5, 2.0,
            )),
            DRIVE: EngineOrders(entries(drive_long, drive_short), None, 2.25, fixed_bracket=FixedBracket(
                drive_stop.reindex(bars_5m.index), min_reward_r=2.0, max_reward_r=2.5,
            )),
        }

    def replay(self, minutes, bars_5m, orders, rolls, costs=Costs(), *, capital=None):
        group = "hybrid"
        arbiter = SingleSlotArbiter(
            (EngineSpec(DRIVE, 0, 1, group=group, entry_window=DRIVE_WINDOW),
             EngineSpec(FADE, 1, group=group, entry_window=FADE_WINDOW)),
            ArbiterConfig(group_max_daily_losses={group: 1}, blackout_calendar=RollBlackoutCalendar(rolls),
                          costs=costs),
        )
        if capital is None:
            capital = yearly_capital(minutes)
        limits = {day: SessionRiskLimits(capital[day.year], max_stop_pct=.015)
                  for day in session_dates(minutes).unique()}
        return backtest_magnified(minutes, bars_5m, costs=costs, arbiter=arbiter, engine_orders=orders,
                                  flatten_at=FLAT, session_risk_limits=limits)

    def run(self, minutes, rolls, costs=Costs()):
        bars = aggregate_minutes(minutes, "5m")
        return self.replay(minutes, bars, self.prepare(bars), rolls, costs)
