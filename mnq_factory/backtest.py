from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
import math
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from .data import contract_switches, session_dates, validate_bars
from .intraday import EXCHANGE_TZ, MINUTES
from .stops import StagedStopConfig, StagedStopManager

if TYPE_CHECKING:
    from .arbiter import EngineOrders, SingleSlotArbiter, _ArbiterState


MULTIPLIER = 2.0
TICK_SIZE = 0.25
TRADE_COLUMNS = [
    "entry_date", "exit_date", "side", "entry_price", "exit_price", "gross_pnl", "cost", "net_pnl"
]


@dataclass(frozen=True)
class Costs:
    commission_per_side: float = 0.62
    slippage_ticks_per_side: float = 1.0

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.commission_per_side)
            or self.commission_per_side <= 0
            or not math.isfinite(self.slippage_ticks_per_side)
            or self.slippage_ticks_per_side < 1
        ):
            raise ValueError("costs require positive commission and at least one tick/side")

    @property
    def per_side(self) -> float:
        return self.commission_per_side + self.slippage_ticks_per_side * TICK_SIZE * MULTIPLIER

    def doubled(self) -> "Costs":
        return Costs(2 * self.commission_per_side, 2 * self.slippage_ticks_per_side)


@dataclass(frozen=True)
class BacktestResult:
    trades: pd.DataFrame
    daily_pnl: pd.Series
    trade_engines: tuple[str, ...] = ()


@dataclass(frozen=True)
class _EngineReplayOrders:
    sides: np.ndarray
    risk: np.ndarray
    reward_r: float | None
    exits: np.ndarray | None
    exit_if_unprofitable: np.ndarray | None


@dataclass(frozen=True)
class _MagnifiedEntries:
    state: "_ArbiterState"
    sessions: pd.DatetimeIndex
    requests: Mapping[str, _EngineReplayOrders]
    entry_rows: np.ndarray
    exit_rows: np.ndarray
    decision_close: np.ndarray
    flatten: np.ndarray
    entry_allowed: np.ndarray
    new_session: np.ndarray
    stop_managers: Mapping[str, StagedStopManager]


def _resting_prices(prices: pd.Series | None, index: pd.Index, name: str) -> np.ndarray:
    if prices is None:
        return np.full(len(index), np.nan)
    if not isinstance(prices, pd.Series) or not prices.index.equals(index):
        raise ValueError(f"{name} must be a Series aligned to the bars")
    values = pd.to_numeric(prices, errors="raise").to_numpy(dtype=float, na_value=np.nan)
    if (np.isinf(values) | (values <= 0)).any():
        raise ValueError(f"{name} must contain positive prices or NaN")
    return values


def backtest(
    bars: pd.DataFrame,
    signals: pd.Series,
    costs: Costs = Costs(),
    *,
    stop_price: pd.Series | None = None,
    target_price: pd.Series | None = None,
) -> BacktestResult:
    """Fill prior-close position targets at the next open.

    Optional resting prices are indexed by the bar on which they are active
    (including entry bars) and must be known at its open. NaN disables an
    order. If both levels are touched, the stop wins; profit limits receive
    no opening-gap improvement. A stop does not cancel subsequent signals.
    """
    validate_bars(bars)
    targets = _position_targets(signals, bars.index)
    stops = _resting_prices(stop_price, bars.index, "stop_price")
    limits = _resting_prices(target_price, bars.index, "target_price")
    return _replay(bars, targets, costs, stops, limits)


def _position_targets(signals: pd.Series, index: pd.Index) -> np.ndarray:
    if not isinstance(signals, pd.Series) or not signals.index.equals(index):
        raise ValueError("strategy signals must be a Series aligned to the bars")
    if not signals.isin((-1, 0, 1)).all():
        raise ValueError("strategy signals must be -1, 0, or 1")
    return signals.shift(fill_value=0).to_numpy(dtype=float)


