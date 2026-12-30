"""Four RTH entry engines sharing a single MNQ contract and staged exits."""
from collections.abc import Mapping
import math
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar, USThanksgivingDay
from pandas.tseries.offsets import Day

from ..arbiter import ArbiterConfig, ArbiterResult, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import Costs
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy


FIVE_MINUTES = pd.Timedelta(minutes=5)
WINDOWS = {"G": (570, 615), "I": (585, 690), "N": (600, 870), "P": (780, 900)}
GROUP = "MNQ"
ENGINES = tuple(EngineSpec(name, rank, 1, GROUP) for rank, name in enumerate(WINDOWS))


def load_roll_blackouts(path: Path) -> RollBlackoutCalendar:
    """The release dates are UTC switch dates; map evening switches to the Globex session."""
    switches = pd.to_datetime(pd.read_csv(path)["ts"], utc=True, errors="raise")
    # Midnight UTC occurs in the preceding ET evening. The first row identifies
    # the starting contract, not a roll.
    sessions = (switches.iloc[1:].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
                + pd.Timedelta(hours=6)).dt.normalize()
    sessions += pd.to_timedelta((7 - sessions.dt.dayofweek).where(sessions.dt.dayofweek >= 5, 0), unit="D")
    return RollBlackoutCalendar(sessions)


def _rth_exit_minutes(sessions: pd.DatetimeIndex) -> np.ndarray:
    """Latest executable 5m open before the scheduled equity-futures halt."""
    first, last = sessions[0], sessions[-1]
    federal = USFederalHolidayCalendar().holidays(first, last, return_name=True)
    federal = federal.str.replace("’", "'")
    regular_early = federal.isin({
        "Birthday of Martin Luther King, Jr.", "Washington's Birthday", "Memorial Day",
        "Independence Day", "Labor Day", "Thanksgiving Day",
    })
    juneteenth = federal.eq("Juneteenth National Independence Day") & (federal.index.year >= 2022)
    early = federal.index[regular_early | juneteenth]
    thanksgiving = USThanksgivingDay.dates(first - Day(1), last) + Day(1)
    special = (sessions.month == 12) & (sessions.day == 24) | (sessions.month == 7) & (sessions.day == 3)
    return np.select([sessions.isin(early), sessions.isin(thanksgiving) | special], [775, 790], default=955)


def _wilder(values: pd.Series, period: int) -> pd.Series:
    return values.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()


def _tr(bars: pd.DataFrame, previous: pd.Series) -> pd.Series:
    return pd.concat([bars.high - bars.low, (bars.high - previous).abs(),
                      (bars.low - previous).abs()], axis=1).max(axis=1)


def _side(long: pd.Series, short: pd.Series) -> pd.Series:
    return pd.Series(np.select([long, short], [1, -1], default=0), index=long.index)


