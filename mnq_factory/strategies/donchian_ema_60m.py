from collections.abc import Mapping

import pandas as pd

from ..strategy import Strategy


_WILDER_PERIOD = 14


def _wilder(values: pd.Series) -> pd.Series:
    average = values.rolling(_WILDER_PERIOD).mean()
    seed = average.first_valid_index()
    if seed is None:
        return pd.Series(float("nan"), index=values.index)
    tail = values.loc[seed:].copy()
    tail.iloc[0] = average.loc[seed]
    return tail.ewm(alpha=1 / _WILDER_PERIOD, adjust=False).mean().reindex(values.index)


def _adx(high: pd.Series, low: pd.Series, atr: pd.Series) -> pd.Series:
    up = high.diff()
    down = -low.diff()
    plus = _wilder(up.where((up > down) & (up > 0), 0.0).where(up.notna()))
    minus = _wilder(down.where((down > up) & (down > 0), 0.0).where(down.notna()))
    plus_di = plus / atr
    minus_di = minus / atr
    total_di = plus_di + minus_di
    dx = 100 * (plus_di - minus_di).abs() / total_di
    return _wilder(dx.mask((total_di == 0) | ((atr == 0) & plus.notna()), 0.0))


class DonchianEMA60m(Strategy):
    """Hourly Globex + RTH targets; stop breaches exit at the next open.

    Run with --strategy-spec mnq_factory.strategies.donchian_ema_60m:DonchianEMA60m
    --timeframe 60m. The factory fills only at bar opens, not at a stop price.
    Set adx_short_min to 25 for the optional strict short-entry filter.
    """

    name = "donchian_ema_60m"
    default_params = {
        "breakout": 20, "exit": 10, "ema_fast": 50, "ema_slow": 200,
        "stop_atr_multiple": 2.0, "adx_short_min": 0,
    }
    primary_params = ("breakout", "exit", "ema_fast", "ema_slow", "stop_atr_multiple")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if bars.attrs.get("timeframe") != "60m":
            raise ValueError("donchian_ema_60m requires 60m bars")

        entry = int(params["breakout"])
        exit_window = int(params["exit"])
        fast = int(params["ema_fast"])
        slow = int(params["ema_slow"])
        stop_multiple = params["stop_atr_multiple"]
        adx_min = params["adx_short_min"]
        close = bars["close"].astype(float)
        high, low = bars["high"].astype(float), bars["low"].astype(float)
        previous_close = close.shift()
        true_range = pd.concat(
            [high - low, (high - previous_close).abs(), (low - previous_close).abs()],
            axis=1,
        ).max(axis=1)
        atr = _wilder(true_range)
        fast_ema = close.ewm(span=fast, min_periods=fast, adjust=False).mean()
        slow_ema = close.ewm(span=slow, min_periods=slow, adjust=False).mean()
        prior_high, prior_low = high.shift(), low.shift()
        long_entry = (close > prior_high.rolling(entry).max()) & (fast_ema > slow_ema)
        short_entry = (close < prior_low.rolling(entry).min()) & (fast_ema < slow_ema)
        if adx_min:
            short_entry &= _adx(high, low, atr) > adx_min
        long_exit = close < prior_low.rolling(exit_window).min()
        short_exit = close > prior_high.rolling(exit_window).max()

        position = 0
        pending_distance = None
        stop = None
        targets = []
        for opening, highest, lowest, enter_long, enter_short, exit_long, exit_short, volatility in zip(
            bars["open"], high, low, long_entry, short_entry, long_exit, short_exit, atr
        ):
            if position:
                if pending_distance is not None:
                    stop = opening - position * pending_distance
                    pending_distance = None
                should_exit = (
                    (exit_long or lowest <= stop) if position == 1 else (exit_short or highest >= stop)
                )
                if should_exit:
                    position = 0
                    stop = None
            elif pd.notna(volatility) and (enter_long or enter_short):
                position = 1 if enter_long else -1
                pending_distance = stop_multiple * volatility
            targets.append(position)
        return pd.Series(targets, index=bars.index, dtype=int)
