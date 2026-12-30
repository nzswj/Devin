"""Multi-engine 60m MNQ regime swing strategy using StagedStopManager and SingleSlotArbiter.

Combines three orthogonal 60m swing engines into a single-contract MNQ slot:
1. ``bo_long`` (priority 1): Bull-regime fresh Keltner upper-band expansion breakout.
2. ``bo_short`` (priority 2): Bear-regime fresh Keltner lower-band expansion breakdown.
3. ``pb_long`` (priority 3): Bull-regime EMA pullback-and-reclaim swing continuation.

All engines use ``StagedStopManager`` initialized at the actual next-bar open fill
(Stage 1 at +1.0R locks breakeven; Stage 2 at +2.0R locks +1.0R; ATR trailing stop
activates at +1.5R). Positions still in Stage 0 (unhedged initial risk) flatten at the
15:00 ET bar close so overnight risk is carried only on locked Stage 1+ winners, and
all positions flatten before the weekend (Friday 15:00 ET) and quarterly CME rolls.

Note on fill mechanics: ``mnq_factory.backtest`` executes close-of-bar target changes
at the next bar's open (no intrabar stop-order fill assumption).
"""

from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..data import session_dates
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy


def _ema(values: pd.Series, span: int) -> pd.Series:
    return values.ewm(span=span, min_periods=span, adjust=False).mean()


def _wilder_atr(bars: pd.DataFrame, window: int) -> pd.Series:
    close = bars["close"].astype(float)
    high = bars["high"].astype(float)
    low = bars["low"].astype(float)
    prev_close = close.shift()
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    if len(tr) < window:
        return pd.Series(float("nan"), index=bars.index)
    seeded = tr.copy()
    seeded.iloc[:window - 1] = float("nan")
    seeded.iloc[window - 1] = tr.iloc[:window].mean()
    return seeded.ewm(alpha=1 / window, adjust=False).mean()


def _run_staged_engine(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    et_hours: np.ndarray,
    et_dow: np.ndarray,
    enter_cond: np.ndarray,
    side: int,
    atr: np.ndarray,
    stop_atr_mult: float,
    stop_cfg: StagedStopConfig,
    max_hold_bars: int = 72,
) -> np.ndarray:
    mgr = StagedStopManager(stop_cfg)
    n = len(opens)
    targets = np.zeros(n, dtype=int)
    pending_risk: float | None = None
    held = 0
    for i in range(n):
        if pending_risk is not None:
            mgr.open_position(side, opens[i], opens[i] - side * pending_risk)
            pending_risk = None
            held = 0
        if mgr.is_active:
            held += 1
            cur_atr = float(atr[i]) if math.isfinite(atr[i]) and atr[i] > 0 else None
            res = mgr.on_bar(highs[i], lows[i], closes[i], atr=cur_atr)
            eod_flat = (et_hours[i] == 15 and res.stage == 0) or (
                et_dow[i] == 4 and et_hours[i] >= 15
            )
            if res.stopped or held >= max_hold_bars or eod_flat:
                mgr.reset()
                targets[i] = 0
            else:
                targets[i] = side
        elif enter_cond[i] and math.isfinite(atr[i]) and atr[i] > 0:
            pending_risk = stop_atr_mult * float(atr[i])
            targets[i] = side
    return targets


