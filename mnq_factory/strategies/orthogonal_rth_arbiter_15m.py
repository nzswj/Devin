"""Single-slot compression/pullback and time-of-day momentum on MNQ RTH bars."""

from collections.abc import Mapping
from dataclasses import dataclass
import math

import numpy as np
import pandas as pd
from dateutil.relativedelta import FR
from pandas.tseries.holiday import (
    AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr, USMemorialDay,
    USPresidentsDay, USThanksgivingDay, nearest_workday,
)

from ..arbiter import ArbiterConfig, ArbiterResult, EngineSpec, IntradayExecution, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import TICK_SIZE, BacktestResult, Costs
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig
from ..strategy import ExecutionStrategy, register_strategy


RTH_OPEN, RTH_CLOSE = 570, 960
FLATTEN = 945
GROUP = "rth"
COMPRESSION, MOMENTUM = "compression_vwap", "momentum"


def _wilder(values: pd.Series, window: int) -> pd.Series:
    return values.ewm(alpha=1 / window, adjust=False, min_periods=window).mean()


def _compression(rth: pd.DataFrame) -> pd.DataFrame:
    chunks = []
    for _, block in rth.groupby(rth["symbol"].ne(rth["symbol"].shift()).cumsum(), sort=False):
        opening, high, low, close, volume, day = (
            block[k] for k in ("open", "high", "low", "close", "volume", "session")
        )
        previous = close.shift()
        tr = pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
        atr = _wilder(tr, 14)
        ema = close.ewm(span=240, adjust=False, min_periods=240).mean()
        trending = (close > ema) & (ema > ema.shift(24))
        ibs = (close - low) / (high - low).where(high > low)
        squeeze = (atr / _wilder(tr, 60)).shift().rolling(4).min() < 0.85
        breakout = trending & squeeze & (close > high.shift().rolling(20).max()) & (ibs >= 0.70)

        typical = (high + low + close) / 3
        vwap = (typical * volume).groupby(day).cumsum() / volume.groupby(day).cumsum().replace(0, np.nan)
        delta = close.diff()
        gains, losses = _wilder(delta.clip(lower=0), 2), _wilder(-delta.clip(upper=0), 2)
        rsi = 100 * gains / (gains + losses)
        deep = (vwap - close >= 0.75 * atr) & ((rsi < 15) | (ibs < 0.25))
        reclaim = (close > (high.shift() + low.shift()) / 2) & (close - previous > 0.10 * atr.shift())
        pullback = (trending & day.eq(day.shift()) & deep.shift(1, fill_value=False)
                    & reclaim & (close > opening) & (ibs >= 0.65))
        chunks.append(pd.DataFrame({"breakout": breakout, "pullback": pullback, "atr": atr}))
    return pd.concat(chunks)


