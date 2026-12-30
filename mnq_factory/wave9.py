"""Canonical Wave 9 cash-session signals on Databento MNQ 15-minute bars."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import gzip
from io import StringIO
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
    USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday,
)

from .backtest import TICK_SIZE, BacktestResult, Costs, backtest
from .data import contract_switches, validate_bars
from .intraday import EXCHANGE_TZ, fetch_intraday
from .stops import StagedStopManager


IS = (date(2020, 1, 1), date(2023, 12, 31))
ASSET = "mnq_15m_2020_2026.csv.gz"
ROLL_ASSET = "mnq_roll_dates.csv"
PRIMITIVES = (
    "P1_TOM", "P2_DOW_HOLIDAY", "P3_IBS_VOL", "P4_OR30_VWAP", "P5_NR7_VOLCOMP",
    "P6_GAP_FADE", "P7_OVERNIGHT_DRIFT",
)
N = len(PRIMITIVES)
_ET = ZoneInfo(EXCHANGE_TZ)
_OPEN = 9 * 60 + 30
_BAR = 15


@dataclass(frozen=True)
class BoundedReleaseProvider:
    path: Path
    timeframe = "15m"
    timezone = "UTC"

    def load(self, start: date, end: date) -> pd.DataFrame:
        first = datetime.combine(start - timedelta(days=1), time(18), _ET)
        cutoff = datetime.combine(end, time(17), _ET)
        with gzip.open(self.path, "rt", encoding="utf-8") as source:
            header = next(source, "")
            if header.strip() != "ts,open,high,low,close,volume,symbol":
                raise ValueError("unexpected Databento 15m release header")
            lines = [header]
            for line in source:
                stamp = datetime.fromisoformat(line.partition(",")[0])
                if stamp.tzinfo is None:
                    raise ValueError("Databento release timestamps must have UTC offsets")
                if stamp >= cutoff:
                    break
                if stamp >= first:
                    lines.append(line)
        return pd.read_csv(StringIO("".join(lines))).assign(source="Databento release")


def load_bars(root: Path, start: date, end: date) -> pd.DataFrame:
    """Load inclusive Globex session dates; do not decode prices past the cutoff."""
    return fetch_intraday(BoundedReleaseProvider(root / ASSET), start, end, "15m")


def load_roll_dates(root: Path, start: date, end: date) -> tuple[date, ...]:
    """Read dated release switches, excluding its initial-contract header row."""
    dates = []
    with (root / ROLL_ASSET).open(encoding="utf-8") as source:
        if next(source, "").strip() != "ts,symbol":
            raise ValueError("unexpected Databento roll release header")
        next(source, None)
        for line in source:
            day = date.fromisoformat(line.partition(",")[0])
            if day > end:
                break
            if day >= start:
                dates.append(day)
    return tuple(dates)


class _CashHolidays(AbstractHolidayCalendar):
    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay, USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
        Holiday("Carter National Day of Mourning", year=2025, month=1, day=9),
    ]


def cash_calendar(first: date, last: date) -> pd.DataFrame:
    """Scheduled US equity cash sessions used for RTH on CME equity-index futures."""
    start = pd.Timestamp(first).to_period("M").start_time
    end = pd.Timestamp(last).to_period("M").end_time.normalize()
    holidays = _CashHolidays().holidays(start, end + pd.Timedelta(days=7))
    holidays = holidays[holidays.day_of_week < 5]
    sessions = pd.date_range(start, end, freq="B").difference(holidays)
    months = sessions.to_period("M")
    ordinal = pd.Series(1, index=sessions).groupby(months).cumsum()
    count = ordinal.groupby(months).transform("size")
    pre_holiday = holidays.map(lambda day: day - pd.offsets.CustomBusinessDay(holidays=holidays))
    early = ((sessions.month == 11) & (sessions.day_of_week == 4) & (sessions.day >= 23)
             & (sessions.day <= 29)) | ((sessions.month == 7) & (sessions.day == 3)) | (
                 (sessions.month == 12) & (sessions.day == 24))
    return pd.DataFrame({
        "tom": (ordinal <= 3) | (ordinal > count - 2),
        "pre_holiday": sessions.isin(pre_holiday),
        "close_minute": np.where(early, 13 * 60, 16 * 60),
    }, index=sessions).loc[pd.Timestamp(first):pd.Timestamp(last)]


@dataclass(frozen=True)
class TradePlan:
    entry: int
    exit: int
    side: int
    risk_points: float | None = None
    target: float = np.nan


class _Tape:
    def __init__(self, bars: pd.DataFrame):
        validate_bars(bars)
        if not {"session", "symbol", "volume"}.issubset(bars):
            raise ValueError("Wave 9 needs 15m session, volume and symbol data")
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minute = et.hour * 60 + et.minute
        if (minute % _BAR != 0).any() or (et.second != 0).any():
            raise ValueError("Wave 9 needs aligned 15m bars")
        self.bars = bars
        self.open, self.high, self.low, self.close, self.volume = (
            bars[key].to_numpy(dtype=float) for key in ("open", "high", "low", "close", "volume")
        )
        self.switches = np.flatnonzero(contract_switches(bars).to_numpy())
        self.contract = bars.symbol.to_numpy()
        self.minute = np.asarray(minute)
        self.rth = {}
        self.calendar = cash_calendar(bars.session.iloc[0].date(), bars.session.iloc[-1].date())
        records = {}
        for day, positions in bars.groupby("session").indices.items():
            if day not in self.calendar.index:
                continue
            close_minute = self.calendar.at[day, "close_minute"]
            rows = positions[(_OPEN <= self.minute[positions]) & (self.minute[positions] <= close_minute)]
            if not np.array_equal(self.minute[rows], np.arange(_OPEN, close_minute + 1, _BAR)):
                raise ValueError(f"missing scheduled 15m RTH bars for {day.date()}")
            self.rth[day] = rows
            opening, closing = rows[0], rows[-2]
            if self.next_roll(opening) > closing:
                records[day] = (self.open[opening], self.high[rows[:-1]].max(), self.low[rows[:-1]].min(),
                                self.close[closing], self.contract[closing])
        daily = pd.DataFrame.from_dict(records, orient="index", columns=["open", "high", "low", "close", "symbol"])
        self.daily = _daily_indicators(daily.reindex(self.calendar.index))

    def next_roll(self, row: int) -> int:
        offset = self.switches.searchsorted(row, side="right")
        return int(self.switches[offset]) if offset < len(self.switches) else len(self.bars)


def _daily_indicators(daily: pd.DataFrame) -> pd.DataFrame:
    span = daily.high - daily.low
    prior_close = daily.close.shift().where(daily.symbol.eq(daily.symbol.shift()))
    true_range = pd.concat([span, (daily.high - prior_close).abs(), (daily.low - prior_close).abs()], axis=1).max(axis=1)
    atr5, atr20 = (true_range.rolling(n).mean() for n in (5, 20))
    return daily.assign(ibs=(daily.close - daily.low) / span.where(span > 0),
                        atr14=true_range.rolling(14).mean(), vol_ratio=atr5 / atr20.where(atr20 > 0),
                        nr7=span.eq(span.rolling(7).min()))


def _plans(tape: _Tape) -> dict[str, list[TradePlan]]:
    plans: dict[str, list[TradePlan]] = {name: [] for name in PRIMITIVES}
    p1, p2, p3, p4, p5, p6, p7 = plans.values()
    days = tape.calendar.index
    today = tape.daily
    previous = today.shift()
    for i, day in enumerate(days):
        if day not in tape.rth:
            continue
        rows = tape.rth[day]
        opening, flat = rows[0], rows[-1]
        attrs, prior = tape.calendar.loc[day], previous.loc[day]
        same_contract = pd.notna(prior.symbol) and prior.symbol == tape.contract[opening]
        if attrs.tom:
            p1.append(TradePlan(opening, flat, 1))
        turnaround = (day.day_of_week == 1 and i > 0 and (day - days[i - 1]).days == 1
                      and prior.close < prior.open)
        if attrs.pre_holiday or turnaround:
            p2.append(TradePlan(opening, flat, 1))
        if pd.notna(prior.ibs) and pd.notna(prior.vol_ratio) and prior.ibs < .20 and prior.vol_ratio < 1.5:
            p3.append(TradePlan(opening, flat, 1))

        next_roll = tape.next_roll(opening)
        if rows[3] < flat and rows[3] < next_roll:
            span = tape.high[rows[:2]].max() - tape.low[rows[:2]].min()
            typical = (tape.high[rows[:3]] + tape.low[rows[:3]] + tape.close[rows[:3]]) / 3
            volume = tape.volume[rows[:3]]
            if span > 0 and volume.sum() > 0:
                vwap = np.average(typical, weights=volume)
                close = tape.close[rows[2]]
                direction = (1 if close > max(tape.high[rows[:2]].max(), vwap)
                             else -1 if close < min(tape.low[rows[:2]].min(), vwap) else 0)
                if direction:
                    p4.append(TradePlan(rows[3], flat, direction, span))

        if same_contract and prior.atr14 > 0 and (prior.nr7 or prior.vol_ratio < .80):
            for signal, entry in zip(rows[:-2], rows[1:-1]):
                if entry >= next_roll:
                    break
                mark = tape.close[signal]
                direction = 1 if mark > prior.high else -1 if mark < prior.low else 0
                if direction:
                    p5.append(TradePlan(entry, flat, direction, prior.atr14))
                    break

        if same_contract and prior.atr14 > 0 and rows[1] < next_roll:
            gap = tape.open[opening] - prior.close
            if .25 <= abs(gap) / prior.atr14 <= 1.0:
                if gap < 0 and prior.ibs < .25 and tape.high[opening] < prior.close:
                    p6.append(TradePlan(rows[1], flat, 1, prior.atr14, prior.close))
                elif gap > 0 and prior.ibs > .75 and tape.low[opening] > prior.close:
                    p6.append(TradePlan(rows[1], flat, -1, prior.atr14, prior.close))

        if (attrs.close_minute == 16 * 60 and today.at[day, "vol_ratio"] < 1.5
                and i + 1 < len(days) and days[i + 1] in tape.rth):
            p7.append(TradePlan(flat, tape.rth[days[i + 1]][0], 1))
    return plans


def _execute(tape: _Tape, plans: list[TradePlan], costs: Costs) -> BacktestResult:
    bars = tape.bars
    targets = np.zeros(len(bars), dtype=int)
    stops = np.full(len(bars), np.nan)
    limits = np.full(len(bars), np.nan)
    last_exit = 0
    for plan in plans:
        if not 0 < plan.entry < plan.exit < len(bars) or plan.entry <= last_exit:
            raise ValueError("trade plans must have ordered, non-overlapping executable boundaries")
        if tape.contract[plan.entry] != tape.contract[plan.entry - 1]:
            continue
        exit_row = min(plan.exit, tape.next_roll(plan.entry))
        last_exit = exit_row
        if plan.risk_points is not None:
            manager = StagedStopManager()
            opening = tape.open[plan.entry]
            risk_ticks = max(1, math.floor(plan.risk_points / TICK_SIZE))
            manager.open_position(plan.side, opening, opening - plan.side * risk_ticks * TICK_SIZE)
            for i in range(plan.entry, exit_row):
                update = manager.on_bar(tape.high[i], tape.low[i], tape.close[i])
                stops[i], limits[i] = update.stop_price_checked, plan.target
                limit_hit = tape.high[i] >= plan.target if plan.side == 1 else tape.low[i] <= plan.target
                if update.stopped or limit_hit:
                    exit_row = i + 1
                    last_exit = i
                    break
        targets[plan.entry - 1:exit_row - 1] = plan.side
    return backtest(bars, pd.Series(targets, index=bars.index), costs,
                    stop_price=pd.Series(stops, index=bars.index), target_price=pd.Series(limits, index=bars.index))


def scan_primitives(bars: pd.DataFrame, costs: Costs = Costs()) -> dict[str, tuple[BacktestResult, BacktestResult]]:
    """Run each canonical primitive, pairing baseline and 2× cost results."""
    tape = _Tape(bars)
    return {name: (_execute(tape, plans, costs), _execute(tape, plans, costs.doubled()))
            for name, plans in _plans(tape).items()}
