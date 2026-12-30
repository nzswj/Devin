from collections.abc import Mapping
from dataclasses import dataclass, replace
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
    decision_rows: np.ndarray
    decision_close: np.ndarray
    entry_allowed: np.ndarray | None
    atr: np.ndarray
    fixed: "_FixedReplayBracket | None"


@dataclass(frozen=True)
class _FixedReplayBracket:
    stops: np.ndarray
    targets: np.ndarray | None
    min_reward_r: float
    max_reward_r: float

    def at_open(self, row: int, side: int, opening: float, reward_r: float | None):
        stop = self.stops[row]
        risk = side * (opening - stop)
        if not risk > 0:
            return None
        if self.targets is None:
            reward = math.floor(risk * reward_r / TICK_SIZE + 1e-9) * TICK_SIZE
            target = opening + side * reward
        else:
            target = self.targets[row]
            reward = side * (target - opening)
        if self.min_reward_r * risk <= reward <= self.max_reward_r * risk:
            return stop, target
        return None


@dataclass(frozen=True)
class _MagnifiedEntries:
    state: "_ArbiterState"
    sessions: pd.DatetimeIndex
    requests: Mapping[str, _EngineReplayOrders]
    decision_ready: np.ndarray
    flatten: np.ndarray
    entry_allowed: np.ndarray
    new_session: np.ndarray
    stop_managers: Mapping[str, StagedStopManager]
    counter_trend_side: np.ndarray | None
    counter_trend_stops: Mapping[str, StagedStopManager]
    counter_trend_scale: float


@dataclass(frozen=True)
class SessionRiskLimits:
    benchmark: float
    max_losses: int | None = None
    max_stop_pct: float | None = None