@register_strategy
class Session4EngineArbiter(Strategy):
    name = "session_4engine_arbiter"
    default_params = {"stop_atr": 1.5, "runner_atr": 2.5}
    primary_params = ("stop_atr", "runner_atr")

    def __init__(self, blackout_calendar: RollBlackoutCalendar | None = None) -> None:
        self._blackouts = blackout_calendar

    def _engine_requests(
        self, bars: pd.DataFrame, minutes: np.ndarray, deadlines: np.ndarray,
    ) -> tuple[dict[str, pd.Series], np.ndarray]:
        rth = (minutes >= 570) & (minutes <= deadlines)
        cash = bars.loc[rth]
        slots = minutes[rth]
        days = cash["session"]
        daily = cash.groupby("session").agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
        previous_close = daily.close.shift()
        prior_daily_atr = _wilder(_tr(daily, previous_close), 14).shift()
        opening = cash["open"].where(slots == 570).groupby(days).ffill()
        gap = (opening - days.map(previous_close)) / days.map(prior_daily_atr)
        g = _side((gap >= 0.35) & (cash.close > opening), (gap <= -0.35) & (cash.close < opening))

        bar_range = cash.high - cash.low
        atr = _wilder(_tr(cash, cash.close.groupby(days).shift()), 14)
        extreme = bar_range >= 1.5 * atr.shift()
        ibs = (cash.close - cash.low) / bar_range.where(bar_range > 0)
        i = _side(extreme & (ibs <= 0.15), extreme & (ibs >= 0.85))

        # Each slot uses only the prior 14 RTH sessions' absolute moves from their opens.
        moves = (cash.close / opening - 1).abs()
        clock_index = pd.MultiIndex.from_arrays([days, slots])
        history = moves.set_axis(clock_index).unstack()
        sigma_t = history.shift().rolling(14, min_periods=10).mean()
        sigma = sigma_t.to_numpy()[sigma_t.index.get_indexer(days), sigma_t.columns.get_indexer(slots)]
        upper = opening * (1 + sigma)
        lower = opening * (1 - sigma)
        prior_close = cash.close.groupby(days).shift()
        n = _side((cash.close > upper) & (prior_close <= upper.groupby(days).shift()),
                  (cash.close < lower) & (prior_close >= lower.groupby(days).shift()))

        trend = cash.close.ewm(span=50, min_periods=50, adjust=False).mean()
        change = cash.close.groupby(days).diff()
        gains = _wilder(change.clip(lower=0), 2)
        losses = _wilder(-change.clip(upper=0), 2)
        rsi2 = 100 * gains / (gains + losses)
        p = _side((cash.close > trend) & (rsi2 <= 10), (cash.close < trend) & (rsi2 >= 90))
        return {name: series.reindex(bars.index, fill_value=0)
                for name, series in zip(WINDOWS, (g, i, n, p))}, atr.reindex(bars.index).to_numpy()

    def arbitrate(
        self, bars: pd.DataFrame, params: Mapping[str, int | float], costs: Costs = Costs(),
    ) -> ArbiterResult:
        validate_bars(bars)
        if "session" not in bars or bars.attrs.get("timeframe") != "5m":
            raise ValueError(f"{self.name} requires start-stamped 5m intraday bars")
        params = {**self.default_params, **params}
        if any(not math.isfinite(params[key]) or params[key] <= 0 for key in self.primary_params):
            raise ValueError("stop and runner ATR multipliers must be finite and positive")
        sessions = session_dates(bars)
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minutes = (et.hour * 60 + et.minute).to_numpy()
        if (minutes % 5 != 0).any() or (et.second != 0).any():
            raise ValueError("5m bar timestamps must be aligned to their scheduled openings")
        deadlines = _rth_exit_minutes(sessions)
        requests, atr = self._engine_requests(bars, minutes, deadlines)
        # The fill must be inside the window and before the exit. Decline stale
        # orders across missing opens using the feed's timestamp schedule only.
        next_open = np.r_[bars.index[1:] - bars.index[:-1] == FIVE_MINUTES, True]
        for name, (first, last) in WINDOWS.items():
            requests[name] = requests[name].where(
                (minutes >= first) & (minutes + 5 <= last) & (minutes + 5 < deadlines)
                & next_open & np.isfinite(atr) & (atr > 0), 0,
            )
        calendar = self._blackouts if self._blackouts is not None else (
            RollBlackoutCalendar.quarterly_cme_equity_rolls(sessions[0].year, sessions[-1].year)
        )
        next_session = np.r_[sessions[1:] != sessions[:-1], False]
        next_minute = np.r_[minutes[1:], minutes[-1] + 5]
        flatten = (minutes + 5 >= deadlines) | next_session | (next_minute >= deadlines)
        stops = StagedStopManager(StagedStopConfig(
            atr_trail_mult=params["runner_atr"], atr_trail_activate_r=2.0,
        ))
        high, low, close = (bars[key].to_numpy() for key in ("high", "low", "close"))

        def on_entry(index: int, side: int, opening: float) -> None:
            stops.reset()
            risk = params["stop_atr"] * atr[index - 1]
            stops.open_position(side, opening, opening - side * risk)

        def should_hold(index: int) -> bool:
            return not flatten[index] and not stops.on_bar(
                high[index], low[index], close[index], atr[index],
            ).stopped

        config = ArbiterConfig(group_max_daily_losses={GROUP: 2}, blackout_calendar=calendar, costs=costs)
        return SingleSlotArbiter(ENGINES, config).arbitrate(
            bars, requests, on_entry=on_entry, should_hold=should_hold,
        )

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        return self.arbitrate(bars, params).signals

    def signals_for_costs(
        self, bars: pd.DataFrame, params: Mapping[str, int | float], costs: Costs,
    ) -> pd.Series:
        return self.arbitrate(bars, params, costs).signals
