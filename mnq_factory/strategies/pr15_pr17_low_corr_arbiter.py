"""Combine the PR #15 compression/pullback and PR #17 RTH momentum signals."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, time
import math
from typing import ClassVar

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import MULTIPLIER, TICK_SIZE, BacktestResult, Costs, backtest_magnified
from ..data import contract_switches, session_dates, validate_bars
from ..intraday import EXCHANGE_TZ, aggregate_minutes, dual_price_bars
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .vol_channel_breakout import _is_early_close


BREAKOUT = "compression_breakout"
PULLBACK = "vwap_trend_pullback"
MOMENTUM = "rth_intraday_momentum"
GROUP = "pr15_pr17"
NO_NEW_ENTRY_AFTER = time(16, 25)
FLATTEN_AT = time(16, 40)


def _wilder(values: pd.Series, period: int) -> pd.Series:
    return values.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def _vwap(bars: pd.DataFrame) -> pd.Series:
    typical = (bars["high"] + bars["low"] + bars["close"]) / 3
    volume, session = bars["volume"], bars["session"]
    return (typical * volume).groupby(session).cumsum() / volume.groupby(session).cumsum().replace(0, np.nan)


@dataclass(frozen=True)
class Pr15Pr17LowCorrArbiter1m:
    """Fresh 15m entry/exit decisions with mandatory raw one-minute execution."""

    name: ClassVar[str] = "pr15_pr17_low_corr_arbiter_1m"
    primary_params: ClassVar[tuple[str, ...]] = ("breakout_stop_atr", "momentum_stop_atr")
    channel: int = 20
    compression: float = 0.85
    trend_ema: int = 240
    pullback_depth_atr: float = 0.75
    breakout_stop_atr: float = 3.00
    pullback_stop_atr: float = 1.90
    momentum_band_mult: float = 1.30
    momentum_lookback: int = 14
    momentum_stop_atr: float = 0.15
    momentum_stage_r: float = 1.50
    momentum_atr_period: int = 14
    vol_min: float = 0.00035
    vol_max: float = 0.00450
    momentum_first: bool = False
    max_stop_pct_of_b: float | None = None

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 1 for value in (
            self.channel, self.trend_ema, self.momentum_lookback, self.momentum_atr_period,
        )):
            raise ValueError("indicator periods must be positive integers")
        if any(not math.isfinite(value) or value <= 0 for value in (
            self.compression, self.pullback_depth_atr, self.breakout_stop_atr, self.pullback_stop_atr,
            self.momentum_band_mult, self.momentum_stop_atr, self.momentum_stage_r,
        )):
            raise ValueError("signal and stop multipliers must be finite and positive")
        if not math.isfinite(self.vol_max) or not 0 <= self.vol_min < self.vol_max:
            raise ValueError("expected 0 <= vol_min < vol_max")
        if type(self.momentum_first) is not bool:
            raise ValueError("momentum_first must be boolean")
        if self.max_stop_pct_of_b is not None and (
            not math.isfinite(self.max_stop_pct_of_b) or self.max_stop_pct_of_b <= 0
        ):
            raise ValueError("max_stop_pct_of_b must be finite and positive")

    def run(
        self, bars_1m: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs = Costs(),
    ) -> BacktestResult:
        signal_bars = aggregate_minutes(bars_1m, "15m")
        orders, atr = self.orders(signal_bars)
        return self.replay(bars_1m, signal_bars, orders, atr, roll_sessions, costs)

    def replay(self, bars_1m, signal_bars, orders, atr, roll_sessions, costs=Costs()) -> BacktestResult:
        if self.max_stop_pct_of_b is not None:
            # Entry requests can only fill in the same session as their decision bar.
            benchmark = pd.Series(session_dates(signal_bars).year.map(yearly_capital(bars_1m)),
                                  index=signal_bars.index, dtype=float)
            if not (np.isfinite(benchmark) & benchmark.gt(0)).all():
                raise ValueError("annual B must be finite and positive for every signal session")
            limit = self.max_stop_pct_of_b * benchmark
            orders = {
                name: replace(order, entries=order.entries.mask(
                    np.isfinite(order.risk_points) & (order.risk_points * MULTIPLIER).gt(limit), 0,
                ))
                for name, order in orders.items()
            }
        engine_order = (MOMENTUM, BREAKOUT, PULLBACK) if self.momentum_first else (BREAKOUT, PULLBACK, MOMENTUM)
        arbiter = SingleSlotArbiter(
            tuple(EngineSpec(name, priority, 1, GROUP, "pr15" if name != MOMENTUM else None)
                  for priority, name in enumerate(engine_order)),
            ArbiterConfig(group_max_daily_losses={GROUP: 1},
                          blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        stage = self.momentum_stage_r
        return backtest_magnified(
            bars_1m, signal_bars, costs=costs, arbiter=arbiter, engine_orders=orders,
            staged_stop_config=StagedStopConfig(stage, 0.0, 2 * stage, 1.0), atr=atr,
            engine_stop_configs={
                BREAKOUT: StagedStopConfig(1.75, 0.0, 2.75, 0.75, 2.75, 1.75),
                PULLBACK: StagedStopConfig(1.25, 0.0, 2.25, 0.75, 1.90, 1.25),
            },
            flatten_at=FLATTEN_AT, no_new_entry_after=NO_NEW_ENTRY_AFTER,
        )

    def orders(self, raw: pd.DataFrame) -> tuple[dict[str, EngineOrders], pd.Series]:
        validate_bars(raw)
        if raw.attrs.get("timeframe") != "15m" or not {"session", "volume"}.issubset(raw):
            raise ValueError("expected 15m Globex bars with volume")
        if not np.isfinite(raw["volume"]).all() or (raw["volume"] < 0).any():
            raise ValueError("volume must be finite and nonnegative")
        bars, raw = dual_price_bars(raw)
        local = bars.index.tz_convert(EXCHANGE_TZ)
        minute = local.hour * 60 + local.minute
        short_days = {day for day in bars["session"].unique() if _is_early_close(day.date())}
        regular = ~bars["session"].isin(short_days) & (minute % 15 == 0)
        high, low, close = (bars[key] for key in ("high", "low", "close"))
        previous = close.shift()
        # Panama changes only the previous-close basis at a switch. Computing
        # TR locally avoids even rounding drift from future additive offsets.
        prior_raw = raw["close"].shift()
        switches = contract_switches(raw)
        if switches is not None:
            prior_raw = prior_raw.mask(switches, raw["open"])
        raw_high, raw_low = raw["high"], raw["low"]
        tr = pd.concat([raw_high - raw_low, (raw_high - prior_raw).abs(), (raw_low - prior_raw).abs()],
                       axis=1).max(axis=1)
        atr = _wilder(tr, 14)
        vol_ok = (atr / raw["close"]).between(self.vol_min, self.vol_max) & (atr > 0)
        eligible = regular & vol_ok

        ema = close.ewm(span=self.trend_ema, adjust=False, min_periods=self.trend_ema).mean()
        trending = (close > ema) & (ema > ema.shift(24))
        ibs = (close - low) / (high - low).where(high > low)
        squeeze = (atr / _wilder(tr, 60)).shift().rolling(4).min() < self.compression
        channel = high.shift().rolling(self.channel).max()
        breakout = trending & squeeze & (close > channel) & (ibs >= 0.70)
        delta = close.diff()
        gains, losses = _wilder(delta.clip(lower=0), 2), _wilder(-delta.clip(upper=0), 2)
        rsi = 100 * gains / (gains + losses)
        deep = (_vwap(bars) - close >= self.pullback_depth_atr * atr) & ((rsi < 15) | (ibs < 0.25))
        reclaim = (close > (high.shift() + low.shift()) / 2) & (close - previous > 0.10 * atr.shift())
        same_session = bars["session"].eq(bars["session"].shift())
        pullback = trending & same_session & deep.shift(fill_value=False) & reclaim & (close > bars["open"]) & (ibs >= 0.65)
        pr15_ready = eligible & (minute >= 570) & (minute < 900)
        checkpoint = regular & (minute == 930)

        decision, risk = self._momentum(bars, raw, minute, short_days)
        decision = decision.where(eligible, 0)

        def order(entries, distance, *, exits=None, conditional_exit=None):
            risk = ((distance / TICK_SIZE).round() * TICK_SIZE).clip(lower=TICK_SIZE)
            return EngineOrders(
                entries.astype(int), risk.where(entries.ne(0)), None,
                exits, conditional_exit,
            )

        return {
            BREAKOUT: order(breakout & pr15_ready, self.breakout_stop_atr * atr, conditional_exit=checkpoint),
            PULLBACK: order(pullback & pr15_ready, self.pullback_stop_atr * atr, conditional_exit=checkpoint),
            MOMENTUM: order(decision, risk, exits=regular & (minute == 930)),
        }, atr

    def _momentum(self, adjusted, raw, minute, short_days):
        in_rth = (minute >= 570) & (minute < 960) & (minute % 15 == 0)
        rth = adjusted.loc[in_rth]
        if rth.empty:
            return pd.Series(0, index=raw.index), pd.Series(np.nan, index=raw.index)
        clock = minute[in_rth]
        days = rth["session"]
        grouped = rth.groupby("session")
        opening = rth.loc[clock == 570].set_index("session")["open"]
        raw_opening = raw.loc[in_rth].loc[clock == 570].set_index("session")["open"]
        by_day = grouped.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
        prior_close = by_day["close"].shift()
        full = ~by_day.index.isin(short_days) & grouped.size().eq(26)
        move = (rth["close"] - days.map(opening)).abs() / days.map(raw_opening)
        by_slot = pd.Series(move.to_numpy(), index=[days, clock]).unstack()
        noise = by_slot.loc[full].rolling(self.momentum_lookback).mean()
        ranges = (by_day["high"] - by_day["low"]).loc[full].rolling(self.momentum_atr_period).mean()
        # Exclude the current session even when it is fully present in the input.
        prior_noise = noise.reindex(by_day.index).ffill().shift()
        prior_range = ranges.reindex(by_day.index).ffill().shift()
        width = prior_noise.to_numpy()[by_day.index.get_indexer(days), by_slot.columns.get_indexer(clock)]
        width *= self.momentum_band_mult
        basis = raw.loc[rth.index, "close"] - rth["close"]
        open_basis, prior_basis = days.map(opening) + basis, days.map(prior_close) + basis
        upper, lower = np.maximum(open_basis, prior_basis), np.minimum(open_basis, prior_basis)
        ready = (clock + 15 >= 600) & (clock + 15 <= 900) & ((clock + 15) % 30 == 0)
        distance = self.momentum_stop_atr * days.map(prior_range)
        ready &= distance.notna() & (distance > 0)
        close, vwap = raw.loc[rth.index, "close"], _vwap(rth) + basis
        long = ready & (close > upper * (1 + width)) & (close > vwap)
        short = ready & (close < lower * (1 - width)) & (close < vwap)
        side = pd.Series(np.select([long, short], [1, -1]), index=rth.index)
        return side.reindex(raw.index, fill_value=0), distance.reindex(raw.index)
