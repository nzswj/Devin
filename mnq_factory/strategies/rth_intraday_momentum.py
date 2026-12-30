"""RTH-only intraday momentum on 15m MNQ bars ("noise area" time-of-day drift).

The noise area at a given clock time is the average absolute move from the 09:30
open to that bar's close over the prior ``lookback`` full sessions, anchored to
the wider of today's open and the prior RTH close. At each half hour from 10:00
to 15:00 ET, a close outside ``band_mult`` times that area and on the same side of
the session VWAP enters in that direction, at most once a day.

The initial stop is ``stop_atr`` times the average RTH range of the prior
``atr_period`` full sessions; StagedStopManager locks breakeven at ``stage_r`` R
and 1 R at twice that. Stop touches and the 15:30 close exit fill at the next
15m open, so positions are flat at 15:45 ET at the latest. CME holiday/early-close
sessions and the first session on each new contract are not traded.
"""
from collections.abc import Mapping

import numpy as np
import pandas as pd
from dateutil.relativedelta import FR
from pandas.tseries.holiday import (
    AbstractHolidayCalendar, Holiday, USLaborDay, USMartinLutherKingJr, USMemorialDay,
    USPresidentsDay, USThanksgivingDay, nearest_workday,
)

from ..arbiter import RollBlackoutCalendar
from ..data import session_dates
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy


RTH_OPEN, RTH_CLOSE = 9 * 60 + 30, 16 * 60
FIRST_ENTRY, LAST_ENTRY, FLATTEN = 10 * 60, 15 * 60, 15 * 60 + 45

# First session of each new front-month contract (release asset mnq_roll_dates.csv,
# with Sunday-evening switches assigned to Monday). Extend when data is extended.
ROLL_SESSIONS = (
    "2020-03-13", "2020-06-15", "2020-09-14", "2020-12-11", "2021-03-15", "2021-06-11",
    "2021-09-10", "2021-12-10", "2022-03-14", "2022-06-13", "2022-09-12", "2022-12-12",
    "2023-03-13", "2023-06-12", "2023-09-11", "2023-12-11", "2024-03-11", "2024-06-17",
    "2024-09-16", "2024-12-17", "2025-03-18", "2025-06-16", "2025-09-16", "2025-12-16",
    "2026-03-16", "2026-06-15", "2026-09-15",
)


class _ShortSessions(AbstractHolidayCalendar):
    """Weekdays on which CME equity futures halt or close before 16:00 ET."""

    rules = [
        USMartinLutherKingJr, USPresidentsDay, USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("July 3", month=7, day=3),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay, USThanksgivingDay,
        Holiday("Day after Thanksgiving", month=11, day=23, offset=pd.DateOffset(weekday=FR(1))),
        Holiday("Christmas Eve", month=12, day=24),
    ]


def short_sessions(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    days = _ShortSessions().holidays(start, end)
    return days[days.dayofweek < 5]


@register_strategy
class RthIntradayMomentum(Strategy):
    name = "rth_intraday_momentum"
    default_params = {
        "band_mult": 1.3, "lookback": 14, "stop_atr": 0.15, "stage_r": 1.5, "atr_period": 14,
    }
    primary_params = ("band_mult", "lookback", "stop_atr", "stage_r")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe") != "15m":
            raise ValueError(f"{self.name} requires 15m bars")
        sessions = session_dates(bars)
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minute = np.asarray(et.hour * 60 + et.minute)
        in_rth = (minute >= RTH_OPEN) & (minute < RTH_CLOSE)
        rows = np.flatnonzero(in_rth)
        rth = bars.iloc[rows]
        day = sessions[rows]
        by_day = rth.groupby(day)
        opens = by_day["open"].first()
        closes = by_day["close"].last()
        short = short_sessions(sessions[0], sessions[-1])
        full = ~opens.index.isin(short)

        move = (rth["close"] / opens.reindex(day).to_numpy() - 1).abs()
        move = pd.Series(move.to_numpy(), index=[day, minute[rows]]).unstack()
        noise = move[full].rolling(int(params["lookback"])).mean().shift().reindex(opens.index)
        session_range = by_day["high"].max() - by_day["low"].min()
        atr = session_range[full].rolling(int(params["atr_period"])).mean().shift().reindex(opens.index)

        typical = (rth["high"] + rth["low"] + rth["close"]) / 3
        volume = rth["volume"].groupby(day).cumsum()
        vwap = ((typical * rth["volume"]).groupby(day).cumsum() / volume.where(volume > 0)).to_numpy()

        rolls = RollBlackoutCalendar(ROLL_SESSIONS)
        previous = closes.shift()
        tradable = np.asarray(
            full & atr.notna() & previous.notna() & ~opens.index.map(rolls.is_blackout).astype(bool)
        )
        upper_anchor = np.maximum(opens, previous)
        lower_anchor = np.minimum(opens, previous)

        day_number = opens.index.get_indexer(day)
        noise_values = noise.to_numpy()
        slot = noise.columns.get_indexer(minute[rows])
        o, h, l, c = (rth[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        stage_r = params["stage_r"]
        stops = StagedStopManager(StagedStopConfig(stage_r, 0.0, 2 * stage_r, 1.0))

        targets = np.zeros(len(bars), dtype=int)
        current = -1
        side = pending = 0
        traded = False
        for i, row in enumerate(rows):
            d = day_number[i]
            if d != current:
                current, side, pending, traded = d, 0, 0, False
                stops.reset()
            if not tradable[d]:
                continue
            close_time = minute[row] + 15
            if pending:
                side, pending, traded = pending, 0, True
                stops.open_position(side, o[i], o[i] - side * params["stop_atr"] * atr.iat[d])
            if side:
                if stops.on_bar(h[i], l[i], c[i]).stopped or close_time >= FLATTEN:
                    side = 0
                    stops.reset()
            elif not traded and FIRST_ENTRY <= close_time <= LAST_ENTRY and close_time % 30 == 0:
                width = params["band_mult"] * noise_values[d, slot[i]]
                if c[i] > upper_anchor.iat[d] * (1 + width) and c[i] > vwap[i]:
                    pending = 1
                elif c[i] < lower_anchor.iat[d] * (1 - width) and c[i] < vwap[i]:
                    pending = -1
            targets[row] = side or pending
        return pd.Series(targets, index=bars.index)