def backtest_magnified(
    bars_1m: pd.DataFrame,
    signal_bars: pd.DataFrame,
    signals: pd.Series | None = None,
    costs: Costs = Costs(),
    *,
    stop_price: pd.Series | None = None,
    target_price: pd.Series | None = None,
    staged_stop_config: StagedStopConfig | None = None,
    initial_stop_price: pd.Series | None = None,
    atr: pd.Series | None = None,
    arbiter: "SingleSlotArbiter | None" = None,
    engine_orders: "Mapping[str, EngineOrders] | None" = None,
    flatten_at: time | None = None,
    engine_stop_configs: Mapping[str, StagedStopConfig] | None = None,
    no_new_entry_after: time | None = None,
) -> BacktestResult:
    """Replay raw 1m bars; signal bars use opening timestamps like fetch_intraday.

    Raw order levels are indexed by the minute or signal bucket in which
    they are active and must be known before execution. Signal-bar ATR comes
    from the preceding closed bucket; minute ATR only tightens the next stop.

    In arbiter mode use fresh entry requests instead of persistent targets.
    Each request is eligible once, at the next consecutive bucket's open.
    Brackets are set from the actual fill. Entry and flatten deadlines are
    independent ET times. Owner exits can use the next available bucket in the
    same session even if one or more buckets are missing.
    """
    validate_bars(bars_1m)
    validate_bars(signal_bars)
    minute_index, signal_index = bars_1m.index, signal_bars.index
    if "session" not in bars_1m or "session" not in signal_bars:
        raise ValueError("magnified execution requires Globex session bars")
    if bars_1m.attrs.get("timeframe", "1m") != "1m" or (
        not minute_index.equals(minute_index.floor("min"))
    ):
        raise ValueError("execution bars must be aligned to one minute")
    timeframe = signal_bars.attrs.get("timeframe")
    if timeframe is not None and timeframe not in ("5m", "15m", "30m"):
        raise ValueError("signal timeframe must be 5m, 15m or 30m")

    bucket = signal_index.searchsorted(minute_index, side="right") - 1
    signal_sessions, sessions = session_dates(signal_bars), session_dates(bars_1m)
    matched = (bucket >= 0) & (signal_sessions.take(bucket) == sessions)
    if timeframe is not None:
        matched &= minute_index < signal_index.take(bucket) + pd.Timedelta(minutes=MINUTES[timeframe])
    if len(np.unique(bucket[matched])) != len(signal_index):
        raise ValueError("every signal bar must contain at least one execution minute")
    first_minute = np.flatnonzero(matched & np.r_[True, bucket[1:] != bucket[:-1]])
    targets = np.full(len(minute_index), np.nan)

    def expand(values, name, *, lag=False):
        if values is not None and isinstance(values, pd.Series) and values.index.equals(minute_index):
            return _resting_prices(values, minute_index, name)
        if lag and isinstance(values, pd.Series):
            values = values.shift()
        levels = _resting_prices(values, signal_index, name)
        return np.where(matched, levels[bucket], np.nan)

    stops = expand(stop_price, "stop_price")
    limits = expand(target_price, "target_price")
    entries = None
    staged = None
    if arbiter is not None:
        if signals is not None or any(level is not None for level in (stop_price, target_price, initial_stop_price)):
            raise ValueError("arbiter mode uses engine orders instead of signals or absolute brackets")
        if engine_orders is None or timeframe is None:
            raise ValueError("arbiter mode requires engine orders and a signal timeframe")
        if not isinstance(flatten_at, time) or flatten_at.tzinfo is not None:
            raise ValueError("arbiter mode requires a timezone-naive ET flatten_at time")
        if no_new_entry_after is not None and (
            not isinstance(no_new_entry_after, time) or no_new_entry_after.tzinfo is not None
        ):
            raise ValueError("no_new_entry_after must be a timezone-naive ET time")
        state = arbiter._new_state(signal_index, {name: order.entries for name, order in engine_orders.items()})
        stop_configs = engine_stop_configs or {}
        if not stop_configs.keys() <= engine_orders.keys() or any(
            not isinstance(config, StagedStopConfig) for config in stop_configs.values()
        ):
            raise ValueError("engine_stop_configs must map registered engines to StagedStopConfig values")
        if staged_stop_config is None and engine_orders.keys() - stop_configs.keys():
            raise ValueError("arbiter mode requires staged stops for every engine")

        def exit_flags(flags, name):
            if flags is None:
                return None
            if not isinstance(flags, pd.Series) or not flags.index.equals(signal_index) or not flags.isin((0, 1)).all():
                raise ValueError(f"{name} must be boolean and aligned to the signal bars")
            return flags.to_numpy(dtype=bool)

        requests = {}
        for name, order in engine_orders.items():
            sides = order.entries.to_numpy(dtype=int)
            risk = _resting_prices(order.risk_points, signal_index, f"{name} risk_points")
            if np.isnan(risk[sides != 0]).any():
                raise ValueError(f"{name} risk_points required for each entry")
            requests[name] = _EngineReplayOrders(
                sides, risk, order.reward_r, exit_flags(order.exits, f"{name} exits"),
                exit_flags(order.exit_if_unprofitable, f"{name} exit_if_unprofitable"),
            )
        available = first_minute[bucket[first_minute] > 0]
        current = bucket[available]
        previous = current - 1
        bucket_length = pd.Timedelta(minutes=MINUTES[timeframe])
        adjacent = signal_index.take(current) - signal_index.take(previous) == bucket_length
        same_session = signal_sessions.take(current) == signal_sessions.take(previous)
        entry_eligible = adjacent & same_session
        exit_eligible = same_session & (minute_index.take(available) - signal_index.take(previous) >= bucket_length)
        entry_rows = np.full(len(minute_index), -1, dtype=int)
        exit_rows = np.full(len(minute_index), -1, dtype=int)
        entry_rows[available[entry_eligible]] = previous[entry_eligible]
        exit_rows[available[exit_eligible]] = previous[exit_eligible]
        local = minute_index.tz_convert(EXCHANGE_TZ)
        clock = local.hour * 3600 + local.minute * 60

        def seconds(deadline):
            return deadline.hour * 3600 + deadline.minute * 60 + deadline.second + deadline.microsecond / 1e6

        allowed = clock < seconds(no_new_entry_after) if no_new_entry_after is not None else np.ones(len(clock), bool)
        entries = _MagnifiedEntries(
            state, sessions, requests, entry_rows, exit_rows, signal_bars["close"].to_numpy(),
            clock >= seconds(flatten_at), allowed, np.r_[False, sessions[1:] != sessions[:-1]],
            {name: StagedStopManager(stop_configs.get(name, staged_stop_config)) for name in requests},
        )
        staged = None, None, expand(atr, "atr", lag=True)
    else:
        if any(item is not None for item in (engine_orders, flatten_at, engine_stop_configs, no_new_entry_after)):
            raise ValueError("engine orders, entry/flatten times and engine stop configs require an arbiter")
        shifted = _position_targets(signals, signal_index)
        targets[first_minute] = shifted[bucket[first_minute]]
    if staged_stop_config is not None and arbiter is None:
        if initial_stop_price is None:
            raise ValueError("initial_stop_price is required for staged stops")
        staged = (
            StagedStopManager(staged_stop_config),
            expand(initial_stop_price, "initial_stop_price"),
            expand(atr, "atr", lag=True),
        )
    return _replay(bars_1m, targets, costs, stops, limits, staged, entries)


