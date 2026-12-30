from dataclasses import dataclass
import math

import numpy as np
import pandas as pd

from .data import contract_switches, session_dates, validate_bars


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
    if not isinstance(signals, pd.Series) or not signals.index.equals(bars.index):
        raise ValueError("strategy signals must be a Series aligned to the bars")
    if not signals.isin((-1, 0, 1)).all():
        raise ValueError("strategy signals must be -1, 0, or 1")

    trades = []
    bar_pnl = []
    side = 0
    entry_date = entry_price = previous_close = None
    fee = costs.per_side
    slippage = costs.slippage_ticks_per_side * TICK_SIZE
    switches = contract_switches(bars)
    stops = _resting_prices(stop_price, bars.index, "stop_price")
    limits = _resting_prices(target_price, bars.index, "target_price")

    def close_trade(day, price, exit_fee):
        gross = side * (price - entry_price) * MULTIPLIER
        cost = fee + exit_fee
        trades.append((entry_date, day, side, entry_price, price, gross, cost, gross - cost))

    targets = signals.shift(fill_value=0).astype(int)
    roll = switches.to_numpy(dtype=bool) if switches is not None else np.zeros(len(bars), dtype=bool)
    for i, (day, opening, high, low, closing, target, stop, limit) in enumerate(
        zip(bars.index, bars["open"], bars["high"], bars["low"], bars["close"], targets, stops, limits)
    ):
        if side and roll[i]:
            close_trade(bars.index[i - 1], previous_close, fee)
            bar_pnl[-1] -= fee
            side = 0
        pnl = side * (opening - previous_close) * MULTIPLIER if side else 0.0
        if target != side:
            if side:
                close_trade(day, opening, fee)
                pnl -= fee
            side = target
            if side:
                entry_date, entry_price = day, opening
                pnl -= fee
        if side:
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
                close_trade(day, fill, exit_fee)
                pnl -= exit_fee
                side = 0
        if i == len(bars) - 1 and side:
            close_trade(day, closing, fee)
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