class _ReplayRisk:
    def __init__(self, limits: Mapping[pd.Timestamp, SessionRiskLimits], dd_throttle_pct: float | None):
        self.limits = limits
        self.dd_throttle_pct = dd_throttle_pct
        self.equity = self.peak = 0.
        self.losses = 0
        self.benchmark = 1.

    def start_session(self, day: pd.Timestamp, prior_pnl: float) -> None:
        self.equity += prior_pnl / self.benchmark
        self.peak = max(self.peak, self.equity)
        limits = self.limits[day]
        self.benchmark = limits.benchmark
        self.losses = 0
        self.max_losses = limits.max_losses
        cap = limits.max_stop_pct
        if self.dd_throttle_pct is not None and self.peak - self.equity >= self.dd_throttle_pct:
            self.max_losses = 1
            cap = min(cap, 0.015) if cap is not None else 0.015
        self.max_risk = math.inf if cap is None else cap * self.benchmark / MULTIPLIER

    def can_enter(self, risk: float) -> bool:
        return risk <= self.max_risk and (self.max_losses is None or self.losses < self.max_losses)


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
    engine_signal_bars: Mapping[str, pd.DataFrame] | None = None,
    engine_atrs: Mapping[str, pd.Series] | None = None,
    session_risk_limits: Mapping[pd.Timestamp, SessionRiskLimits] | None = None,
    dd_throttle_pct: float | None = None,
    counter_trend_side: pd.Series | None = None,
    counter_trend_scale: float = 1.0,
    counter_trend_be_r: float = 0.75,
) -> BacktestResult:
    """Replay raw 1m bars; signal bars use opening timestamps like fetch_intraday.

    Raw order levels are indexed by the minute or signal bucket in which
    they are active and must be known before execution. Signal-bar ATR comes
    from the preceding closed bucket; minute ATR only tightens the next stop.

    In arbiter mode use fresh entry requests instead of persistent targets.
    Each request is eligible once, at the next consecutive bucket's open.
    Brackets are set or validated at the actual fill. Entry and flatten deadlines are
    independent ET times; owner exit requests execute at the next bucket open.
    Engines may use their own native bucket clock and ATR in the same replay.
    Counter-trend sides are indexed by execution session and affect only
    the selected fill's staged stop, not eligibility or its profit target.
    """
    validate_bars(bars_1m)
    minute_index = bars_1m.index
    if "session" not in bars_1m:
        raise ValueError("magnified execution requires Globex session bars")
    if bars_1m.attrs.get("timeframe", "1m") != "1m" or (
        not minute_index.equals(minute_index.floor("min"))
    ):
        raise ValueError("execution bars must be aligned to one minute")
    sessions = session_dates(bars_1m)

    def align(bars):
        validate_bars(bars)
        if "session" not in bars:
            raise ValueError("magnified execution requires Globex session bars")
        index, timeframe = bars.index, bars.attrs.get("timeframe")
        if timeframe is not None and timeframe not in ("5m", "15m", "30m"):
            raise ValueError("signal timeframe must be 5m, 15m or 30m")
        signal_sessions = session_dates(bars)
        bucket = index.searchsorted(minute_index, side="right") - 1
        matched = (bucket >= 0) & (signal_sessions.take(bucket) == sessions)
        if timeframe is not None:
            matched &= minute_index < index.take(bucket) + pd.Timedelta(minutes=MINUTES[timeframe])
        if len(np.unique(bucket[matched])) != len(index):
            raise ValueError("every signal bar must contain at least one execution minute")
        first = np.flatnonzero(matched & np.r_[True, bucket[1:] != bucket[:-1]])
        return index, timeframe, signal_sessions, bucket, matched, first

    primary = align(signal_bars)
    signal_index, timeframe, _, bucket, _, first_minute = primary
    targets = np.full(len(minute_index), np.nan)

    def expand(values, name, *, lag=False, alignment=primary):
        index, _, _, bucket, matched, _ = alignment
        if values is not None and isinstance(values, pd.Series) and values.index.equals(minute_index):
            return _resting_prices(values, minute_index, name)
        if lag and isinstance(values, pd.Series):
            values = values.shift()
        levels = _resting_prices(values, index, name)
        return np.where(matched, levels[bucket], np.nan)

    stops = expand(stop_price, "stop_price")
    limits = expand(target_price, "target_price")
    entries = None
    staged = None
    replay_risk = None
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
        native_bars = engine_signal_bars or {}
        native_atrs = engine_atrs or {}
        if not (native_bars.keys() | native_atrs.keys()) <= engine_orders.keys():
            raise ValueError("native signal bars and ATRs must map registered engines")
        state = arbiter._new_state(signal_index, {name: order.entries for name, order in engine_orders.items()},
                                   engine_indexes={name: bars.index for name, bars in native_bars.items()})
        stop_configs = engine_stop_configs or {}
        if not stop_configs.keys() <= engine_orders.keys() or any(
            not isinstance(config, StagedStopConfig) for config in stop_configs.values()
        ):
            raise ValueError("engine_stop_configs must map registered engines to StagedStopConfig values")
        staged_names = {name for name, order in engine_orders.items() if order.fixed_bracket is None}
        if staged_stop_config is None and staged_names - stop_configs.keys():
            raise ValueError("arbiter mode requires staged stops for engines without fixed brackets")
        if stop_configs.keys() - staged_names:
            raise ValueError("fixed brackets cannot use engine staged stops")

        def exit_flags(flags, name, index):
            if flags is None:
                return None
            if not isinstance(flags, pd.Series) or not flags.index.equals(index) or not flags.isin((0, 1)).all():
                raise ValueError(f"{name} must be boolean and aligned to the signal bars")
            return flags.to_numpy(dtype=bool)

        local = minute_index.tz_convert(EXCHANGE_TZ)
        clock = local.hour * 3600 + local.minute * 60

        def seconds(deadline):
            return deadline.hour * 3600 + deadline.minute * 60 + deadline.second + deadline.microsecond / 1e6

        allowed = clock < seconds(no_new_entry_after) if no_new_entry_after is not None else np.ones(len(clock), bool)
        clocks = {id(signal_bars): primary}
        decisions = {}
        expanded_atrs = {}
        requests = {}
        decision_ready = np.zeros(len(clock), dtype=bool)
        for engine in state.engines:
            name = engine.name
            order = engine_orders[name]
            bars = native_bars.get(name, signal_bars)
            key = id(bars)
            if key not in clocks:
                clocks[key] = align(bars)
            index, frequency, days, bins, _, first = clocks[key]
            if frequency is None:
                raise ValueError("arbiter mode requires a signal timeframe for every engine")
            if key not in decisions:
                available = first[bins[first] > 0]
                current = bins[available]
                previous = current - 1
                adjacent = (index.take(current) - index.take(previous)) == pd.Timedelta(minutes=MINUTES[frequency])
                eligible = adjacent & (days.take(current) == days.take(previous))
                rows = np.full(len(clock), -1, dtype=int)
                rows[available[eligible]] = previous[eligible]
                decisions[key] = rows, bars["close"].to_numpy()
                decision_ready |= rows >= 0
            rows, closes = decisions[key]
            sides = order.entries.to_numpy(dtype=int)
            risk = _resting_prices(order.risk_points, index, f"{name} risk_points")
            bracket = order.fixed_bracket
            fixed = None
            if bracket is not None:
                fixed_stops = _resting_prices(bracket.stop, index, f"{name} fixed stops")
                fixed_targets = (_resting_prices(bracket.target, index, f"{name} fixed targets")
                                 if bracket.target is not None else None)
                if any(np.isnan(levels[sides != 0]).any()
                       for levels in (fixed_stops, fixed_targets) if levels is not None):
                    raise ValueError(f"{name} fixed bracket required for each entry")
                fixed = _FixedReplayBracket(fixed_stops, fixed_targets, bracket.min_reward_r, bracket.max_reward_r)
            elif np.isnan(risk[sides != 0]).any():
                raise ValueError(f"{name} risk_points required for each entry")
            window = None
            if engine.entry_window is not None:
                start, end = engine.entry_window
                window = (clock >= seconds(start)) & (clock <= seconds(end))
            atr_series = native_atrs.get(name, atr if key == id(signal_bars) else None)
            atr_key = key, id(atr_series)
            if atr_key not in expanded_atrs:
                expanded_atrs[atr_key] = expand(atr_series, f"{name} atr", lag=True, alignment=clocks[key])
            requests[name] = _EngineReplayOrders(
                sides, risk, order.reward_r, exit_flags(order.exits, f"{name} exits", index),
                exit_flags(order.exit_if_unprofitable, f"{name} exit_if_unprofitable", index),
                rows, closes, window, expanded_atrs[atr_key], fixed,
            )
        managers = {name: stop_configs.get(name, staged_stop_config) for name in staged_names}
        counter_stops = {}
        counter_sides = None
        if counter_trend_side is not None:
            if not counter_trend_side.index.is_unique or not counter_trend_side.isin((-1, 0, 1)).all():
                raise ValueError("counter_trend_side must map unique sessions to -1, 0 or 1")
            if not 0 < counter_trend_scale <= 1:
                raise ValueError("counter_trend_scale must be in (0, 1]")
            counter_sides = counter_trend_side.reindex(sessions, fill_value=0).to_numpy(dtype=int)
            counter_stops = {
                name: StagedStopManager(replace(config, stage1_trigger_r=counter_trend_be_r, stage1_lock_r=0.0))
                for name, config in managers.items()
            }
        entries = _MagnifiedEntries(
            state, sessions, requests, decision_ready,
            clock >= seconds(flatten_at), allowed, np.r_[False, sessions[1:] != sessions[:-1]],
            {name: StagedStopManager(config) for name, config in managers.items()},
            counter_sides, counter_stops, counter_trend_scale,
        )
        if session_risk_limits is not None:
            replay_risk = _ReplayRisk(session_risk_limits, dd_throttle_pct)
        elif dd_throttle_pct is not None:
            raise ValueError("drawdown throttling requires session risk limits")
    else:
        if any(item is not None for item in (engine_orders, flatten_at, engine_stop_configs, no_new_entry_after,
                                             engine_signal_bars, engine_atrs, session_risk_limits, dd_throttle_pct,
                                             counter_trend_side)):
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
    return _replay(bars_1m, targets, costs, stops, limits, staged, entries, replay_risk)


