"""MGC two-engine single-contract sleeve combining breakout and pullback via SingleSlotArbiter.

Engine 1 (priority 1): Trend-filtered Donchian breakout managed by StagedStopManager.
Engine 2 (priority 2): Trend-aligned IBS pullback continuation managed by StagedStopManager.
Arbitration: SingleSlotArbiter enforces non-preemptive single-contract ownership, per-engine
daily trade caps, group daily loss halts (using MGC contract costs), and optional COMEX
gold roll-window blackouts.
"""

from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import Costs
from ..contracts import MGC
from ..data import session_dates, validate_bars
from ..stops import StagedStopManager
from ..strategy import Strategy, register_strategy
from .mgc_trend_breakout import build_stop_config, compute_atr, compute_breakout_setups


class _BreakoutEngine:
    def __init__(
        self,
        bars: pd.DataFrame,
        atr: pd.Series,
        enter_long: pd.Series,
        enter_short: pd.Series,
        stop_atr_mult: float,
        params: Mapping[str, int | float],
    ) -> None:
        self._high = bars["high"].to_numpy(dtype=float)
        self._low = bars["low"].to_numpy(dtype=float)
        self._close = bars["close"].to_numpy(dtype=float)
        self._atr = atr.to_numpy(dtype=float)
        self._enter_long = enter_long.to_numpy(dtype=bool)
        self._enter_short = enter_short.to_numpy(dtype=bool)
        self._stop_atr_mult = stop_atr_mult
        self._manager = StagedStopManager(build_stop_config(params))

    def on_fill(self, index: int, side: int, open_price: float) -> None:
        distance = self._stop_atr_mult * float(self._atr[index - 1])
        self._manager.open_position(side, open_price, open_price - side * distance)

    def on_close(self, index: int) -> None:
        self._manager.reset()

    def on_bar(self, index: int, is_owner: bool, side: int) -> int:
        atr_val = float(self._atr[index])
        if is_owner:
            res = self._manager.on_bar(
                float(self._high[index]),
                float(self._low[index]),
                float(self._close[index]),
                atr=atr_val,
            )
            return 0 if res.stopped else side
        if math.isfinite(atr_val) and atr_val > 0 and (self._enter_long[index] or self._enter_short[index]):
            return 1 if self._enter_long[index] else -1
        return 0


class _PullbackEngine:
    def __init__(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> None:
        fast_ema = int(params["pullback_fast_ema"])
        trend_ema = int(params["trend_ema"])
        atr_window = int(params["atr_window"])
        stop_atr_mult = float(params["stop_atr_mult"])
        ibs_max = float(params["pullback_ibs_max"])
        max_hold = int(params["pullback_max_hold"])

        if fast_ema < 1 or max_hold < 1:
            raise ValueError("pullback_fast_ema and pullback_max_hold must be positive integers")
        if not math.isfinite(ibs_max) or not 0 < ibs_max <= 1:
            raise ValueError("pullback_ibs_max must be in (0, 1]")

        close = bars["close"].astype(float)
        high = bars["high"].astype(float)
        low = bars["low"].astype(float)

        atr = compute_atr(bars, atr_window)
        ef = close.ewm(span=fast_ema, min_periods=fast_ema, adjust=False).mean()
        es = close.ewm(span=trend_ema, min_periods=trend_ema, adjust=False).mean()
        bar_range = (high - low).replace(0.0, np.nan)
        ibs = (close - low) / bar_range
        long_entry = (close > es) & (close < ef) & (ibs < ibs_max)

        self._high = high.to_numpy(dtype=float)
        self._low = low.to_numpy(dtype=float)
        self._close = close.to_numpy(dtype=float)
        self._atr = atr.to_numpy(dtype=float)
        self._ef = ef.to_numpy(dtype=float)
        self._enter_long = long_entry.to_numpy(dtype=bool)
        self._stop_atr_mult = stop_atr_mult
        self._max_hold = max_hold
        self._held = 0
        self._manager = StagedStopManager(build_stop_config(params))

    def on_fill(self, index: int, side: int, open_price: float) -> None:
        distance = self._stop_atr_mult * float(self._atr[index - 1])
        self._manager.open_position(side, open_price, open_price - side * distance)
        self._held = 0

    def on_close(self, index: int) -> None:
        self._manager.reset()
        self._held = 0

    def on_bar(self, index: int, is_owner: bool, side: int) -> int:
        atr_val = float(self._atr[index])
        if is_owner:
            self._held += 1
            res = self._manager.on_bar(
                float(self._high[index]),
                float(self._low[index]),
                float(self._close[index]),
                atr=atr_val,
            )
            if res.stopped or float(self._close[index]) > float(self._ef[index]) or self._held >= self._max_hold:
                return 0
            return side
        if math.isfinite(atr_val) and atr_val > 0 and self._enter_long[index]:
            return 1
        return 0


@register_strategy
class MGCArbiterSleeve(Strategy):
    """Single-contract MGC breakout + pullback sleeve arbitrated by SingleSlotArbiter."""

    name = "mgc_arbiter_sleeve"
    default_params = {
        "breakout": 20,
        "trend_ema": 200,
        "atr_window": 14,
        "stop_atr_mult": 1.5,
        "trail_atr_mult": 2.5,
        "adx_min": 20,
        "max_atr_pct": 0.0,
        "allow_short": 0,
        "pullback_fast_ema": 20,
        "pullback_ibs_max": 0.30,
        "pullback_max_hold": 12,
        "max_daily_losses": 2,
        "use_roll_blackout": 1,
        "stage1_trigger_r": 1.0,
        "stage1_lock_r": 0.0,
        "stage2_trigger_r": 2.0,
        "stage2_lock_r": 1.0,
    }
    primary_params = ("breakout", "trend_ema", "stop_atr_mult", "trail_atr_mult")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        validate_bars(bars)
        use_blackout = params["use_roll_blackout"]
        if use_blackout not in (0, 1):
            raise ValueError("use_roll_blackout must be 0 or 1")
        max_daily_losses = int(params["max_daily_losses"])
        if max_daily_losses < 1:
            raise ValueError("max_daily_losses must be a positive integer")

        atr, long_entry, short_entry, stop_atr_mult = compute_breakout_setups(bars, params)
        breakout_engine = _BreakoutEngine(bars, atr, long_entry, short_entry, stop_atr_mult, params)
        pullback_engine = _PullbackEngine(bars, params)

        sessions = session_dates(bars)
        blackout = (
            RollBlackoutCalendar.comex_gold_rolls(int(sessions[0].year), int(sessions[-1].year))
            if use_blackout
            else None
        )
        arbiter = SingleSlotArbiter(
            engines=[
                EngineSpec("breakout", priority=1, max_trades_per_day=1, group="mgc"),
                EngineSpec("pullback", priority=2, max_trades_per_day=1, group="mgc"),
            ],
            config=ArbiterConfig(
                group_max_daily_losses={"mgc": max_daily_losses},
                blackout_calendar=blackout,
                flatten_on_blackout=True,
                costs=Costs.for_contract(MGC),
            ),
        )
        return arbiter.arbitrate_stateful(
            bars, {"breakout": breakout_engine, "pullback": pullback_engine}
        ).signals
