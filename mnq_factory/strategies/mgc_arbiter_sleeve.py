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
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .mgc_trend_breakout import compute_atr, run_breakout_signals


def _run_pullback_signals(bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
    fast_ema = int(params["pullback_fast_ema"])
    trend_ema = int(params["trend_ema"])
    atr_window = int(params["atr_window"])
    stop_atr_mult = float(params["stop_atr_mult"])
    trail_atr_mult = float(params["trail_atr_mult"])
    ibs_max = float(params["pullback_ibs_max"])
    max_hold = int(params["pullback_max_hold"])

    if fast_ema < 1 or max_hold < 1:
        raise ValueError("pullback_fast_ema and pullback_max_hold must be positive integers")
    if not math.isfinite(ibs_max) or not 0 < ibs_max <= 1:
        raise ValueError("pullback_ibs_max must be in (0, 1]")

    close = bars["close"].astype(float)
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    opening = bars["open"].astype(float)

    atr = compute_atr(bars, atr_window)
    ef = close.ewm(span=fast_ema, min_periods=fast_ema, adjust=False).mean()
    es = close.ewm(span=trend_ema, min_periods=trend_ema, adjust=False).mean()
    bar_range = (high - low).replace(0.0, np.nan)
    ibs = (close - low) / bar_range
    long_entry = (close > es) & (close < ef) & (ibs < ibs_max)

    manager = StagedStopManager(
        StagedStopConfig(
            stage1_trigger_r=float(params["stage1_trigger_r"]),
            stage1_lock_r=float(params["stage1_lock_r"]),
            stage2_trigger_r=float(params["stage2_trigger_r"]),
            stage2_lock_r=float(params["stage2_lock_r"]),
            atr_trail_mult=trail_atr_mult,
            atr_trail_activate_r=float(params["stage1_trigger_r"]),
        )
    )

    position = 0
    pending_distance: float | None = None
    held = 0
    targets: list[int] = []
    for open_px, high_px, low_px, close_px, atr_val, enter_long, ef_val in zip(
        opening, high, low, close, atr, long_entry, ef
    ):
        if position:
            if pending_distance is not None:
                manager.open_position(position, open_px, open_px - position * pending_distance)
                pending_distance = None
                held = 0
            held += 1
            res = manager.on_bar(high_px, low_px, close_px, atr=atr_val)
            if res.stopped or close_px > ef_val or held >= max_hold:
                manager.reset()
                position = 0
        elif pd.notna(atr_val) and atr_val > 0 and enter_long:
            position = 1
            pending_distance = stop_atr_mult * atr_val
        targets.append(position)

    return pd.Series(targets, index=bars.index, dtype=int)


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

        breakout_sig = run_breakout_signals(bars, params)
        pullback_sig = _run_pullback_signals(bars, params)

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
        return arbiter.arbitrate(
            bars, {"breakout": breakout_sig, "pullback": pullback_sig}
        ).signals
