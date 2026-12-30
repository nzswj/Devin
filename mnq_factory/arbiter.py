from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, time, timedelta
import math
from numbers import Integral

import pandas as pd

from .backtest import MULTIPLIER, Costs
from .data import contract_switches, session_dates, validate_bars


@dataclass(frozen=True)
class EngineSpec:
    name: str
    priority: int
    max_trades_per_day: int | None = None
    group: str | None = None
    trade_cap_group: str | None = None
    entry_window: tuple[time, time] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.priority, Integral):
            raise ValueError("engine priority must be an integer")
        cap = self.max_trades_per_day
        if cap is not None and (not isinstance(cap, Integral) or cap < 1):
            raise ValueError("max_trades_per_day must be a positive integer")
        if self.entry_window is not None:
            start, end = self.entry_window
            if any(not isinstance(t, time) or t.tzinfo is not None for t in (start, end)) or start > end:
                raise ValueError("entry_window requires ordered, timezone-naive ET times")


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
    group_loss_halt_dollars: Mapping[str, float | Mapping[int, float]] | None = None
    blackout_calendar: RollBlackoutCalendar | None = None
    flatten_on_blackout: bool = True
    costs: Costs = Costs()

    def __post_init__(self) -> None:
        if any(
            not isinstance(limit, Integral) or limit < 1
            for limit in (self.group_max_daily_losses or {}).values()
        ):
            raise ValueError("group daily loss counts must be positive integers")
        for limit in (self.group_loss_halt_dollars or {}).values():
            levels = limit.values() if isinstance(limit, Mapping) else (limit,)
            if not levels or any(not math.isfinite(level) or level <= 0 for level in levels):
                raise ValueError("group daily dollar limits must be finite and positive")


@dataclass(frozen=True)
class ArbiterResult:
    """Close-of-bar targets and their owners, plus realized session diagnostics."""

    signals: pd.Series
    active_engine: pd.Series
    daily_engine_trades: dict[tuple[pd.Timestamp, str], int]
    halted_groups: set[tuple[pd.Timestamp, str]]


@dataclass(frozen=True)
class FixedBracket:
    """Signal-bar stop and optional absolute target, validated at the next open."""

    stop: pd.Series
    target: pd.Series | None = None
    min_reward_r: float = 1.5
    max_reward_r: float = 2.5

    def __post_init__(self) -> None:
        if not (0 < self.min_reward_r <= self.max_reward_r < math.inf):
            raise ValueError("fixed bracket requires finite, positive, ordered reward bounds")


@dataclass(frozen=True)
class EngineOrders:
    """Fresh close-of-bar entries and optional owner exits at the next bucket open."""

    entries: pd.Series
    risk_points: pd.Series | None
    reward_r: float | None
    exits: pd.Series | None = None
    exit_if_unprofitable: pd.Series | None = None
    fixed_bracket: FixedBracket | None = None

    def __post_init__(self) -> None:
        if self.reward_r is not None and (not math.isfinite(self.reward_r) or self.reward_r <= 0):
            raise ValueError("reward_r must be finite and positive")
        if self.fixed_bracket is not None:
            if self.risk_points is not None or (self.fixed_bracket.target is None) == (self.reward_r is None):
                raise ValueError("fixed bracket needs a stop and exactly one target or reward_r")
            if self.exits is not None or self.exit_if_unprofitable is not None:
                raise ValueError("fixed brackets do not accept signal exits")


class _ArbiterState:
    def __init__(self, engines: Sequence[EngineSpec], config: ArbiterConfig) -> None:
        self.engines = engines
        self.config = config
        self.trades: Counter[tuple[pd.Timestamp, str]] = Counter()
        self.group_trades: Counter[tuple[pd.Timestamp, str]] = Counter()
        self.losses: Counter[tuple[pd.Timestamp, str]] = Counter()
        self.pnl: Counter[tuple[pd.Timestamp, str]] = Counter()
        self.halted: set[tuple[pd.Timestamp, str]] = set()

    def is_blackout(self, day: pd.Timestamp) -> bool:
        calendar = self.config.blackout_calendar
        return calendar is not None and calendar.is_blackout(day)

    def select(self, day: pd.Timestamp, requests: Mapping[str, int]) -> EngineSpec | None:
        for engine in self.engines:
            cap = engine.max_trades_per_day
            group = engine.trade_cap_group
            fills = self.trades[day, engine.name] if group is None else self.group_trades[day, group]
            if (
                requests[engine.name]
                and (cap is None or fills < cap)
                and (day, engine.group) not in self.halted
            ):
                return engine
        return None

    def record_fill(self, engine: EngineSpec, day: pd.Timestamp) -> None:
        self.trades[day, engine.name] += 1
        if engine.trade_cap_group is not None:
            self.group_trades[day, engine.trade_cap_group] += 1

    def record_close(self, engine: EngineSpec, day: pd.Timestamp, net_pnl: float) -> None:
        group = engine.group
        if group is None:
            return
        key = (day, group)
        self.losses[key] += int(net_pnl < 0)
        self.pnl[key] += net_pnl
        count_limit = (self.config.group_max_daily_losses or {}).get(group)
        dollar_limit = (self.config.group_loss_halt_dollars or {}).get(group)
        if isinstance(dollar_limit, Mapping):
            dollar_limit = dollar_limit[day.year]
        pnl = self.pnl[key]
        if (
            (count_limit is not None and self.losses[key] >= count_limit)
            or (
                dollar_limit is not None
                and (pnl <= -dollar_limit or math.isclose(pnl, -dollar_limit, rel_tol=0.0, abs_tol=1e-9))
            )
        ):
            self.halted.add(key)