def _replay(bars, targets, costs, stops, limits, staged=None, entries=None):
    trades = []
    trade_engines = []
    bar_pnl = []
    side = 0
    entry_date = entry_price = previous_close = None
    fee = costs.per_side
    slippage = costs.slippage_ticks_per_side * TICK_SIZE
    switches = contract_switches(bars)
    manager, initial, atr = staged if staged is not None else (None, None, None)
    owner = None
    bracket_target = np.nan

    def close_trade(i, price, exit_fee):
        nonlocal owner
        gross = side * (price - entry_price) * MULTIPLIER
        cost = fee + exit_fee
        net = gross - cost
        trades.append((entry_date, bars.index[i], side, entry_price, price, gross, cost, net))
        if entries is not None:
            trade_engines.append(owner.name)
            entries.state.record_close(owner, entries.sessions[i], net)
            owner = None
        if manager is not None:
            manager.reset()

    roll = switches.to_numpy(dtype=bool) if switches is not None else np.zeros(len(bars), dtype=bool)
    for i, (day, opening, high, low, closing, target, stop, limit) in enumerate(
        zip(bars.index, bars["open"], bars["high"], bars["low"], bars["close"], targets, stops, limits)
    ):
        if side and (roll[i] or (entries is not None and entries.new_session[i])):
            close_trade(i - 1, previous_close, fee)
            bar_pnl[-1] -= fee
            side = 0
        pnl = side * (opening - previous_close) * MULTIPLIER if side else 0.0
        if entries is not None:
            row = entries.entry_rows[i]
            exit_row = entries.exit_rows[i]
            if entries.flatten[i]:
                target = 0
            elif side and exit_row >= 0:
                order = entries.requests[owner.name]
                if (order.exits is not None and order.exits[exit_row]) or (
                    order.exit_if_unprofitable is not None and order.exit_if_unprofitable[exit_row]
                    and side * (entries.decision_close[exit_row] - entry_price) <= 0
                ):
                    target = 0
            elif not side and row >= 0 and not roll[i] and entries.entry_allowed[i]:
                session = entries.sessions[i]
                if not entries.state.is_blackout(session):
                    requests = {name: order.sides[row] for name, order in entries.requests.items()}
                    owner = entries.state.select(session, requests)
                    if owner is not None:
                        target = requests[owner.name]
        if not np.isnan(target) and target != side:
            if side:
                close_trade(i, opening, fee)
                pnl -= fee
            side = int(target)
            if side:
                entry_date, entry_price = day, opening
                pnl -= fee
                if entries is not None:
                    order = entries.requests[owner.name]
                    risk = order.risk[row]
                    manager = entries.stop_managers[owner.name]
                    manager.open_position(side, opening, opening - side * risk)
                    bracket_target = np.nan if order.reward_r is None else opening + side * risk * order.reward_r
                    entries.state.record_fill(owner, session)
                elif manager is not None:
                    manager.open_position(side, opening, initial[i])
        if side:
            if entries is not None:
                limit = bracket_target
            if manager is not None:
                stop = manager.active_stop if np.isnan(stop) else (
                    max(stop, manager.active_stop) if side == 1 else min(stop, manager.active_stop)
                )
            stop_hit = low <= stop if side == 1 else high >= stop
            limit_hit = high >= limit if side == 1 else low <= limit
            if stop_hit:
                trigger = min(opening, stop) if side == 1 else max(opening, stop)
                fill = trigger - side * slippage
                exit_fee = costs.commission_per_side
            elif limit_hit:
                fill, exit_fee = limit, fee
            else:
                fill, exit_fee = closing, 0.0
            pnl += side * (fill - opening) * MULTIPLIER
            if stop_hit or limit_hit:
                close_trade(i, fill, exit_fee)
                pnl -= exit_fee
                side = 0
            elif manager is not None:
                manager.on_bar(high, low, closing, atr[i])
        if i == len(bars) - 1 and side:
            close_trade(i, closing, fee)
            pnl -= fee
        bar_pnl.append(pnl)
        previous_close = closing

    pnl = pd.Series(bar_pnl, index=bars.index, name="daily_pnl", dtype=float)
    if "session" in bars:
        pnl = pnl.groupby(session_dates(bars)).sum()
    trade_dates = bars.index.dtype if bars.index.tz is not None else "datetime64[ns]"
    return BacktestResult(
        pd.DataFrame(trades, columns=TRADE_COLUMNS).astype({
            "entry_date": trade_dates, "exit_date": trade_dates, "side": "int64",
            "entry_price": "float64", "exit_price": "float64", "gross_pnl": "float64",
            "cost": "float64", "net_pnl": "float64",
        }),
        pnl,
        tuple(trade_engines),
    )
