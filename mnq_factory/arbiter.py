from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
import math
from numbers import Integral

import pandas as pd

from .backtest import MULTIPLIER, TRADE_COLUMNS, BacktestResult, Costs
from .data import session_dates, validate_bars
from .stops import StagedStopConfig, StagedStopManager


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
    execution: BacktestResult | None = None


@dataclass(frozen=True)
class IntradayExecution:
    stop_distances: Mapping[str, pd.Series]
    stop_configs: Mapping[str, StagedStopConfig]
    flatten_at_open: pd.Series


class SingleSlotArbiter:
    """Choose close-of-bar targets for a single contract, filled at the next open."""

    def __init__(self, engines: Sequence[EngineSpec], config: ArbiterConfig = ArbiterConfig()) -> None:
        self._engines = tuple(sorted(engines, key=lambda engine: engine.priority))
        self._names = {engine.name for engine in self._engines}
        if not self._engines or len(self._names) != len(self._engines):
            raise ValueError("register at least one engine and use unique engine names")
        self._config = config

    def arbitrate(
        self, bars: pd.DataFrame, engine_signals: Mapping[str, pd.Series],
        *, execution: IntradayExecution | None = None,
    ) -> ArbiterResult:
        """An exit or direction change must fill flat before the slot is reassigned.

        Only the scheduled next session label is used before its open: entries must
        be eligible on the fill session, and blackout flattening takes effect at
        its first open. Prices and signals are never read ahead of their bar.

        With intraday execution, requests are entries only; the standing stop
        or scheduled flatten open exits the position before reassignment.
        """
        validate_bars(bars)
        if engine_signals.keys() != self._names:
            raise ValueError("provide signals for exactly the registered engine names")
        for name, signals in engine_signals.items():
            if not isinstance(signals, pd.Series) or not signals.index.equals(bars.index):
                raise ValueError(f"signals for {name!r} must be a Series aligned to the bars")
            if not signals.isin((-1, 0, 1)).all():
                raise ValueError(f"signals for {name!r} must be -1, 0, or 1")

        if execution is not None:
            schedule = execution.flatten_at_open
            if "session" not in bars or not schedule.index.equals(bars.index) or not schedule.isin([True, False]).all():
                raise ValueError("intraday execution requires an aligned boolean flatten schedule and sessions")
            if execution.stop_distances.keys() != self._names or execution.stop_configs.keys() != self._names:
                raise ValueError("provide stop distances and configs for every engine")
            distances = {}
            for name, distance in execution.stop_distances.items():
                if not distance.index.equals(bars.index):
                    raise ValueError("stop distances must align with bars")
                requested = distance[engine_signals[name].ne(0)]
                if not requested.map(lambda d: math.isfinite(d) and d > 0).all():
                    raise ValueError("entry stop distances must be finite and positive")
                distances[name] = distance.to_numpy()
            managers = {name: StagedStopManager(cfg) for name, cfg in execution.stop_configs.items()}
            flatten = schedule.to_numpy(dtype=bool)
            fills = []
            flattened_sessions = set()

        config = self._config
        count_limits = config.group_max_daily_losses or {}
        dollar_limits = config.group_loss_halt_dollars or {}
        roundtrip_cost = 2 * config.costs.per_side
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
        requests = {name: series.to_numpy(dtype=int) for name, series in engine_signals.items()}
        targets: list[int] = []
        owners: list[str | None] = []
        owner = pending_owner = None
        side = target = 0
        entry_price = 0.0
        last = len(bars) - 1
        prices = bars[["open", "high", "low", "close"]].to_numpy()
        timestamps = bars.index
        for i, (day, (opening, high, low, closing)) in enumerate(zip(sessions, prices)):
            if owner is not None and not target:
                record_close(owner, day, side * (opening - entry_price) * MULTIPLIER - roundtrip_cost)
                owner = None
            elif pending_owner is not None and not side:
                owner = pending_owner
                entry_price = opening
                trades[day, owner.name] += 1
                if execution is not None:
                    entry_timestamp = timestamps[i]
                    distance = distances[owner.name][i - 1]
                    managers[owner.name].open_position(target, opening, opening - target * distance)
            side = target

            fill_day = sessions[i + 1] if i < last else day
            blackout = day in blackout_days or fill_day in blackout_days
            if execution is not None and flatten[i]:
                flattened_sessions.add(day)
            if execution is not None and owner is not None:
                manager = managers[owner.name]
                exit_price = reason = None
                if flatten[i]:
                    exit_price, reason = opening, "rth_flatten"
                else:
                    stop = manager.on_bar(high, low, closing)
                    if stop.stopped:
                        tick = config.costs.tick_size
                        round_stop = math.floor if side == 1 else math.ceil
                        stop_price = round_stop(stop.stop_price_checked / tick) * tick
                        exit_price = min(opening, stop_price) if side == 1 else max(opening, stop_price)
                        reason = "stop"
                if exit_price is not None:
                    gross = side * (exit_price - entry_price) * MULTIPLIER
                    net = gross - roundtrip_cost
                    fills.append((entry_timestamp, timestamps[i], side, entry_price, exit_price,
                                  gross, roundtrip_cost, net, owner.name, reason, day))
                    record_close(owner, day, net)
                    manager.reset()
                    owner, side = None, 0
                elif fill_day != day or i == last:
                    raise ValueError("missing scheduled intraday flatten bar with an open position")

            target, pending_owner = 0, None
            if owner is not None:
                if execution is not None or (
                    requests[owner.name][i] == side and not (blackout and config.flatten_on_blackout)
                ):
                    target, pending_owner = side, owner
            elif not blackout and (
                execution is None or (
                    i < last and fill_day == day and day not in flattened_sessions and not flatten[i + 1]
                )
            ):
                for engine in self._engines:
                    request = requests[engine.name][i]
                    cap = engine.max_trades_per_day
                    if (
                        request
                        and (cap is None or trades[fill_day, engine.name] < cap)
                        and (fill_day, engine.group) not in halted
                    ):
                        target, pending_owner = int(request), engine
                        break

            targets.append(target)
            owners.append(pending_owner.name if pending_owner is not None else None)
            if i == last and owner is not None:
                record_close(owner, day, side * (closing - entry_price) * MULTIPLIER - roundtrip_cost)

        backtest_result = None
        if execution is not None:
            frame = pd.DataFrame(fills, columns=[*TRADE_COLUMNS, "engine", "exit_reason", "session"])
            frame = frame.astype({
                "entry_date": timestamps.dtype, "exit_date": timestamps.dtype, "side": int,
                **dict.fromkeys(TRADE_COLUMNS[3:], float), "session": sessions.dtype,
            })
            daily = frame.groupby("session")["net_pnl"].sum().reindex(sessions.unique(), fill_value=0.0)
            backtest_result = BacktestResult(frame.drop(columns="session"), daily.rename("daily_pnl"))
        return ArbiterResult(
            pd.Series(targets, index=bars.index, name="signals", dtype=int),
            pd.Series(owners, index=bars.index, name="active_engine", dtype=object),
            dict(trades),
            halted,
            backtest_result,
        )