@register_strategy
class RegimeSwing60m(Strategy):
    """60m multi-engine regime swing strategy with staged stops and single-slot arbitration."""

    name = "regime_swing_60m"
    default_params = {
        "ema_window": 20,
        "band_atr_mult": 1.5,
        "stop_atr_mult": 2.0,
        "trail_atr_mult": 3.0,
    }
    primary_params = ("ema_window", "band_atr_mult", "stop_atr_mult", "trail_atr_mult")

    def __init__(self, blackout_calendar: RollBlackoutCalendar | None = None) -> None:
        self._blackout_calendar = blackout_calendar

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe", "60m") != "60m":
            raise ValueError("RegimeSwing60m requires 60m intraday bars with Globex sessions")

        ema_window = int(params["ema_window"])
        band_atr_mult = float(params["band_atr_mult"])
        stop_atr_mult = float(params["stop_atr_mult"])
        trail_atr_mult = float(params["trail_atr_mult"])
        if ema_window < 2:
            raise ValueError("ema_window must be >= 2")
        if any(not math.isfinite(v) or v <= 0 for v in (band_atr_mult, stop_atr_mult, trail_atr_mult)):
            raise ValueError("ATR multipliers must be finite and positive")

        sessions = session_dates(bars)
        daily_df = pd.DataFrame({
            "open": bars["open"].astype(float).groupby(sessions, sort=False).first(),
            "high": bars["high"].astype(float).groupby(sessions, sort=False).max(),
            "low": bars["low"].astype(float).groupby(sessions, sort=False).min(),
            "close": bars["close"].astype(float).groupby(sessions, sort=False).last(),
        })
        d_close = daily_df["close"]
        d_atr = _wilder_atr(daily_df, 14)

        # Strictly causal: shift daily regime features by 1 completed session.
        prev_c = d_close.shift(1).reindex(sessions).to_numpy()
        d_ema20 = _ema(d_close, 20).shift(1).reindex(sessions).to_numpy()
        d_ema50 = _ema(d_close, 50).shift(1).reindex(sessions).to_numpy()
        d_ema100 = _ema(d_close, 100).shift(1).reindex(sessions).to_numpy()
        d_atr_pct = (d_atr / d_close).shift(1).reindex(sessions).to_numpy()

        opens = bars["open"].to_numpy(dtype=float)
        highs = bars["high"].to_numpy(dtype=float)
        lows = bars["low"].to_numpy(dtype=float)
        closes = bars["close"].to_numpy(dtype=float)
        close_s = bars["close"].astype(float)
        high_s = bars["high"].astype(float)
        low_s = bars["low"].astype(float)

        atr60 = _wilder_atr(bars, ema_window)
        atr_arr = atr60.to_numpy(dtype=float)
        ema_fast = _ema(close_s, ema_window)
        ema_slow = _ema(close_s, max(ema_window + 1, int(round(ema_window * 2.5))))

        et_index = bars.index.tz_convert(EXCHANGE_TZ)
        et_hours = et_index.hour.to_numpy()
        et_dow = et_index.dayofweek.to_numpy()
        rth_entry = (et_hours >= 9) & (et_hours <= 14)

        bull_regime = (prev_c > d_ema50) & (d_ema20 > d_ema50) & (d_atr_pct < 0.025)
        bear_regime = (
            (prev_c < d_ema100) & (d_ema20 < d_ema50) & (d_ema50 < d_ema100) & (d_atr_pct < 0.040)
        )
        t60_long = (ema_fast > ema_slow).to_numpy()
        t60_short = (ema_fast < ema_slow).to_numpy()
        bar_not_blowoff = ((high_s - low_s) <= 2.5 * atr60).to_numpy()

        upper = ema_fast + band_atr_mult * atr60
        lower = ema_fast - band_atr_mult * atr60
        fresh_bo_long = (
            (close_s > upper) & (close_s.shift(1) <= upper.shift(1))
        ).to_numpy() & bar_not_blowoff
        fresh_bo_short = (
            (close_s < lower) & (close_s.shift(1) >= lower.shift(1))
        ).to_numpy() & bar_not_blowoff
        pullback_reclaim_long = (
            (low_s.shift(1) <= ema_fast.shift(1))
            & (close_s > ema_fast)
            & (close_s > high_s.shift(1))
        ).to_numpy() & bar_not_blowoff

        stop_cfg = StagedStopConfig(
            stage1_trigger_r=1.0,
            stage1_lock_r=0.0,
            stage2_trigger_r=2.0,
            stage2_lock_r=1.0,
            atr_trail_mult=trail_atr_mult,
            atr_trail_activate_r=1.5,
        )

        bo_long = _run_staged_engine(
            opens, highs, lows, closes, et_hours, et_dow,
            bull_regime & rth_entry & fresh_bo_long & t60_long,
            1, atr_arr, stop_atr_mult, stop_cfg,
        )
        bo_short = _run_staged_engine(
            opens, highs, lows, closes, et_hours, et_dow,
            bear_regime & rth_entry & fresh_bo_short & t60_short,
            -1, atr_arr, stop_atr_mult, stop_cfg,
        )
        pb_long = _run_staged_engine(
            opens, highs, lows, closes, et_hours, et_dow,
            bull_regime & rth_entry & pullback_reclaim_long & t60_long,
            1, atr_arr, stop_atr_mult, stop_cfg,
        )

        blackout = self._blackout_calendar
        if blackout is None:
            years = sessions.year
            blackout = RollBlackoutCalendar.quarterly_cme_equity_rolls(
                int(years.min()), int(years.max()), days_before=1, days_after=0
            )
        arbiter = SingleSlotArbiter(
            [
                EngineSpec("bo_long", priority=1, max_trades_per_day=1, group="swing"),
                EngineSpec("bo_short", priority=2, max_trades_per_day=1, group="swing"),
                EngineSpec("pb_long", priority=3, max_trades_per_day=1, group="swing"),
            ],
            ArbiterConfig(
                blackout_calendar=blackout,
                group_max_daily_losses={"swing": 1},
            ),
        )
        result = arbiter.arbitrate(
            bars,
            {
                "bo_long": pd.Series(bo_long, index=bars.index, dtype=int),
                "bo_short": pd.Series(bo_short, index=bars.index, dtype=int),
                "pb_long": pd.Series(pb_long, index=bars.index, dtype=int),
            },
        )
        return result.signals
