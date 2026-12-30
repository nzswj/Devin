from dataclasses import dataclass
import math

import pandas as pd

from .contracts import MNQ, ContractSpec
from .data import session_dates, validate_bars


MULTIPLIER = MNQ.multiplier
TICK_SIZE = MNQ.tick_size
TRADE_COLUMNS = [
    "entry_date", "exit_date", "side", "entry_price", "exit_price", "gross_pnl", "cost", "net_pnl"
]


@dataclass(frozen=True)
class Costs:
    commission_per_side: float = MNQ.default_commission_per_side
    slippage_ticks_per_side: float = MNQ.default_slippage_ticks_per_side
    contract: ContractSpec = MNQ

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.commission_per_side)
            or self.commission_per_side <= 0
            or not math.isfinite(self.slippage_ticks_per_side)
            or self.slippage_ticks_per_side < 1
        ):
            raise ValueError("costs require positive commission and at least one tick/side")

    @classmethod
    def for_contract(
        cls,
        contract: ContractSpec,
        commission_per_side: float | None = None,
        slippage_ticks_per_side: float | None = None,
    ) -> "Costs":
        return cls(
            commission_per_side=(
                contract.default_commission_per_side
                if commission_per_side is None else commission_per_side
            ),
            slippage_ticks_per_side=(
                contract.default_slippage_ticks_per_side
                if slippage_ticks_per_side is None else slippage_ticks_per_side
            ),
            contract=contract,
        )

    @property
    def per_side(self) -> float:
        return self.commission_per_side + self.slippage_ticks_per_side * self.contract.tick_value

    def doubled(self) -> "Costs":
        return Costs(2 * self.commission_per_side, 2 * self.slippage_ticks_per_side, self.contract)


@dataclass(frozen=True)
class BacktestResult:
    trades: pd.DataFrame
    daily_pnl: pd.Series


def backtest(
    bars: pd.DataFrame,
    signals: pd.Series,
    costs: Costs = Costs(),
    contract: ContractSpec | None = None,
) -> BacktestResult:
    """Fill prior-close targets at the next open; liquidate at the final close."""
    validate_bars(bars)
    if not isinstance(signals, pd.Series) or not signals.index.equals(bars.index):
        raise ValueError("strategy signals must be a Series aligned to the bars")
    if not signals.isin((-1, 0, 1)).all():
        raise ValueError("strategy signals must be -1, 0, or 1")
    if contract is not None and contract != costs.contract:
        raise ValueError("explicit contract must match costs.contract")

    spec = contract or costs.contract
    multiplier = spec.multiplier
    trades = []
    bar_pnl = []
    side = 0
    entry_date = entry_price = previous_close = None
    fee = costs.per_side

    def close_trade(day, price):
        gross = side * (price - entry_price) * multiplier
        trades.append((entry_date, day, side, entry_price, price, gross, 2 * fee, gross - 2 * fee))

    targets = signals.shift(fill_value=0).astype(int)
    for i, (day, opening, closing, target) in enumerate(
        zip(bars.index, bars["open"], bars["close"], targets)
    ):
        pnl = side * (opening - previous_close) * multiplier if side else 0.0
        if target != side:
            if side:
                close_trade(day, opening)
                pnl -= fee
            side = target
            if side:
                entry_date, entry_price = day, opening
                pnl -= fee
        pnl += side * (closing - opening) * multiplier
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
