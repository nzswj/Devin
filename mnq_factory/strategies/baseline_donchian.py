from collections.abc import Mapping

import pandas as pd

from ..strategy import Strategy, register_strategy


@register_strategy
class BaselineDonchian(Strategy):
    name = "baseline_donchian"
    default_params = {"breakout": 20, "exit": 10, "ema": 50}
    primary_params = ("breakout", "exit", "ema")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        entry = int(params["breakout"])
        exit_window = int(params["exit"])
        ema_window = int(params["ema"])
        close = bars["close"].astype(float)
        ema = close.ewm(span=ema_window, min_periods=ema_window, adjust=False).mean()
        high = bars["high"].shift()
        low = bars["low"].shift()
        long_entry = (close > high.rolling(entry).max()) & (close > ema)
        short_entry = (close < low.rolling(entry).min()) & (close < ema)
        long_exit = close < low.rolling(exit_window).min()
        short_exit = close > high.rolling(exit_window).max()

        position = 0
        targets = []
        for enter_long, enter_short, exit_long, exit_short in zip(
            long_entry, short_entry, long_exit, short_exit
        ):
            if enter_long:
                position = 1
            elif enter_short:
                position = -1
            elif (position == 1 and exit_long) or (position == -1 and exit_short):
                position = 0
            targets.append(position)
        return pd.Series(targets, index=bars.index, dtype=int)