def _momentum_and_regime(
    rth: pd.DataFrame, day: pd.DatetimeIndex, minute: np.ndarray, holiday: pd.DatetimeIndex,
    calendar: RollBlackoutCalendar,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    by_day = rth.groupby(day)
    opens = by_day["open"].first()
    closes = by_day["close"].last()
    full = opens.index.isin(day[minute == RTH_OPEN]) & opens.index.isin(day[minute == FLATTEN])
    full &= ~opens.index.isin(holiday)
    move = np.abs(rth["close"].to_numpy() / opens.reindex(day).to_numpy() - 1)
    # Noise is matched on the clock; shift prior sessions before broadcasting to bars.
    moves = pd.Series(move, index=[day, minute]).unstack()
    def prior_full(values: pd.Series | pd.DataFrame) -> pd.Series | pd.DataFrame:
        return values.reindex(opens.index, method="ffill").shift()

    noise = prior_full(moves.loc[full].rolling(14).mean())
    session_range = by_day["high"].max() - by_day["low"].min()
    range_valid = full & by_day["symbol"].nunique().eq(1) & ~opens.index.map(calendar.is_blackout)
    atr = prior_full(session_range.loc[range_valid].rolling(14).mean())
    normalized = (session_range / opens).loc[range_valid]
    fast = normalized.rolling(14).mean()
    slow = normalized.rolling(60).median().where(lambda x: x > 0)
    regime = prior_full(fast / slow).reindex(day).set_axis(rth.index)

    previous = closes.shift().where(by_day["symbol"].first().eq(by_day["symbol"].last().shift()))
    upper = np.maximum(opens, previous).reindex(day).to_numpy()
    lower = np.minimum(opens, previous).reindex(day).to_numpy()
    typical = (rth["high"] + rth["low"] + rth["close"]) / 3
    volume = rth["volume"].groupby(day).cumsum()
    vwap = ((typical * rth["volume"]).groupby(day).cumsum() / volume.where(volume > 0)).to_numpy()
    width = 1.3 * noise.to_numpy()[opens.index.get_indexer(day), noise.columns.get_indexer(minute)]
    close = rth["close"].to_numpy()
    close_minute = minute + 15
    clock = (close_minute >= 600) & (close_minute <= 900) & (close_minute % 30 == 0)
    direction = np.select(
        [clock & (close > upper * (1 + width)) & (close > vwap),
         clock & (close < lower * (1 - width)) & (close < vwap)],
        [1, -1],
    )
    return pd.Series(direction, index=rth.index), atr.reindex(day).set_axis(rth.index), regime


def _calendar(bars: pd.DataFrame) -> RollBlackoutCalendar:
    if "roll_dates" not in bars.attrs:
        raise ValueError("orthogonal RTH strategy requires explicit roll dates (use --roll-dates)")
    dates = pd.DatetimeIndex(bars.attrs["roll_dates"])
    if dates.hasnans or dates.tz is not None or not dates.equals(dates.normalize()):
        raise ValueError("roll dates must be timezone-naive calendar dates")
    dates = dates + pd.to_timedelta(np.where(dates.dayofweek >= 5, 7 - dates.dayofweek, 0), unit="D")
    blocked = dates.union(dates - pd.offsets.BDay(1))
    sessions = session_dates(bars)
    switches = np.flatnonzero(bars["symbol"].ne(bars["symbol"].shift()).to_numpy())[1:]
    if not sessions[switches].isin(blocked).all() or not sessions[switches - 1].isin(blocked).all():
        raise ValueError("contract switch outside the configured roll blackout")
    return RollBlackoutCalendar(blocked)


class _ShortAndHolidaySessions(AbstractHolidayCalendar):
    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=nearest_workday),
        USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("July 3", month=7, day=3),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay, USThanksgivingDay,
        Holiday("Day after Thanksgiving", month=11, day=23, offset=pd.DateOffset(weekday=FR(1))),
        Holiday("Christmas Eve", month=12, day=24),
        Holiday("Christmas Day", month=12, day=25, observance=nearest_workday),
        Holiday("National Day of Mourning", year=2025, month=1, day=9),
    ]


@dataclass(frozen=True)
class PreparedRth:
    bars: pd.DataFrame
    sessions: pd.DatetimeIndex
    calendar: RollBlackoutCalendar
    compression: pd.DataFrame
    momentum: pd.Series
    momentum_atr: pd.Series
    regime: pd.Series
    entry_allowed: np.ndarray
    flatten: pd.Series


