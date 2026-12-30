from dataclasses import dataclass
import math

import pandas as pd

from .data import session_dates, validate_bars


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


def backtest(
    bars: pd.DataFrame, signals: pd.Series, costs: Costs = Costs(), *, stop_fills: pd.Series | None = None,
) -> BacktestResult:
    """Fill prior-close targets at the next open, with optional resting stop executions."""
    validate_bars(bars)
    if not isinstance(signals, pd.Series) or not signals.index.equals(bars.index):
        raise ValueError("strategy signals must be a Series aligned to the bars")
    if not signals.isin((-1, 0, 1)).all():
        raise ValueError("strategy signals must be -1, 0, or 1")
    if stop_fills is not None and (
        not stop_fills.index.equals(bars.index)
        or ((stop_fills < bars["low"]) | (stop_fills > bars["high"])).any()
        or (stop_fills.notna() & signals.ne(0)).any()
    ):
        raise ValueError("stop fills must align with the bars, be inside their ranges, and leave a flat target")

    trades = []
    bar_pnl = []
    side = 0
    entry_date = entry_price = previous_close = None
    fee = costs.per_side

    def close_trade(day, price):
        gross = side * (price - entry_price) * MULTIPLIER
        trades.append((entry_date, day, side, entry_price, price, gross, 2 * fee, gross - 2 * fee))

    targets = signals.shift(fill_value=0).astype(int)
    stop_prices = stop_fills.to_numpy() if stop_fills is not None else (None,) * len(bars)
    for i, (day, opening, closing, target, stopped_at) in enumerate(
        zip(bars.index, bars["open"], bars["close"], targets, stop_prices)
    ):
        pnl = side * (opening - previous_close) * MULTIPLIER if side else 0.0
        if target != side:
            if side:
                close_trade(day, opening)
                pnl -= fee
            side = target
            if side:
                entry_date, entry_price = day, opening
                pnl -= fee
        if pd.notna(stopped_at):
            if not side:
                raise ValueError("stop fill requires an open position")
            close_trade(day, stopped_at)
            pnl += side * (stopped_at - opening) * MULTIPLIER - fee
            side = 0
        pnl += side * (closing - opening) * MULTIPLIER
        if i == len(bars) - 1 and side:
            close_trade(day, closing)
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
