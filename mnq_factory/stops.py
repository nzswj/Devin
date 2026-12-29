from dataclasses import dataclass
import math


@dataclass(frozen=True)
class StagedStopConfig:
    stage1_trigger_r: float = 1.0
    stage1_lock_r: float = 0.0
    stage2_trigger_r: float = 2.0
    stage2_lock_r: float = 1.0
    atr_trail_mult: float | None = None
    atr_trail_activate_r: float = 0.0

    def __post_init__(self) -> None:
        values = (
            self.stage1_trigger_r, self.stage1_lock_r, self.stage2_trigger_r,
            self.stage2_lock_r, self.atr_trail_activate_r,
        )
        if not all(map(math.isfinite, values)):
            raise ValueError("R triggers, locks, and ATR activation must be finite")
        if not 0 < self.stage1_trigger_r <= self.stage2_trigger_r:
            raise ValueError("stage triggers must be positive and nondecreasing")
        if self.stage2_lock_r < self.stage1_lock_r:
            raise ValueError("stage locks must be nondecreasing")
        if self.atr_trail_mult is not None and (
            not math.isfinite(self.atr_trail_mult) or self.atr_trail_mult <= 0
        ):
            raise ValueError("ATR trail multiplier must be finite and positive")
        if self.atr_trail_activate_r < 0:
            raise ValueError("ATR trail activation must be nonnegative")


@dataclass(frozen=True)
class StopBarResult:
    stopped: bool
    stop_price_checked: float
    next_stop: float
    stage: int
    favorable_r: float


class StagedStopManager:
    """Manage one filled position; report stop touches, not execution prices."""

    def __init__(self, config: StagedStopConfig = StagedStopConfig()) -> None:
        self._config = config
        self.reset()

    def reset(self) -> None:
        self._is_active = False
        self._side: int = 0
        self._entry_price: float | None = None
        self._risk_points: float | None = None
        self._active_stop: float | None = None
        self._stage = 0
        self._favorable_extreme: float | None = None

    @property
    def is_active(self) -> bool:
        return self._is_active

    @property
    def side(self) -> int:
        return self._side

    @property
    def entry_price(self) -> float | None:
        return self._entry_price

    @property
    def risk_points(self) -> float | None:
        return self._risk_points

    @property
    def active_stop(self) -> float | None:
        return self._active_stop

    @property
    def stage(self) -> int:
        return self._stage

    @property
    def favorable_extreme(self) -> float | None:
        return self._favorable_extreme

    def open_position(self, side: int, entry_price: float, initial_stop: float) -> None:
        """Start at the actual fill, not the price of the signal bar."""
        if self._is_active:
            raise ValueError("reset or stop the active position before opening another")
        if side not in (-1, 1):
            raise ValueError("side must be -1 or 1")
        risk = side * (entry_price - initial_stop)
        if not all(map(math.isfinite, (entry_price, initial_stop, risk))) or risk <= 0:
            raise ValueError("initial stop must be finite and on the loss side of the fill")
        self._side = side
        self._entry_price = self._favorable_extreme = entry_price
        self._risk_points = risk
        self._active_stop = initial_stop
        self._stage = 0
        self._is_active = True

    def on_bar(
        self, high: float, low: float, close: float, atr: float | None = None,
    ) -> StopBarResult:
        """Check the standing stop first; only survivors can tighten for the next bar."""
        entry, risk, stop, extreme = (
            self._entry_price, self._risk_points, self._active_stop, self._favorable_extreme,
        )
        if not self._is_active or entry is None or risk is None or stop is None or extreme is None:
            raise ValueError("no active position to manage")
        if not all(map(math.isfinite, (high, low, close))) or not low <= close <= high:
            raise ValueError("bar prices must be finite with close between low and high")

        side = self._side
        breached = low <= stop if side == 1 else high >= stop
        if breached:
            self._is_active = False
            return StopBarResult(True, stop, stop, self._stage, side * (extreme - entry) / risk)

        tighten = max if side == 1 else min
        extreme = tighten(extreme, high if side == 1 else low)
        favorable_r = side * (extreme - entry) / risk
        config = self._config
        next_stop = stop
        if favorable_r >= config.stage2_trigger_r:
            self._stage = 2
            next_stop = tighten(next_stop, entry + side * config.stage2_lock_r * risk)
        elif favorable_r >= config.stage1_trigger_r:
            self._stage = 1
            next_stop = tighten(next_stop, entry + side * config.stage1_lock_r * risk)
        if (
            config.atr_trail_mult is not None
            and favorable_r >= config.atr_trail_activate_r
            and atr is not None and math.isfinite(atr) and atr > 0
        ):
            next_stop = tighten(next_stop, extreme - side * config.atr_trail_mult * atr)
        self._favorable_extreme = extreme
        self._active_stop = next_stop
        return StopBarResult(False, stop, next_stop, self._stage, favorable_r)
