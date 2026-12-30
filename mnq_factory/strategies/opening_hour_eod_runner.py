"""Causal opening-range breakout with a target-free, minute-managed runner."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, time
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, BacktestResult, Costs, backtest_magnified
from ..data import validate_bars
from ..intraday import EXCHANGE_TZ, aggregate_minutes, dual_price_bars
from ..stops import StagedStopConfig
from .opening_drive_ibs_mr import _atr
from .vol_channel_breakout import _is_early_close


ENGINE = "opening_hour_eod_runner"
ENTRY_WINDOW = (time(9, 30), time(10, 30))
FLATTEN_AT = time(16, 40)


@dataclass(frozen=True)
class OpeningHourEodRunnerStrategy:
    or_minutes: int = 20
    min_efficiency: float = .55
    min_or_atr: float = .12
    max_or_atr: float = .70
    trend_ema: int = 20
    daily_atr_period: int = 14
    atr_period: int = 14
    stop_atr_mult: float = 1.0
    trail_atr_mult: float = 3.0

    def __post_init__(self) -> None:
        if type(self.or_minutes) is not int or not 5 <= self.or_minutes <= 55 or self.or_minutes % 5:
            raise ValueError("or_minutes must be a multiple of 5 in [5, 55]")
        for key in ("trend_ema", "daily_atr_period", "atr_period"):
            value = getattr(self, key)
            if type(value) is not int or value < (2 if key == "trend_ema" else 1):
                raise ValueError(f"invalid {key} period")
        if not 0 < self.min_efficiency <= 1:
            raise ValueError("min_efficiency must be in (0, 1]")
        if not 0 < self.min_or_atr < self.max_or_atr < math.inf:
            raise ValueError("expected positive and ordered opening-range ATR bounds")
        for key in ("stop_atr_mult", "trail_atr_mult"):
            value = getattr(self, key)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{key} must be finite and positive")

    def orders(self, raw_5m: pd.DataFrame) -> tuple[EngineOrders, pd.Series]:
        validate_bars(raw_5m)
        if raw_5m.attrs.get("timeframe") != "5m" or "session" not in raw_5m:
            raise ValueError("strategy requires 5m Globex session bars")
        adjusted, _ = dual_price_bars(raw_5m)
        atr = _atr(adjusted, adjusted["close"].shift(), self.atr_period)
        et = adjusted.index.tz_convert(EXCHANGE_TZ)
        minute = et.hour * 60 + et.minute
        regular = (minute >= 570) & (minute < 960) & (minute % 5 == 0)
        rth = adjusted.loc[regular].assign(minute=minute[regular])
        sessions = rth["session"]
        grouped = rth.groupby("session")
        daily = grouped.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
        prior_close = sessions.map(daily["close"].shift())
        prior_ema = sessions.map(
            daily["close"].ewm(span=self.trend_ema, min_periods=self.trend_ema, adjust=False).mean().shift()
        )
        prior_atr = sessions.map(_atr(daily, daily["close"].shift(), self.daily_atr_period).shift())
        open_0930 = sessions.map(rth.loc[rth["minute"] == 570].set_index("session")["open"])
        gap = open_0930 - prior_close

        or_end = 570 + self.or_minutes
        opening = rth.loc[rth["minute"] < or_end].groupby("session").agg(
            high=("high", "max"), low=("low", "min"), count=("minute", "size"),
        )
        or_high, or_low = sessions.map(opening["high"]), sessions.map(opening["low"])
        or_size = (or_high - or_low) / prior_atr.where(prior_atr > 0)
        session_range = grouped["high"].cummax() - grouped["low"].cummin()
        efficiency = (rth["close"] - open_0930).abs() / session_range.where(session_range > 0)
        eligible = (
            rth["minute"].between(or_end, 625)
            & (sessions.map(opening["count"]) == self.or_minutes // 5)
            & ~sessions.isin([day for day in daily.index if _is_early_close(day.date())])
            & or_size.between(self.min_or_atr, self.max_or_atr)
            & (efficiency >= self.min_efficiency) & (atr.reindex(rth.index) > 0)
        )
        close = rth["close"]
        long = eligible & (close > or_high) & (gap > 0) & (prior_close > prior_ema)
        short = eligible & (close < or_low) & (gap < 0) & (prior_close < prior_ema)
        entries = pd.Series(np.select([long, short], [1, -1]), index=rth.index).reindex(raw_5m.index, fill_value=0)
        risk = (np.floor(atr * self.stop_atr_mult / TICK_SIZE) * TICK_SIZE).clip(lower=TICK_SIZE)
        return EngineOrders(entries, risk.where(entries.ne(0)), None), atr

    def run(
        self, bars_1m: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs = Costs(),
        *, bars_5m: pd.DataFrame | None = None,
    ) -> BacktestResult:
        raw_5m = aggregate_minutes(bars_1m, "5m") if bars_5m is None else bars_5m
        orders, atr = self.orders(raw_5m)
        return self.replay(bars_1m, raw_5m, roll_sessions, costs, orders=orders, atr=atr)

    def replay(
        self, bars_1m: pd.DataFrame, bars_5m: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs,
        *, orders: EngineOrders, atr: pd.Series,
    ) -> BacktestResult:
        arbiter = SingleSlotArbiter(
            (EngineSpec(ENGINE, priority=0, max_trades_per_day=1, entry_window=ENTRY_WINDOW),),
            ArbiterConfig(blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        staged = StagedStopConfig(atr_trail_mult=self.trail_atr_mult, atr_trail_activate_r=2.)
        return backtest_magnified(
            bars_1m, bars_5m, costs=costs, arbiter=arbiter, engine_orders={ENGINE: orders},
            staged_stop_config=staged, atr=atr, flatten_at=FLATTEN_AT,
        )
