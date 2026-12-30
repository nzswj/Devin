"""MGC trend-breakout strategy with StagedStopManager risk management.

Designed for COMEX Micro Gold (MGC) on 60m/4h intraday or 1d swing bars.
Entries require a close-of-bar Donchian breakout aligned with the trend EMA
and Wilder ADX confirmation; exits are managed by StagedStopManager with
fill-anchored initial stops, two-stage R locks, and an ATR trailing runner.
"""

from collections.abc import Mapping
import math

import pandas as pd

from ..data import validate_bars
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy


def _wilder_average(values: pd.Series, period: int) -> pd.Series:
    average = values.rolling(period).mean()
    seed = average.first_valid_index()
    if seed is None:
        return pd.Series(float("nan"), index=values.index)
    tail = values.loc[seed:].copy()
    tail.iloc[0] = average.loc[seed]
    return tail.ewm(alpha=1 / period, adjust=False).mean().reindex(values.index)


def compute_atr(bars: pd.DataFrame, period: int = 14) -> pd.Series:
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    close = bars["close"].astype(float)
    previous_close = close.shift()
    true_range = pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()],
        axis=1,
    ).max(axis=1)
    return _wilder_average(true_range, period)


def compute_adx(bars: pd.DataFrame, atr: pd.Series, period: int = 14) -> pd.Series:
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    up = high.diff()
    down = -low.diff()
    plus = _wilder_average(up.where((up > down) & (up > 0), 0.0).where(up.notna()), period)
    minus = _wilder_average(down.where((down > up) & (down > 0), 0.0).where(down.notna()), period)
    plus_di = plus / atr
    minus_di = minus / atr
    total_di = plus_di + minus_di
    dx = 100.0 * (plus_di - minus_di).abs() / total_di
    return _wilder_average(dx.mask((total_di == 0) | ((atr == 0) & plus.notna()), 0.0), period)


def _positive_int(params: Mapping[str, int | float], key: str) -> int:
    value = params[key]
    if isinstance(value, bool) or not math.isfinite(value) or value < 1 or int(value) != value:
        raise ValueError(f"{key} must be a positive integer")
    return int(value)


def _positive_float(params: Mapping[str, int | float], key: str) -> float:
    value = params[key]
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{key} must be finite and positive")
    return float(value)


def build_stop_config(params: Mapping[str, int | float]) -> StagedStopConfig:
    trail_atr_mult = _positive_float(params, "trail_atr_mult")
    return StagedStopConfig(
        stage1_trigger_r=float(params["stage1_trigger_r"]),
        stage1_lock_r=float(params["stage1_lock_r"]),
        stage2_trigger_r=float(params["stage2_trigger_r"]),
        stage2_lock_r=float(params["stage2_lock_r"]),
        atr_trail_mult=trail_atr_mult,
        atr_trail_activate_r=float(params["stage1_trigger_r"]),
    )


def compute_breakout_setups(
    bars: pd.DataFrame, params: Mapping[str, int | float]
) -> tuple[pd.Series, pd.Series, pd.Series, float]:
    breakout = _positive_int(params, "breakout")
    trend_ema = _positive_int(params, "trend_ema")
    atr_window = _positive_int(params, "atr_window")
    stop_atr_mult = _positive_float(params, "stop_atr_mult")
    _positive_float(params, "trail_atr_mult")
    adx_min = float(params["adx_min"])
    max_atr_pct = float(params["max_atr_pct"])
    allow_short = params["allow_short"]
    if not math.isfinite(adx_min) or adx_min < 0:
        raise ValueError("adx_min must be finite and nonnegative")
    if not math.isfinite(max_atr_pct) or max_atr_pct < 0:
        raise ValueError("max_atr_pct must be finite and nonnegative")
    if allow_short not in (0, 1):
        raise ValueError("allow_short must be 0 or 1")

    close = bars["close"].astype(float)
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)

    atr = compute_atr(bars, atr_window)
    ema = close.ewm(span=trend_ema, min_periods=trend_ema, adjust=False).mean()
    prior_high = high.shift().rolling(breakout).max()
    prior_low = low.shift().rolling(breakout).min()

    long_entry = (close > prior_high) & (close > ema)
    short_entry = (close < prior_low) & (close < ema) if allow_short else pd.Series(False, index=bars.index)
    if adx_min > 0:
        adx = compute_adx(bars, atr, atr_window)
        long_entry &= adx > adx_min
        short_entry &= adx > adx_min
    if max_atr_pct > 0:
        vol_ok = (atr / close) <= max_atr_pct
        long_entry &= vol_ok
        short_entry &= vol_ok

    return atr, long_entry, short_entry, stop_atr_mult


def run_breakout_signals(bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
    atr, long_entry, short_entry, stop_atr_mult = compute_breakout_setups(bars, params)
    close = bars["close"].astype(float)
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    opening = bars["open"].astype(float)

    manager = StagedStopManager(build_stop_config(params))

    position = 0
    pending_distance: float | None = None
    targets: list[int] = []
    for open_px, high_px, low_px, close_px, atr_val, enter_long, enter_short in zip(
        opening, high, low, close, atr, long_entry, short_entry
    ):
        if position:
            if pending_distance is not None:
                manager.open_position(position, open_px, open_px - position * pending_distance)
                pending_distance = None
            if manager.on_bar(high_px, low_px, close_px, atr=atr_val).stopped:
                position = 0
        elif pd.notna(atr_val) and atr_val > 0 and (enter_long or enter_short):
            position = 1 if enter_long else -1
            pending_distance = stop_atr_mult * atr_val
        targets.append(position)

    return pd.Series(targets, index=bars.index, dtype=int)


@register_strategy
class MGCTrendBreakout(Strategy):
    """MGC trend-filtered Donchian breakout managed by StagedStopManager."""

    name = "mgc_trend_breakout"
    default_params = {
        "breakout": 20,
        "trend_ema": 200,
        "atr_window": 14,
        "stop_atr_mult": 1.5,
        "trail_atr_mult": 2.5,
        "adx_min": 20,
        "max_atr_pct": 0.0,
        "allow_short": 0,
        "stage1_trigger_r": 1.0,
        "stage1_lock_r": 0.0,
        "stage2_trigger_r": 2.0,
        "stage2_lock_r": 1.0,
    }
    primary_params = ("breakout", "trend_ema", "stop_atr_mult", "trail_atr_mult")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        validate_bars(bars)
        return run_breakout_signals(bars, params)
