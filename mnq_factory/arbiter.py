from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
import math
from numbers import Integral

import numpy as np
import pandas as pd

from .backtest import MULTIPLIER, Costs
from .data import contract_switches, session_dates, validate_bars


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


class _SessionLimits:
    def __init__(self, engines, config, sessions):
        self.engines = engines
        self.config = config
        self.blackout_days = {day for day in sessions.unique()
                              if config.blackout_calendar and config.blackout_calendar.is_blackout(day)}
        self.trades = Counter()
        self.losses = Counter()
        self.pnl = Counter()
        self.halted = set()

    def choose(self, day, requests, i):
        for engine in self.engines:
            request = requests[engine.name][i]
            cap = engine.max_trades_per_day
            if (request and (cap is None or self.trades[day, engine.name] < cap)
                    and (day, engine.group) not in self.halted):
                return engine, int(request)
        return None, 0

    def close(self, engine, day, net_pnl):
        if engine.group is None:
            return
        key = (day, engine.group)
        self.losses[key] += int(net_pnl < 0)
        self.pnl[key] += net_pnl
        count_limit = (self.config.group_max_daily_losses or {}).get(engine.group)
        dollar_limit = (self.config.group_loss_halt_dollars or {}).get(engine.group)
        pnl = self.pnl[key]
        if ((count_limit is not None and self.losses[key] >= count_limit)
                or (dollar_limit is not None and (pnl <= -dollar_limit
                    or math.isclose(pnl, -dollar_limit, rel_tol=0.0, abs_tol=1e-9)))):
            self.halted.add(key)


class _MagnifiedPolicy:
    def __init__(self, sessions, requests, flatten, limits):
        self.sessions = sessions
        self.requests = requests
        self.flatten = flatten
        self.limits = limits
        self.entry_bars = np.logical_or.reduce([request != 0 for request in requests.values()])
        self.owner = None

    def target_at_open(self, i, side):
        if side:
            day = self.sessions[i]
            if (self.flatten[i] or day != self.sessions[i - 1]
                    or (day in self.limits.blackout_days and self.limits.config.flatten_on_blackout)):
                return 0
            return side
        if self.flatten[i] or not self.entry_bars[i]:
            return 0
        day = self.sessions[i]
        if day in self.limits.blackout_days:
            return 0
        self.owner, target = self.limits.choose(day, self.requests, i)
        if self.owner is not None:
            self.limits.trades[day, self.owner.name] += 1
        return target

    def on_close(self, i, net_pnl):
        self.limits.close(self.owner, self.sessions[i], net_pnl)
        self.owner = None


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
        requests = self._requests(bars, engine_signals)
        config = self._config
        roundtrip_cost = 2 * config.costs.per_side
        sessions = session_dates(bars)
        limits = _SessionLimits(self._engines, config, sessions)
        switches = contract_switches(bars)
        roll = switches.to_numpy() if switches is not None else [False] * len(bars)
        targets: list[int] = []
        owners: list[str | None] = []
        owner = pending_owner = None
        side = target = 0
        entry_price = 0.0
        previous_close = 0.0
        last = len(bars) - 1
        for i, (day, opening, closing) in enumerate(zip(sessions, bars["open"], bars["close"])):
            if owner is not None and roll[i]:
                limits.close(owner, sessions[i - 1], side * (previous_close - entry_price) * MULTIPLIER - roundtrip_cost)
                owner, pending_owner, target = None, None, 0
                targets[-1], owners[-1] = 0, None
            elif owner is not None and not target:
                limits.close(owner, day, side * (opening - entry_price) * MULTIPLIER - roundtrip_cost)
                owner = None
            elif pending_owner is not None and not side:
                owner = pending_owner
                entry_price = opening
                limits.trades[day, owner.name] += 1
            side = target

            fill_day = sessions[i + 1] if i < last else day
            blackout = day in limits.blackout_days or fill_day in limits.blackout_days
            target, pending_owner = 0, None
            if owner is not None:
                if requests[owner.name][i] == side and not (blackout and config.flatten_on_blackout):
                    target, pending_owner = side, owner
            elif not blackout:
                pending_owner, target = limits.choose(fill_day, requests, i)

            targets.append(target)
            owners.append(pending_owner.name if pending_owner is not None else None)
            previous_close = closing
            if i == last and owner is not None:
                limits.close(owner, day, side * (closing - entry_price) * MULTIPLIER - roundtrip_cost)

        return ArbiterResult(
            pd.Series(targets, index=bars.index, name="signals", dtype=int),
            pd.Series(owners, index=bars.index, name="active_engine", dtype=object),
            dict(limits.trades), limits.halted,
        )

    def magnified_policy(self, bars, entry_requests, flatten_at_open) -> _MagnifiedPolicy:
        """Use minute-open actions and the replay's actual net fills, including stops."""
        requests = self._requests(bars, entry_requests)
        if (not isinstance(flatten_at_open, pd.Series) or not flatten_at_open.index.equals(bars.index)
                or not flatten_at_open.isin((True, False)).all()):
            raise ValueError("flatten actions must be boolean and aligned to the bars")
        sessions = session_dates(bars)
        return _MagnifiedPolicy(sessions, requests, flatten_at_open.to_numpy(dtype=bool),
                                _SessionLimits(self._engines, self._config, sessions))

    def _requests(self, bars, engine_signals):
        if engine_signals.keys() != self._names:
            raise ValueError("provide signals for exactly the registered engine names")
        for name, signals in engine_signals.items():
            if not isinstance(signals, pd.Series) or not signals.index.equals(bars.index):
                raise ValueError(f"signals for {name!r} must be a Series aligned to the bars")
            if not signals.isin((-1, 0, 1)).all():
                raise ValueError(f"signals for {name!r} must be -1, 0, or 1")

        return {name: series.to_numpy(dtype=int) for name, series in engine_signals.items()}