class SingleSlotArbiter:
    """Choose close-of-bar targets for a single contract, filled at the next open."""

    def __init__(self, engines: Sequence[EngineSpec], config: ArbiterConfig = ArbiterConfig()) -> None:
        self._engines = tuple(sorted(engines, key=lambda engine: engine.priority))
        self._names = {engine.name for engine in self._engines}
        if not self._engines or len(self._names) != len(self._engines):
            raise ValueError("register at least one engine and use unique engine names")
        self._config = config

    def _new_state(
        self, index: pd.Index, engine_signals: Mapping[str, pd.Series],
        *, engine_indexes: Mapping[str, pd.Index] | None = None,
    ) -> _ArbiterState:
        if engine_signals.keys() != self._names:
            raise ValueError("provide signals for exactly the registered engine names")
        for name, signals in engine_signals.items():
            if not isinstance(signals, pd.Series) or not signals.index.equals((engine_indexes or {}).get(name, index)):
                raise ValueError(f"signals for {name!r} must be a Series aligned to the bars")
            if not signals.isin((-1, 0, 1)).all():
                raise ValueError(f"signals for {name!r} must be -1, 0, or 1")
        return _ArbiterState(self._engines, self._config)

    def arbitrate(self, bars: pd.DataFrame, engine_signals: Mapping[str, pd.Series]) -> ArbiterResult:
        """An exit or direction change must fill flat before the slot is reassigned.

        Only the scheduled next session label is used before its open: entries must
        be eligible on the fill session, and blackout flattening takes effect at
        its first open. Prices and signals are never read ahead of their bar.
        """
        if any(engine.entry_window is not None for engine in self._engines):
            raise ValueError("engine entry windows require magnified execution")
        validate_bars(bars)
        state = self._new_state(bars.index, engine_signals)
        config = self._config
        roundtrip_cost = 2 * config.costs.per_side

        sessions = session_dates(bars)
        switches = contract_switches(bars)
        roll = switches.to_numpy() if switches is not None else [False] * len(bars)
        blackout_days = {day for day in sessions.unique() if state.is_blackout(day)}
        requests = {name: series.to_numpy(dtype=int) for name, series in engine_signals.items()}
        targets: list[int] = []
        owners: list[str | None] = []
        owner = pending_owner = None
        side = target = 0
        entry_price = 0.0
        previous_close = 0.0
        last = len(bars) - 1
        for i, (day, opening, closing) in enumerate(zip(sessions, bars["open"], bars["close"])):
            if owner is not None and roll[i]:
                state.record_close(owner, sessions[i - 1], side * (previous_close - entry_price) * MULTIPLIER - roundtrip_cost)
                owner, pending_owner, target = None, None, 0
                targets[-1], owners[-1] = 0, None
            elif owner is not None and not target:
                state.record_close(owner, day, side * (opening - entry_price) * MULTIPLIER - roundtrip_cost)
                owner = None
            elif pending_owner is not None and not side:
                owner = pending_owner
                entry_price = opening
                state.record_fill(owner, day)
            side = target

            fill_day = sessions[i + 1] if i < last else day
            blackout = day in blackout_days or fill_day in blackout_days
            target, pending_owner = 0, None
            if owner is not None:
                if requests[owner.name][i] == side and not (blackout and config.flatten_on_blackout):
                    target, pending_owner = side, owner
            elif not blackout:
                pending_owner = state.select(fill_day, {name: values[i] for name, values in requests.items()})
                if pending_owner is not None:
                    target = int(requests[pending_owner.name][i])

            targets.append(target)
            owners.append(pending_owner.name if pending_owner is not None else None)
            previous_close = closing
            if i == last and owner is not None:
                state.record_close(owner, day, side * (closing - entry_price) * MULTIPLIER - roundtrip_cost)

        return ArbiterResult(
            pd.Series(targets, index=bars.index, name="signals", dtype=int),
            pd.Series(owners, index=bars.index, name="active_engine", dtype=object),
            dict(state.trades),
            state.halted,
        )