def _replay(bars, targets, costs, stops, limits, staged=None, entries=None, replay_risk=None):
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
    bracket_stop = bracket_target = np.nan
    session_start = 0

    def close_trade(i, price, exit_fee):
        nonlocal owner
        gross = side * (price - entry_price) * MULTIPLIER
        cost = fee + exit_fee
        net = gross - cost
        if replay_risk is not None:
            replay_risk.losses += int(net < 0)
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
        if replay_risk is not None and (i == 0 or entries.new_session[i]):
            replay_risk.start_session(entries.sessions[i], math.fsum(bar_pnl[session_start:i]))
            session_start = i
        pnl = side * (opening - previous_close) * MULTIPLIER if side else 0.0
        if entries is not None:
            if entries.flatten[i]:
                target = 0
            elif side and entries.decision_ready[i]:
                order = entries.requests[owner.name]
                row = order.decision_rows[i]
                if row >= 0 and ((order.exits is not None and order.exits[row]) or (
                    order.exit_if_unprofitable is not None and order.exit_if_unprofitable[row]
                    and side * (order.decision_close[row] - entry_price) <= 0
                )):
                    target = 0
            elif not side and entries.decision_ready[i] and not roll[i] and entries.entry_allowed[i]:
                session = entries.sessions[i]
                if not entries.state.is_blackout(session):
                    requests = {}
                    fixed_brackets = {}
                    for name, order in entries.requests.items():
                        row = order.decision_rows[i]
                        requests[name] = 0
                        if row < 0 or not order.sides[row] or (
                            order.entry_allowed is not None and not order.entry_allowed[i]
                        ):
                            continue
                        requested = order.sides[row]
                        risk = order.risk[row]
                        if order.fixed is not None:
                            levels = order.fixed.at_open(row, requested, opening, order.reward_r)
                            if levels is None:
                                continue
                            fixed_brackets[name] = levels
                            risk = abs(opening - levels[0]) + 2 * fee / MULTIPLIER
                        if replay_risk is None or replay_risk.can_enter(risk):
                            requests[name] = requested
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
                    if order.fixed is not None:
                        manager = None
                        bracket_stop, bracket_target = fixed_brackets[owner.name]
                    else:
                        bracket_stop = np.nan
                        risk = order.risk[order.decision_rows[i]]
                        bracket_target = np.nan if order.reward_r is None else opening + side * risk * order.reward_r
                        if entries.counter_trend_side is not None and entries.counter_trend_side[i] == side:
                            manager = entries.counter_trend_stops[owner.name]
                            risk *= entries.counter_trend_scale
                        else:
                            manager = entries.stop_managers[owner.name]
                        manager.open_position(side, opening, opening - side * risk)
                    entries.state.record_fill(owner, session)
                elif manager is not None:
                    manager.open_position(side, opening, initial[i])
        if side:
            if entries is not None:
                limit = bracket_target
                if not np.isnan(bracket_stop):
                    stop = bracket_stop
            if manager is not None:
                stop = manager.active_stop if np.isnan(stop) else (
                    max(stop, manager.active_stop) if side == 1 else min(stop, manager.active_stop)
                )
            stop_hit = low <= stop if side == 1 else high >= stop
            limit_hit = high >= limit if side == 1 else low <= limit
            fixed_limit_at_open = not np.isnan(bracket_stop) and side * (opening - limit) >= 0
            if fixed_limit_at_open:
                fill, exit_fee = opening, fee
            elif stop_hit:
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
                current_atr = entries.requests[owner.name].atr if entries is not None else atr
                manager.on_bar(high, low, closing, current_atr[i])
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
