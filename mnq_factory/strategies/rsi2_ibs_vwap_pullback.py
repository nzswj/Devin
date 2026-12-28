"""Long-only RSI(2) / IBS pullback below an anchored VWAP, inside an uptrend.

Rsi2IbsVwapPullback is for 60m bars (EMA 200, VWAP anchored at the Globex session);
Rsi2IbsVwapPullbackDaily is for daily bars (EMA 100, VWAP anchored at the week).

Targets fill at the next open, so the hard stop is triggered by the bar's low but
filled at the following bar's open, not at the stop price.
"""
from collections.abc import Mapping

import numpy as np
import pandas as pd

from ..data import session_dates
from ..intraday import EXCHANGE_TZ
from ..strategy import Strategy, register_strategy


def _wilder(values: pd.Series, window: int) -> pd.Series:
    return values.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()


@register_strategy
class Rsi2IbsVwapPullback(Strategy):
    name = "rsi2_ibs_vwap_pullback"
    default_params = {
        "trend_ema": 200, "rsi_entry": 10.0, "ibs_entry": 0.20, "rsi_exit": 70.0,
        "atr_stop": 2.0, "max_hold": 5, "rsi_period": 2, "atr_period": 14,
    }
    # Plateau grid: every ±20% combination of these (3^6 - 1 = 728 trials added to N).
    primary_params = ("trend_ema", "rsi_entry", "ibs_entry", "rsi_exit", "atr_stop", "max_hold")
    intraday = True

    def indicators(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.DataFrame:
        high, low, close, volume = (bars[c].astype(float) for c in ("high", "low", "close", "volume"))
        span = int(params["trend_ema"])
        change = close.diff()
        gain = _wilder(change.clip(lower=0), int(params["rsi_period"]))
        loss = _wilder(-change.clip(upper=0), int(params["rsi_period"]))
        previous = close.shift()
        true_range = pd.concat(
            [high - low, (high - previous).abs(), (low - previous).abs()], axis=1
        ).max(axis=1)
        sessions = session_dates(bars)
        anchor = sessions if self.intraday else sessions.to_period("W")
        traded = ((high + low + close) / 3 * volume).groupby(anchor).cumsum()
        return pd.DataFrame({
            "ema": close.ewm(span=span, min_periods=span, adjust=False).mean(),
            "rsi": 100 * gain / (gain + loss),
            "ibs": (close - low) / (high - low).where(high > low),
            "vwap": traded / volume.groupby(anchor).cumsum().where(lambda total: total > 0),
            "atr": _wilder(true_range, int(params["atr_period"])),
        }, index=bars.index)

    def _closes_session(self, bars: pd.DataFrame) -> np.ndarray:
        """Whether each bar is scheduled to be its session's last, known from its own timestamp."""
        if not self.intraday:
            return np.ones(len(bars), dtype=bool)
        session_end = (session_dates(bars) + pd.Timedelta(hours=17)).tz_localize(EXCHANGE_TZ)
        return np.asarray(bars.index + pd.Timedelta(hours=1) >= session_end)

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if ("session" in bars) != self.intraday:
            raise ValueError(f"{self.name} requires {'intraday' if self.intraday else 'daily'} bars")
        if self.intraday and bars.attrs.get("timeframe") != "60m":
            raise ValueError(f"{self.name} requires 60m bars")
        data = self.indicators(bars, params)
        close = bars["close"].astype(float)
        high = bars["high"].astype(float)
        entry = (
            (close > data["ema"])
            & ((data["rsi"] < params["rsi_entry"]) | (data["ibs"] < params["ibs_entry"]))
            & (close < data["vwap"])
            & data["atr"].notna()
        ).to_numpy(dtype=bool)
        signal_exit = ((data["rsi"] > params["rsi_exit"]) | (close > high.shift())).to_numpy(dtype=bool)

        opens = bars["open"].to_numpy(dtype=float)
        lows = bars["low"].to_numpy(dtype=float)
        atr = data["atr"].to_numpy(dtype=float)
        day = pd.factorize(session_dates(bars))[0]
        closes_session = self._closes_session(bars)
        max_hold = int(params["max_hold"])

        targets = np.zeros(len(bars), dtype=int)
        filled = None
        for i in range(len(bars)):
            if filled is None:
                if entry[i]:
                    targets[i], filled = 1, i + 1
                continue
            stop = opens[filled] - params["atr_stop"] * atr[filled - 1]
            held = day[i] - day[filled] + 1
            expired = held > max_hold or (held == max_hold and closes_session[i])
            if signal_exit[i] or lows[i] <= stop or expired:
                filled = None
            else:
                targets[i] = 1
        return pd.Series(targets, index=bars.index)


@register_strategy
class Rsi2IbsVwapPullbackDaily(Rsi2IbsVwapPullback):
    name = "rsi2_ibs_vwap_pullback_daily"
    default_params = {**Rsi2IbsVwapPullback.default_params, "trend_ema": 100}
    intraday = False
