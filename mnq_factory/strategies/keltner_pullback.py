"""Long-only Keltner pullback on 60m or 4h Globex bars.

The ATR stop uses the signal bar's ATR and the entry bar's open. A touch
emits a close-of-bar flat target: mnq_factory's backtest() fills stop
triggers at the next bar's open, not at the stop price.
"""

from collections.abc import Mapping

import pandas as pd

from ..data import session_dates
from ..strategy import Strategy, register_strategy


def _ema(values: pd.Series, window: int) -> pd.Series:
    return values.ewm(span=window, min_periods=window, adjust=False).mean()


def _atr(bars: pd.DataFrame, close: pd.Series, window: int) -> pd.Series:
    previous_close = close.shift()
    high, low = bars["high"].astype(float), bars["low"].astype(float)
    true_range = pd.concat(
        [high - low, (high - previous_close).abs(), (low - previous_close).abs()], axis=1
    ).max(axis=1)
    if len(true_range) < window:
        return pd.Series(float("nan"), index=bars.index)
    seed = true_range.iloc[:window].mean()
    true_range.iloc[:window - 1] = float("nan")
    true_range.iloc[window - 1] = seed
    return true_range.ewm(alpha=1 / window, adjust=False).mean()


@register_strategy
class KeltnerPullback(Strategy):
    name = "keltner_pullback"
    default_params = {
        "daily_ema": 100,
        "ema_window": 20,
        "atr_window": 20,
        "band_atr_mult": 2.0,
        "stop_atr_mult": 2.5,
        "max_hold_days": 10,
    }
    primary_params = tuple(default_params)

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "60m") not in ("60m", "4h"):
            raise ValueError("Keltner pullback requires 60m or 4h intraday bars with Globex sessions")
        sessions = session_dates(bars)
        close = bars["close"].astype(float)
        daily_close = close.groupby(sessions, sort=False).last()
        trend = daily_close > _ema(daily_close, int(params["daily_ema"]))
        prior_trend = trend.shift(fill_value=False).reindex(sessions)

        midpoint = _ema(close, int(params["ema_window"]))
        atr = _atr(bars, close, int(params["atr_window"]))
        enter = (close < midpoint - params["band_atr_mult"] * atr).to_numpy() & prior_trend.to_numpy()
        recover = (close > midpoint).to_numpy()
        session_number = pd.factorize(sessions, sort=False)[0]
        max_hold_days = int(params["max_hold_days"])

        targets = []
        pending_atr = stop_price = None
        for i, (opening, low) in enumerate(zip(bars["open"], bars["low"])):
            if pending_atr is not None:
                stop_price = opening - params["stop_atr_mult"] * pending_atr
                entry_session = session_number[i]
                pending_atr = None
            if stop_price is not None:
                # The entry session counts as day one; trigger on day ten's first bar.
                held_sessions = session_number[i] - entry_session + 1
                if recover[i] or low <= stop_price or held_sessions >= max_hold_days:
                    stop_price = None
            elif enter[i]:
                pending_atr = atr.iat[i]
            targets.append(int(stop_price is not None or pending_atr is not None))

        return pd.Series(targets, index=bars.index, dtype=int)
