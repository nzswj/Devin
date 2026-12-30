from dataclasses import dataclass
import math


@dataclass(frozen=True)
class ContractSpec:
    symbol: str
    name: str
    multiplier: float
    tick_size: float
    default_commission_per_side: float
    default_slippage_ticks_per_side: float = 1.0
    capital_margin_fraction: float = 0.20

    def __post_init__(self) -> None:
        if not self.symbol or not self.name:
            raise ValueError("contract symbol and name must be nonempty")
        if (
            not math.isfinite(self.multiplier) or self.multiplier <= 0
            or not math.isfinite(self.tick_size) or self.tick_size <= 0
            or not math.isfinite(self.default_commission_per_side)
            or self.default_commission_per_side <= 0
            or not math.isfinite(self.default_slippage_ticks_per_side)
            or self.default_slippage_ticks_per_side < 1
            or not math.isfinite(self.capital_margin_fraction)
            or not 0 < self.capital_margin_fraction <= 1
        ):
            raise ValueError("contract specification values must be finite and in valid ranges")

    @property
    def tick_value(self) -> float:
        return self.tick_size * self.multiplier


MNQ = ContractSpec(
    symbol="MNQ",
    name="Micro E-mini Nasdaq-100",
    multiplier=2.0,
    tick_size=0.25,
    default_commission_per_side=0.62,
    default_slippage_ticks_per_side=1.0,
    capital_margin_fraction=0.20,
)

MGC = ContractSpec(
    symbol="MGC",
    name="Micro Gold",
    multiplier=10.0,
    tick_size=0.10,
    default_commission_per_side=0.85,
    default_slippage_ticks_per_side=1.0,
    capital_margin_fraction=0.20,
)

CONTRACTS: dict[str, ContractSpec] = {
    MNQ.symbol: MNQ,
    MGC.symbol: MGC,
}


def get_contract(symbol: str) -> ContractSpec:
    key = symbol.strip().upper()
    try:
        return CONTRACTS[key]
    except KeyError as exc:
        available = ", ".join(sorted(CONTRACTS))
        raise ValueError(f"unknown contract {symbol!r}; available: {available}") from exc
