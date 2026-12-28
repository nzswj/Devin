from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..strategy import Strategy


def _wilder_average(values: pd.Series, length: int) -> pd.Series:
    valid = values.dropna()
    if len(valid) < length:
        return pd.Series(np.nan, index=values.index)
    seeded = valid.iloc[length - 1:].copy()
    seeded.iloc[0] = valid.iloc[:length].mean()
    return seeded.ewm(alpha=1 / length, adjust=False).mean().reindex(values.index)


def _true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    previous_close = close.shift()
    return pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1
    ).max(axis=1)


def _adx(high: pd.Series, low: pd.Series, true_range: pd.Series, length: int) -> pd.Series:
    up = high.diff()
    down = -low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0).iloc[1:]
    minus_dm = down.where((down > up) & (down > 0), 0.0).iloc[1:]
    atr = _wilder_average(true_range.iloc[1:], length)
    plus_di = 100 * _wilder_average(plus_dm, length) / atr.mask(atr == 0)
    minus_di = 100 * _wilder_average(minus_dm, length) / atr.mask(atr == 0)
    di_sum = plus_di + minus_di
    dx = 100 * (plus_di - minus_di).abs() / di_sum.mask(di_sum == 0)
    dx = dx.mask((atr == 0) | (di_sum == 0), 0.0)
    return _wilder_average(dx, length).reindex(high.index)


def _supertrend_direction(
    high: pd.Series, low: pd.Series, close: pd.Series, true_range: pd.Series, length: int, mult: float
) -> pd.Series:
    midpoint = (high + low) / 2
    width = mult * _wilder_average(true_range, length)
    upper_band = (midpoint + width).to_numpy()
    lower_band = (midpoint - width).to_numpy()
    closes = close.to_numpy()
    directions = np.zeros(len(close), dtype=int)
    if len(close) >= length:
        first = length - 1
        upper, lower = upper_band[first], lower_band[first]
        directions[first] = -1
        for i in range(length, len(close)):
            if upper_band[i] < upper or closes[i - 1] > upper:
                upper = upper_band[i]
            if lower_band[i] > lower or closes[i - 1] < lower:
                lower = lower_band[i]
            if directions[i - 1] == -1:
                directions[i] = 1 if closes[i] > upper else -1
            else:
                directions[i] = -1 if closes[i] < lower else 1
    return pd.Series(directions, index=close.index)


def _flip_targets(direction: pd.Series, adx: pd.Series) -> pd.Series:
    previous = direction.shift()
    bullish = (direction == 1) & (previous == -1)
    bearish = (direction == -1) & (previous == 1)
    targets = pd.Series(np.nan, index=direction.index)
    targets.loc[bullish | bearish] = 0
    targets.loc[bullish & (adx > 20)] = 1
    targets.loc[bearish & (adx > 25)] = -1
    return targets.ffill().fillna(0).astype(int)


class SuperTrendADX60m(Strategy):
    """60m close-of-bar targets with fixed asymmetric ADX entry gates."""

    name = "supertrend_adx_60m"
    default_params = {"length": 10, "mult": 3.0, "adx_length": 14}
    primary_params = ("length", "mult", "adx_length")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if bars.attrs.get("timeframe") != "60m":
            raise ValueError("SuperTrendADX60m requires 60m bars")
        length, mult, adx_length = (params[key] for key in self.primary_params)
        if type(length) is not int or type(adx_length) is not int or min(length, adx_length) < 1:
            raise ValueError("SuperTrend and ADX lengths must be positive integers")
        if not math.isfinite(mult) or mult <= 0:
            raise ValueError("SuperTrend multiplier must be finite and positive")
        high, low, close = (bars[key].astype(float) for key in ("high", "low", "close"))
        true_range = _true_range(high, low, close)
        direction = _supertrend_direction(high, low, close, true_range, length, mult)
        return _flip_targets(direction, _adx(high, low, true_range, adx_length))
