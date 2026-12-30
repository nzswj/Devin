from dataclasses import dataclass
import math
from typing import Protocol

import numpy as np
import pandas as pd

from .data import contract_switches, session_dates, validate_bars
from .intraday import MINUTES
from .stops import StagedStopConfig, StagedStopManager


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


class MinutePositionPolicy(Protocol):
    def target_at_open(self, i: int, side: int) -> int: ...

    def on_close(self, i: int, net_pnl: float) -> None: ...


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
    signals: pd.Series | None,
    costs: Costs = Costs(),
    *,
    stop_price: pd.Series | None = None,
    target_price: pd.Series | None = None,
    staged_stop_config: StagedStopConfig | None = None,
    initial_stop_price: pd.Series | None = None,
    atr: pd.Series | None = None,
    position_policy: MinutePositionPolicy | None = None,
) -> BacktestResult:
    """Replay raw 1m bars; signal bars use opening timestamps like fetch_intraday.

    Raw order levels are indexed by the minute or signal bucket in which
    they are active and must be known before execution. Signal-bar ATR comes
    from the preceding closed bucket; minute ATR only tightens the next stop.
    A minute-open position policy replaces static signals and receives net
    realized closes from this replay, including intraminute stop fills.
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

    if (signals is None) == (position_policy is None):
        raise ValueError("provide either static signals or a minute position policy")
    bucket = signal_index.searchsorted(minute_index, side="right") - 1
    matched = (bucket >= 0) & (session_dates(signal_bars).take(bucket) == session_dates(bars_1m))
    if timeframe is not None:
        matched &= minute_index < signal_index.take(bucket) + pd.Timedelta(minutes=MINUTES[timeframe])
    if len(np.unique(bucket[matched])) != len(signal_index):
        raise ValueError("every signal bar must contain at least one execution minute")
    targets = np.full(len(minute_index), np.nan)
    if signals is not None:
        shifted = _position_targets(signals, signal_index)
        first_minute = np.flatnonzero(matched & np.r_[True, bucket[1:] != bucket[:-1]])
        targets[first_minute] = shifted[bucket[first_minute]]

    def expand(values, name, *, lag=False):
        if values is not None and isinstance(values, pd.Series) and values.index.equals(minute_index):
            return _resting_prices(values, minute_index, name)
        if lag and isinstance(values, pd.Series):
            values = values.shift()
        levels = _resting_prices(values, signal_index, name)
        return np.where(matched, levels[bucket], np.nan)

    stops = expand(stop_price, "stop_price")
    limits = expand(target_price, "target_price")
    staged = None
    if staged_stop_config is not None:
        if initial_stop_price is None:
            raise ValueError("initial_stop_price is required for staged stops")
        staged = (
            StagedStopManager(staged_stop_config),
            expand(initial_stop_price, "initial_stop_price"),
            expand(atr, "atr", lag=True),
        )
    return _replay(bars_1m, targets, costs, stops, limits, staged, position_policy)


def _replay(bars, targets, costs, stops, limits, staged=None, position_policy=None):
    trades = []
    bar_pnl = []
    side = 0
    entry_date = entry_price = previous_close = None
    fee = costs.per_side
    slippage = costs.slippage_ticks_per_side * TICK_SIZE
    switches = contract_switches(bars)
    manager, initial, atr = staged if staged is not None else (None, None, None)

    def close_trade(i, day, price, exit_fee):
        gross = side * (price - entry_price) * MULTIPLIER
        cost = fee + exit_fee
        trades.append((entry_date, day, side, entry_price, price, gross, cost, gross - cost))
        if position_policy is not None:
            position_policy.on_close(i, gross - cost)
        if manager is not None:
            manager.reset()

    roll = switches.to_numpy(dtype=bool) if switches is not None else np.zeros(len(bars), dtype=bool)
    for i, (day, opening, high, low, closing, target, stop, limit) in enumerate(
        zip(bars.index, bars["open"], bars["high"], bars["low"], bars["close"], targets, stops, limits)
    ):
        if side and roll[i]:
            close_trade(i - 1, bars.index[i - 1], previous_close, fee)
            bar_pnl[-1] -= fee
            side = 0
        if position_policy is not None:
            target = 0 if roll[i] else position_policy.target_at_open(i, side)
        pnl = side * (opening - previous_close) * MULTIPLIER if side else 0.0
        if not np.isnan(target) and target != side:
            if side:
                close_trade(i, day, opening, fee)
                pnl -= fee
            side = int(target)
            if side:
                entry_date, entry_price = day, opening
                pnl -= fee
                if manager is not None:
                    if math.isfinite(initial[i]) and side * (opening - initial[i]) <= 0:
                        stop = initial[i]
                    else:
                        manager.open_position(side, opening, initial[i])
        if side:
            if manager is not None and manager.is_active:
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
                close_trade(i, day, fill, exit_fee)
                pnl -= exit_fee
                side = 0
            elif manager is not None:
                manager.on_bar(high, low, closing, atr[i])
        if i == len(bars) - 1 and side:
            close_trade(i, day, closing, fee)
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
    )
