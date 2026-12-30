"""RTH opening-drive and IBS mean-reversion entries for magnified execution."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, time
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, BacktestResult, Costs, backtest_magnified
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ, aggregate_minutes, dual_price_bars
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .vol_channel_breakout import _is_early_close


OPENING_DRIVE = "opening_drive"
IBS_MR = "ibs_mr"
RTH_GROUP = "rth"
FLATTEN_AT = time(15, 50)
STAGED_STOPS = StagedStopConfig(
    stage1_trigger_r=0.75, stage2_trigger_r=1.5, stage2_lock_r=0.75,
    atr_trail_mult=1.5, atr_trail_activate_r=1.0,
)


def _atr(bars: pd.DataFrame, previous_close: pd.Series, period: int) -> pd.Series:
    high, low = bars["high"], bars["low"]
    true_range = pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1
    ).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


@dataclass(frozen=True)
class OpeningDriveIbsMr:
    """Standalone strategy, like Wave7Rth, with a mandatory raw 1m replay."""

    drive_bars: int = 2
    eff_min: float = 0.70
    drive_min_atr: float = 1.5
    trend_ema: int = 20
    atr_period: int = 14
    daily_atr_period: int = 14
    stretch_atr: float = 1.5
    ibs_thresh: float = 0.20
    max_session_eff: float = 0.55
    max_session_range_atr: float = 0.85
    max_gap_atr: float = 0.45
    drive_stop_atr: float = 1.5
    drive_reward_r: float = 2.5
    mr_stop_atr: float = 1.0
    mr_reward_r: float = 1.0
    daily_loss_b_pct: float = 0.015

    def __post_init__(self) -> None:
        if type(self.drive_bars) is not int or not 1 <= self.drive_bars <= 3:
            raise ValueError("drive_bars must be 1, 2 or 3")
        if any(type(period) is not int or period < 1 for period in (
            self.trend_ema, self.atr_period, self.daily_atr_period,
        )) or self.trend_ema < 2:
            raise ValueError("indicator periods must be positive integers and trend_ema at least 2")
        if not (0 < self.eff_min <= 1 and 0 < self.max_session_eff <= 1 and 0 < self.ibs_thresh < 0.5):
            raise ValueError("efficiency and IBS thresholds must be within their fractional ranges")
        if not 0 < self.daily_loss_b_pct <= 1:
            raise ValueError("daily_loss_b_pct must be in (0, 1]")
        if any(not math.isfinite(value) or value <= 0 for value in (
            self.drive_min_atr, self.stretch_atr, self.max_session_range_atr, self.max_gap_atr,
            self.drive_stop_atr, self.drive_reward_r, self.mr_stop_atr, self.mr_reward_r,
        )):
            raise ValueError("ATR and R multiples must be finite and positive")

    def run(
        self, bars_1m: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs = Costs(),
        *, capital: pd.Series | None = None,
    ) -> BacktestResult:
        raw_5m = aggregate_minutes(bars_1m, "5m")
        engine_orders, atr = self.orders(raw_5m)
        if capital is None:
            capital = yearly_capital(bars_1m)
        years = session_dates(bars_1m).year.unique()
        limits = (capital.reindex(years) * self.daily_loss_b_pct).to_dict()
        arbiter = SingleSlotArbiter(
            (EngineSpec(OPENING_DRIVE, 0, 1, RTH_GROUP), EngineSpec(IBS_MR, 1, 3, RTH_GROUP)),
            ArbiterConfig(group_loss_halt_dollars={RTH_GROUP: limits},
                          blackout_calendar=RollBlackoutCalendar(roll_sessions), costs=costs),
        )
        return backtest_magnified(
            bars_1m, raw_5m, costs=costs, arbiter=arbiter, engine_orders=engine_orders,
            staged_stop_config=STAGED_STOPS, atr=atr, flatten_at=FLATTEN_AT,
        )

    def orders(self, raw_5m: pd.DataFrame) -> tuple[dict[str, EngineOrders], pd.Series]:
        """Return fresh orders by signal bucket and adjusted five-minute ATR."""
        validate_bars(raw_5m)
        if raw_5m.attrs.get("timeframe") != "5m" or not {"volume", "session"}.issubset(raw_5m):
            raise ValueError("strategy requires 5m session bars with volume")
        adjusted, _ = dual_price_bars(raw_5m)
        local = adjusted.index.tz_convert(EXCHANGE_TZ)
        minute = local.hour * 60 + local.minute
        regular = (minute >= 570) & (minute < 960) & (minute % 5 == 0)
        rth = adjusted.loc[regular].copy()
        rth["minute"] = minute[regular]
        sessions = rth["session"]
        grouped = rth.groupby("session")
        high, low, close, volume = (rth[key] for key in ("high", "low", "close", "volume"))
        prior_bar = close.groupby(sessions).shift()
        atr = _atr(rth, prior_bar, self.atr_period)

        daily = grouped.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
        daily_atr = sessions.map(_atr(daily, daily["close"].shift(), self.daily_atr_period).shift())
        daily_close = sessions.map(daily["close"].shift())
        daily_ema = sessions.map(
            daily["close"].ewm(span=self.trend_ema, min_periods=self.trend_ema, adjust=False).mean().shift()
        )
        opens = rth.loc[rth["minute"] == 570].set_index("session")["open"]
        rth_open = sessions.map(opens)
        gap = rth_open - daily_close
        eligible = ~sessions.isin([day for day in sessions.unique() if _is_early_close(day.date())])

        drive_end = 570 + 5 * (self.drive_bars - 1)
        opening = rth.loc[rth["minute"] <= drive_end].groupby("session").agg(
            count=("minute", "size"), high=("high", "max"), low=("low", "min"),
        )
        drive_range = sessions.map(opening["high"] - opening["low"])
        drive_move = close - rth_open
        drive_atr = atr.shift(self.drive_bars)
        strong_drive = (
            eligible & (rth["minute"] == drive_end) & (sessions.map(opening["count"]) == self.drive_bars)
            & (drive_range > 0) & (drive_move.abs() >= self.eff_min * drive_range)
            & (drive_range >= self.drive_min_atr * drive_atr) & (drive_atr > 0)
        )
        long_drive = strong_drive & (drive_move > 0) & (gap > 0) & (daily_close > daily_ema)
        short_drive = strong_drive & (drive_move < 0) & (gap < 0) & (daily_close < daily_ema)
        drive = pd.Series(np.select([long_drive, short_drive], [1, -1]), index=rth.index)

        session_range = grouped["high"].cummax() - grouped["low"].cummin()
        balanced = (
            (daily_atr > 0) & (gap.abs() <= self.max_gap_atr * daily_atr)
            & (session_range <= self.max_session_range_atr * daily_atr)
            & (drive_move.abs() <= self.max_session_eff * session_range)
        )
        vwap = (((high + low + close) / 3 * volume).groupby(sessions).cumsum()
                / grouped["volume"].cumsum().replace(0, np.nan))
        ibs = (close - low) / (high - low).where(high > low)
        stretch = close - vwap
        mr_ready = eligible & rth["minute"].between(595, 865) & balanced & (atr > 0)
        mr_long = mr_ready & (stretch < -self.stretch_atr * atr) & (ibs <= self.ibs_thresh)
        mr_short = mr_ready & (stretch > self.stretch_atr * atr) & (ibs >= 1 - self.ibs_thresh)
        mr = pd.Series(np.select([mr_long, mr_short], [1, -1]), index=rth.index)
        mr = mr.where(mr.ne(mr.groupby(sessions).shift(fill_value=0)), 0)

        def bracket(entries, stop_atr, reward_r):
            risk = (np.floor(atr * stop_atr / TICK_SIZE) * TICK_SIZE).clip(lower=TICK_SIZE)
            return EngineOrders(entries.reindex(raw_5m.index, fill_value=0),
                                risk.where(entries.ne(0)).reindex(raw_5m.index), reward_r)

        return {
            OPENING_DRIVE: bracket(drive, self.drive_stop_atr, self.drive_reward_r),
            IBS_MR: bracket(mr, self.mr_stop_atr, self.mr_reward_r),
        }, atr.reindex(raw_5m.index)
