from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
import math
from numbers import Integral
from typing import Protocol

import pandas as pd

from .backtest import Costs
from .data import session_dates, validate_bars


@dataclass(frozen=True)
class EngineSpec:
    name: str
    priority: int
    max_trades_per_day: int | None = None
    group: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.priority, Integral):
            raise ValueError("engine priority must be an integer")
        cap = self.max_trades_per_day
        if cap is not None and (not isinstance(cap, Integral) or cap < 1):
            raise ValueError("max_trades_per_day must be a positive integer")


def _easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (Meeus/Jones/Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _is_comex_month_end_holiday(day: date) -> bool:
    """Return True if *day* is a COMEX full holiday that can fall on month-end of Jan/Mar/May/Jul/Sep/Nov."""
    if day == _easter_sunday(day.year) - timedelta(days=2):  # Good Friday
        return True
    if day.month == 5 and day.weekday() == 0 and day.day >= 25:  # Memorial Day (last Monday of May)
        return True
    return False


class RollBlackoutCalendar:
    def __init__(self, dates: Iterable[date | pd.Timestamp] = ()) -> None:
        self._dates = frozenset(self._date(day) for day in dates)

    @staticmethod
    def _date(day: date | pd.Timestamp) -> date:
        if pd.isna(day):
            raise ValueError("blackout dates must not be missing")
        return pd.Timestamp(day).date()

    def is_blackout(self, session_date: date | pd.Timestamp) -> bool:
        return self._date(session_date) in self._dates

    @classmethod
    def quarterly_cme_equity_rolls(
        cls, start_year: int, end_year: int, days_before: int = 1, days_after: int = 0,
    ) -> "RollBlackoutCalendar":
        """Build calendar-day windows around quarterly third Fridays.

        Use explicit dates for holiday adjustments or a different roll convention.
        """
        if start_year > end_year:
            raise ValueError("start_year must be <= end_year")
        if any(not isinstance(days, Integral) or days < 0 for days in (days_before, days_after)):
            raise ValueError("blackout window lengths must be nonnegative integers")
        days_before, days_after = int(days_before), int(days_after)
        dates = []
        for year in range(start_year, end_year + 1):
            for month in (3, 6, 9, 12):
                fifteenth = date(year, month, 15)
                friday = fifteenth + timedelta(days=(4 - fifteenth.weekday()) % 7)
                dates.extend(
                    friday + timedelta(days=offset)
                    for offset in range(-days_before, days_after + 1)
                )
        return cls(dates)

    @classmethod
    def comex_gold_rolls(
        cls, start_year: int, end_year: int, days_before: int = 1, days_after: int = 0,
    ) -> "RollBlackoutCalendar":
        """Build calendar-day windows around active COMEX gold first-notice roll boundaries.

        Active COMEX gold (GC/MGC) delivery months are Feb, Apr, Jun, Aug, Oct, Dec,
        with first notice day on the last business day of the preceding month.
        """
        if start_year > end_year:
            raise ValueError("start_year must be <= end_year")
        if any(not isinstance(days, Integral) or days < 0 for days in (days_before, days_after)):
            raise ValueError("blackout window lengths must be nonnegative integers")
        days_before, days_after = int(days_before), int(days_after)
        dates = []
        for year in range(start_year, end_year + 1):
            for delivery_month in (2, 4, 6, 8, 10, 12):
                first_of_delivery = date(year, delivery_month, 1)
                last_prior = first_of_delivery - timedelta(days=1)
                while last_prior.weekday() >= 5 or _is_comex_month_end_holiday(last_prior):
                    last_prior -= timedelta(days=1)
                dates.extend(
                    last_prior + timedelta(days=offset)
                    for offset in range(-days_before, days_after + 1)
                )
        return cls(dates)


@dataclass(frozen=True)
class ArbiterConfig:
    group_max_daily_losses: Mapping[str, int] | None = None
    group_loss_halt_dollars: Mapping[str, float] | None = None
    blackout_calendar: RollBlackoutCalendar | None = None
    flatten_on_blackout: bool = True
    costs: Costs = Costs()

    def __post_init__(self) -> None:
        if any(
            not isinstance(limit, Integral) or limit < 1
            for limit in (self.group_max_daily_losses or {}).values()
        ):
            raise ValueError("group daily loss counts must be positive integers")
        if any(
            not math.isfinite(limit) or limit <= 0
            for limit in (self.group_loss_halt_dollars or {}).values()
        ):
            raise ValueError("group daily dollar limits must be finite and positive")


@dataclass(frozen=True)
class ArbiterResult:
    """Close-of-bar targets and their owners, plus realized session diagnostics."""

    signals: pd.Series
    active_engine: pd.Series
    daily_engine_trades: dict[tuple[pd.Timestamp, str], int]
    halted_groups: set[tuple[pd.Timestamp, str]]


class StatefulEngine(Protocol):
    """Per-bar engine callback driven by SingleSlotArbiter on actual fills and exits."""

    def on_fill(self, index: int, side: int, open_price: float) -> None: ...
    def on_close(self, index: int) -> None: ...
    def on_bar(self, index: int, is_owner: bool, side: int) -> int: ...


class _SeriesEngine:
    def __init__(self, values) -> None:
        self._values = values

    def on_fill(self, index: int, side: int, open_price: float) -> None:
        return None

    def on_close(self, index: int) -> None:
        return None

    def on_bar(self, index: int, is_owner: bool, side: int) -> int:
        return int(self._values[index])


class SingleSlotArbiter:
    """Choose close-of-bar targets for a single contract, filled at the next open."""

    def __init__(self, engines: Sequence[EngineSpec], config: ArbiterConfig = ArbiterConfig()) -> None:
        self._engines = tuple(sorted(engines, key=lambda engine: engine.priority))
        self._names = {engine.name for engine in self._engines}
        if not self._engines or len(self._names) != len(self._engines):
            raise ValueError("register at least one engine and use unique engine names")
        self._config = config

    def arbitrate(self, bars: pd.DataFrame, engine_signals: Mapping[str, pd.Series]) -> ArbiterResult:
        """An exit or direction change must fill flat before the slot is reassigned.

        Only the scheduled next session label is used before its open: entries must
        be eligible on the fill session, and blackout flattening takes effect at
        its first open. Prices and signals are never read ahead of their bar.
        """
        validate_bars(bars)
        if engine_signals.keys() != self._names:
            raise ValueError("provide signals for exactly the registered engine names")
        handlers: dict[str, StatefulEngine] = {}
        for name, signals in engine_signals.items():
            if not isinstance(signals, pd.Series) or not signals.index.equals(bars.index):
                raise ValueError(f"signals for {name!r} must be a Series aligned to the bars")
            if not signals.isin((-1, 0, 1)).all():
                raise ValueError(f"signals for {name!r} must be -1, 0, or 1")
            handlers[name] = _SeriesEngine(signals.to_numpy(dtype=int))
        return self.arbitrate_stateful(bars, handlers)

    def arbitrate_stateful(
        self, bars: pd.DataFrame, handlers: Mapping[str, StatefulEngine]
    ) -> ArbiterResult:
        """Run single-slot arbitration notifying stateful engines only on real fills and closes."""
        validate_bars(bars)
        if handlers.keys() != self._names:
            raise ValueError("provide handlers for exactly the registered engine names")

        config = self._config
        count_limits = config.group_max_daily_losses or {}
        dollar_limits = config.group_loss_halt_dollars or {}
        roundtrip_cost = 2 * config.costs.per_side
        multiplier = config.costs.contract.multiplier
        trades: Counter[tuple[pd.Timestamp, str]] = Counter()
        group_losses: Counter[tuple[pd.Timestamp, str]] = Counter()
        group_pnl: Counter[tuple[pd.Timestamp, str]] = Counter()
        halted: set[tuple[pd.Timestamp, str]] = set()

        def record_close(engine: EngineSpec, day: pd.Timestamp, net_pnl: float) -> None:
            group = engine.group
            if group is None:
                return
            key = (day, group)
            group_losses[key] += int(net_pnl < 0)
            group_pnl[key] += net_pnl
            dollar_limit = dollar_limits.get(group)
            pnl = group_pnl[key]
            if (
                (group in count_limits and group_losses[key] >= count_limits[group])
                or (
                    dollar_limit is not None
                    and (
                        pnl <= -dollar_limit
                        or math.isclose(pnl, -dollar_limit, rel_tol=0.0, abs_tol=1e-9)
                    )
                )
            ):
                halted.add(key)

        sessions = session_dates(bars)
        calendar = config.blackout_calendar
        blackout_days = {day for day in sessions.unique() if calendar and calendar.is_blackout(day)}
        targets: list[int] = []
        owners: list[str | None] = []
        owner = pending_owner = None
        side = target = 0
        entry_price = 0.0
        last = len(bars) - 1
        for i, (day, opening, closing) in enumerate(zip(sessions, bars["open"], bars["close"])):
            if owner is not None and not target:
                record_close(owner, day, side * (opening - entry_price) * multiplier - roundtrip_cost)
                handlers[owner.name].on_close(i)
                owner = None
            elif pending_owner is not None and not side:
                owner = pending_owner
                entry_price = float(opening)
                trades[day, owner.name] += 1
                handlers[owner.name].on_fill(i, target, entry_price)
            side = target

            fill_day = sessions[i + 1] if i < last else day
            blackout = day in blackout_days or fill_day in blackout_days
            target, pending_owner = 0, None
            if owner is not None:
                request = int(handlers[owner.name].on_bar(i, True, side))
                if request not in (-1, 0, 1):
                    raise ValueError(f"signal for {owner.name!r} must be -1, 0, or 1")
                if request == side and not (blackout and config.flatten_on_blackout):
                    target, pending_owner = side, owner
            elif not blackout:
                for engine in self._engines:
                    cap = engine.max_trades_per_day
                    if (
                        (cap is None or trades[fill_day, engine.name] < cap)
                        and (fill_day, engine.group) not in halted
                    ):
                        request = int(handlers[engine.name].on_bar(i, False, 0))
                        if request not in (-1, 0, 1):
                            raise ValueError(f"signal for {engine.name!r} must be -1, 0, or 1")
                        if request:
                            target, pending_owner = request, engine
                            break

            targets.append(target)
            owners.append(pending_owner.name if pending_owner is not None else None)
            if i == last and owner is not None:
                record_close(owner, day, side * (closing - entry_price) * multiplier - roundtrip_cost)
                handlers[owner.name].on_close(i)

        return ArbiterResult(
            pd.Series(targets, index=bars.index, name="signals", dtype=int),
            pd.Series(owners, index=bars.index, name="active_engine", dtype=object),
            dict(trades),
            halted,
        )
