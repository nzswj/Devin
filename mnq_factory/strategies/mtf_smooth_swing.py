from collections.abc import Mapping

import pandas as pd

from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .keltner_pullback import _atr, _ema


def _completed_htf_closes(bars: pd.DataFrame) -> pd.Series:
    close = bars["close"].astype(float)
    if bars.index.tz is None and "session" not in bars:
        return close.iloc[3::4]
    if bars.index.tz is None or bars.attrs.get("timeframe", "60m") != "60m":
        raise ValueError("intraday smooth swing requires timezone-aware 60m bars")
    et = bars.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    if not et.equals(et.floor("h")):
        raise ValueError("60m bars must start on the hour")
    session = (et + pd.Timedelta(hours=6)).normalize()
    hour = ((et - (session - pd.Timedelta(hours=6))) // pd.Timedelta(hours=1)).to_numpy()
    if ((hour >= 23) | (session.dayofweek >= 5)).any():
        raise ValueError("60m bars must belong to a Globex session")
    bucket = pd.MultiIndex.from_arrays([session, hour // 4])
    observed = close.groupby(bucket, sort=False).cumcount().to_numpy() + 1
    size = 4 - (hour >= 20)
    return close.iloc[((hour % 4) == size - 1) & (observed == size)]


@register_strategy
class MTFSmoothSwing(Strategy):
    """HTF trend with LTF EMA pullbacks; stop touches exit at the following open."""

    name = "mtf_smooth_swing"
    default_params = {
        "htf_ema": 20,
        "pullback_atr": 0.5,
        "init_stop_atr": 2.5,
        "allow_short": 0,
        "stage1_trigger_r": 1.0,
        "stage1_lock_r": 0.0,
        "stage2_trigger_r": 2.0,
        "stage2_lock_r": 1.0,
        "atr_trail_mult": 3.0,
        "atr_trail_activate_r": 1.5,
    }
    primary_params = ("htf_ema", "pullback_atr", "init_stop_atr")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        config = StagedStopConfig(
            stage1_trigger_r=params["stage1_trigger_r"],
            stage1_lock_r=params["stage1_lock_r"],
            stage2_trigger_r=params["stage2_trigger_r"],
            stage2_lock_r=params["stage2_lock_r"],
            atr_trail_mult=params["atr_trail_mult"],
            atr_trail_activate_r=params["atr_trail_activate_r"],
        )
        if bars.empty:
            return pd.Series(index=bars.index, dtype=int)
        htf_close = _completed_htf_closes(bars)
        trend = _ema(htf_close, int(params["htf_ema"]))
        slope = trend.diff()
        bull = (htf_close > trend) & (slope > 0)
        bear = (htf_close < trend) & (slope < 0) & (slope.shift() < 0)
        bull = bull.reindex(bars.index, method="ffill", fill_value=False)
        bear = bear.reindex(bars.index, method="ffill", fill_value=False)

        close = bars["close"].astype(float)
        midpoint = _ema(close, 10)
        atr = _atr(bars, close, 14)
        width = params["pullback_atr"] * atr
        long_entry = bull & (bars["low"] <= midpoint - width) & (close > close.shift())
        short_entry = bear & (bars["high"] >= midpoint + width) & (close < close.shift())

        stops = StagedStopManager(config)
        target = 0
        pending_risk = None
        targets = []
        for opening, high, low, price, volatility, up, down, buy, sell in zip(
            bars["open"], bars["high"], bars["low"], close, atr, bull, bear, long_entry, short_entry
        ):
            if pending_risk is not None:
                stops.open_position(target, opening, opening - target * pending_risk)
                pending_risk = None
            if stops.is_active:
                stopped = stops.on_bar(high, low, price, volatility).stopped
                if stopped or not (up if target == 1 else down):
                    target = 0
                    stops.reset()
            elif volatility > 0 and (buy or (params["allow_short"] and sell)):
                target = 1 if buy else -1
                pending_risk = params["init_stop_atr"] * volatility
            targets.append(target)
        return pd.Series(targets, index=bars.index, dtype=int)
