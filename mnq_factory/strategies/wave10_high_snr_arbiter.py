from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import BacktestResult, Costs, MULTIPLIER, TICK_SIZE, backtest_magnified
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ, dual_price_bars
from ..metrics import yearly_capital
from ..stops import StagedStopConfig
from .vol_channel_breakout import _is_early_close


RTH_OPEN = 9 * 60 + 30
FLAT = 15 * 60 + 55
SESSIONS = {"opening": (RTH_OPEN, 630), "midday": (630, 810), "afternoon": (810, 930)}
GROUP = "wave10_rth"
STOP_CONFIG = StagedStopConfig(atr_trail_mult=2.0, atr_trail_activate_r=1.0)
BAR = pd.Timedelta(minutes=5)


def _minute(index):
    et = index.tz_convert(EXCHANGE_TZ)
    return et.hour * 60 + et.minute


def _true_range(bars):
    previous = bars.close.shift()
    return pd.concat([bars.high - bars.low, (bars.high - previous).abs(),
                      (bars.low - previous).abs()], axis=1).max(axis=1)


def _signed(long, short):
    return np.select([long, short], [1, -1], default=0)


@dataclass(frozen=True)
class Wave10HighSnrArbiter:
    quality: float = 1.0
    stop_atr: float = 2.0
    daily_loss_limit: int = 1

    def __post_init__(self):
        if not math.isfinite(self.quality) or not 0.5 <= self.quality <= 1.5:
            raise ValueError("quality must be between 0.5 and 1.5")
        if not math.isfinite(self.stop_atr) or self.stop_atr <= 0:
            raise ValueError("stop_atr must be finite and positive")
        if type(self.daily_loss_limit) is not int or self.daily_loss_limit not in (1, 2):
            raise ValueError("daily_loss_limit must be 1 or 2")

    def signals(self, bars: pd.DataFrame) -> pd.DataFrame:
        """Return independent close-stamped intents on opening-stamped 5m bars."""
        validate_bars(bars)
        if bars.attrs.get("timeframe") != "5m" or not {"session", "volume"}.issubset(bars):
            raise ValueError("Wave 10 requires 5m session bars with volume")
        adjusted, raw = dual_price_bars(bars)
        minute = _minute(raw.index)
        rth = adjusted.loc[(minute >= RTH_OPEN) & (minute < 960) & (minute % 5 == 0)]
        minute = _minute(rth.index)
        fill_minute = minute + 5
        day = rth.session
        high, low, close, opening, volume = (rth[k] for k in ("high", "low", "close", "open", "volume"))
        day_open = day.map(opening[minute == RTH_OPEN].groupby(day).first())
        prior_close_by_day = close[minute == FLAT].groupby(day).last().reindex(pd.Index(day.unique()))
        daily_range = high.groupby(day).max() - low.groupby(day).min()
        complete = prior_close_by_day.notna()
        prior_range = day.map(daily_range.where(complete).rolling(10, min_periods=5).median().shift())
        gap = day_open - day.map(prior_close_by_day.shift())
        typical = (high + low + close) / 3
        vwap = (typical * volume).groupby(day).cumsum() / volume.groupby(day).cumsum().replace(0, np.nan)
        bar_range = high - low
        efficiency = (close - opening) / bar_range.replace(0, np.nan)

        prior_high = high.groupby(day).shift()
        prior_low = low.groupby(day).shift()
        channel_high = prior_high.rolling(4, min_periods=1).max().where(day.groupby(day).cumcount() >= 4)
        channel_low = prior_low.rolling(4, min_periods=1).min().where(day.groupby(day).cumcount() >= 4)
        breakout_up = close > channel_high
        breakout_down = close < channel_low
        prior_range_5m = bar_range.groupby(day).shift()
        short_vol = prior_range_5m.rolling(4).mean()
        long_vol = prior_range_5m.rolling(12).mean()
        vol_ratio = short_vol / long_vol.replace(0, np.nan)
        quality = self.quality

        gap_snr = gap / prior_range.replace(0, np.nan)
        push = (close - day_open) / prior_range.replace(0, np.nan)
        opening_side = _signed(
            (gap_snr >= .30 * quality) & (efficiency >= .55 * quality) & (push >= .10 * quality)
            & (close > vwap) & (close > prior_high.fillna(day_open)),
            (gap_snr <= -.30 * quality) & (efficiency <= -.55 * quality) & (push <= -.10 * quality)
            & (close < vwap) & (close < prior_low.fillna(day_open)),
        )

        compressed = vol_ratio <= .85 / quality
        trend_band = vol_ratio.between(.65 * quality, 1.55 / quality)
        prior_vwap = vwap.groupby(day).shift()
        rising = vwap > vwap.groupby(day).shift(4)
        falling = vwap < vwap.groupby(day).shift(4)
        midday_side = _signed(
            (close > vwap) & rising & ((compressed & breakout_up)
             | (trend_band & (prior_low <= prior_vwap) & (close > prior_high))),
            (close < vwap) & falling & ((compressed & breakout_down)
             | (trend_band & (prior_high >= prior_vwap) & (close < prior_low))),
        )

        morning_close = day.map(close[minute == 715].groupby(day).last()).where(minute >= 720)
        morning_snr = (morning_close - day_open) / prior_range.replace(0, np.nan)
        afternoon_side = _signed(
            (morning_snr >= .30 * quality) & (close > vwap) & rising & breakout_up
            & (efficiency >= .35 * quality),
            (morning_snr <= -.30 * quality) & (close < vwap) & falling & breakout_down
            & (efficiency <= -.35 * quality),
        )

        entries = pd.DataFrame({name: np.where((fill_minute >= start) & (fill_minute < end), side, 0)
                                for (name, (start, end)), side in zip(
                                    SESSIONS.items(), (opening_side, midday_side, afternoon_side))}, index=rth.index)
        entries = entries.reindex(raw.index, fill_value=0)
        entries["atr"] = _true_range(adjusted).rolling(12, min_periods=6).mean().replace(0, np.nan)
        return entries

    def run(
        self, bars: pd.DataFrame, roll_sessions: Iterable[date], costs: Costs = Costs(),
        *, bars_1m: pd.DataFrame, capital: pd.Series | None = None,
        history: pd.DataFrame | None = None,
    ) -> BacktestResult:
        feature_bars = bars if history is None else pd.concat([history, bars]).set_flags(allows_duplicate_labels=False)
        feature_bars.attrs = bars.attrs
        entries = self.signals(feature_bars).loc[bars.index]
        capital = yearly_capital(bars_1m) if capital is None else capital
        cap_points = (session_dates(bars).year.map(capital).to_numpy() * .0125 - 2 * costs.per_side) / MULTIPLIER
        risk = np.floor(np.minimum(entries.atr * self.stop_atr, cap_points) / TICK_SIZE) * TICK_SIZE
        levels = (bars.close - risk * entries[list(SESSIONS)].sum(axis=1)).where(risk >= TICK_SIZE)
        requests = entries[list(SESSIONS)].where(levels.notna(), 0)
        executable = requests.set_axis(bars.index + BAR).reindex(bars_1m.index, fill_value=0)
        initial = levels.set_axis(bars.index + BAR).reindex(bars_1m.index)
        minute = _minute(bars_1m.index)
        flatten = pd.Series((minute < RTH_OPEN) | (minute >= FLAT), index=bars_1m.index)
        sessions = session_dates(bars_1m)
        blackout = RollBlackoutCalendar([*roll_sessions, *(day for day in sessions.unique()
                                                         if _is_early_close(day.date()))])
        arbiter = SingleSlotArbiter(
            [EngineSpec(name, priority, max_trades_per_day=1, group=GROUP)
             for priority, name in enumerate(SESSIONS)],
            ArbiterConfig(group_max_daily_losses={GROUP: self.daily_loss_limit},
                          blackout_calendar=blackout, costs=costs),
        )
        return backtest_magnified(
            bars_1m, bars, None, costs, staged_stop_config=STOP_CONFIG, initial_stop_price=initial,
            atr=entries.atr, position_policy=arbiter.magnified_policy(
                bars_1m, {name: executable[name] for name in SESSIONS}, flatten,
            ),
        )