@register_strategy
class OrthogonalRthArbiter15m(ExecutionStrategy):
    name = "orthogonal_rth_arbiter_15m"
    default_params = {
        "compression_stop_atr": 1.75, "momentum_stop_atr": 0.15, "stage_r": 1.25,
        "lock_r": 0.0, "max_losses": 2, "loss_dollars": 45.0, "vol_cap": 1.6,
        "momentum_first": 0, "long_momentum_only": 0,
    }
    primary_params = ("compression_stop_atr", "momentum_stop_atr")

    def prepare(self, bars: pd.DataFrame) -> PreparedRth:
        if "session" not in bars or bars.attrs.get("timeframe") != "15m":
            raise ValueError("orthogonal RTH strategy requires 15m bars with sessions")
        validate_bars(bars)
        utc = bars.index.tz_convert("UTC")
        if not utc.equals(utc.floor("15min")):
            raise ValueError("orthogonal RTH strategy requires 15m-aligned timestamps")
        if "symbol" not in bars or bars["symbol"].isna().any():
            raise ValueError("orthogonal RTH strategy requires dated contract symbols")
        if "volume" not in bars or not np.isfinite(bars["volume"]).all() or (bars["volume"] < 0).any():
            raise ValueError("orthogonal RTH strategy requires finite nonnegative volume")
        calendar = _calendar(bars)
        sessions = session_dates(bars).unique()
        holiday = _ShortAndHolidaySessions().holidays(sessions[0], sessions[-1])
        local = bars.index.tz_convert(EXCHANGE_TZ)
        minute = np.asarray(local.hour * 60 + local.minute)
        mask = (minute >= RTH_OPEN) & (minute < RTH_CLOSE)
        rth = bars.loc[mask]
        if rth.empty:
            raise ValueError("orthogonal RTH strategy requires RTH bars")
        minute = minute[mask]
        day = session_dates(rth)
        if not day.equals(local[mask].tz_localize(None).normalize()):
            raise ValueError("RTH session dates must match the exchange calendar date")
        consecutive = np.r_[rth.index[1:] - rth.index[:-1] == pd.Timedelta(minutes=15), False]
        entry_allowed = (
            ~day.isin(holiday) & day.isin(day[minute == RTH_OPEN]) & consecutive & (minute <= 915)
        )
        momentum, atr, regime = _momentum_and_regime(rth, day, minute, holiday, calendar)
        return PreparedRth(rth, sessions, calendar, _compression(rth), momentum, atr, regime,
                           entry_allowed, pd.Series(minute == FLATTEN, index=rth.index))

    def run_prepared(
        self, prepared: PreparedRth, params: Mapping[str, int | float], costs: Costs = Costs(),
    ) -> ArbiterResult:
        cfg = self.default_params | dict(params)
        if cfg.keys() != self.default_params.keys():
            raise ValueError("unknown orthogonal RTH parameter")
        for name, value in cfg.items():
            if name in ("momentum_first", "long_momentum_only"):
                valid = value in (0, 1)
            elif name == "max_losses":
                valid = type(value) is int and value > 0
            elif name == "lock_r":
                valid = math.isfinite(value) and 0 <= value < min(1, cfg["stage_r"])
            else:
                valid = math.isfinite(value) and value > 0
            if not valid:
                raise ValueError(f"invalid orthogonal RTH parameter: {name}")
        stage = cfg["stage_r"]
        stops = StagedStopConfig(stage, cfg["lock_r"], 2 * stage, 1.0)
        first = int(cfg["momentum_first"])
        engines = (EngineSpec(COMPRESSION, first, 1, GROUP), EngineSpec(MOMENTUM, 1 - first, 1, GROUP))
        comp = prepared.compression
        permitted = prepared.entry_allowed & prepared.regime.le(cfg["vol_cap"])
        compression = ((comp["breakout"] | comp["pullback"]) & permitted).astype(int)
        momentum = prepared.momentum.where(permitted & prepared.momentum_atr.gt(0), 0)
        if cfg["long_momentum_only"]:
            momentum = momentum.clip(lower=0)
        distances = {
            COMPRESSION: (comp["atr"] * cfg["compression_stop_atr"]
                          * np.where(comp["breakout"], 1.5, 1.0)).clip(lower=TICK_SIZE),
            MOMENTUM: (prepared.momentum_atr * cfg["momentum_stop_atr"]).clip(lower=TICK_SIZE),
        }
        arbiter = SingleSlotArbiter(engines, ArbiterConfig(
            group_max_daily_losses={GROUP: cfg["max_losses"]},
            group_loss_halt_dollars={GROUP: cfg["loss_dollars"]},
            blackout_calendar=prepared.calendar, costs=costs,
        ))
        return arbiter.arbitrate(
            prepared.bars, {COMPRESSION: compression, MOMENTUM: momentum},
            execution=IntradayExecution(distances, dict.fromkeys(distances, stops), prepared.flatten),
        )

    def run_backtest(
        self, bars: pd.DataFrame, params: Mapping[str, int | float], costs: Costs,
    ) -> BacktestResult:
        prepared = self.prepare(bars)
        return self.backtest_prepared(prepared, params, costs)

    def backtest_prepared(
        self, prepared: PreparedRth, params: Mapping[str, int | float], costs: Costs,
    ) -> BacktestResult:
        fills = self.run_prepared(prepared, params, costs).execution
        assert fills is not None
        return BacktestResult(fills.trades, fills.daily_pnl.reindex(prepared.sessions, fill_value=0.0))

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        """Return position intents for inspection; use run_backtest for realized fills."""
        result = self.run_prepared(self.prepare(bars), params)
        return result.signals.reindex(bars.index, fill_value=0)
