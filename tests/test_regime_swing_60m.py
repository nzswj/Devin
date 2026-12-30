import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import backtest
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies import RegimeSwing60m
from mnq_factory.strategy import get_strategy


def _make_60m_bars(days: int = 130, trend: float = 0.0015, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    price = 15000.0
    sessions = pd.bdate_range("2022-01-03", periods=days)
    for sess in sessions:
        for offset in range(-6, 17):  # 18:00 ET prev day through 16:00 ET
            ts = (sess + pd.Timedelta(hours=offset)).tz_localize("America/New_York").tz_convert("UTC")
            drift = trend * price / 23.0
            step = rng.normal(drift, price * 0.0012)
            o = price
            c = max(100.0, o + step)
            h = max(o, c) + abs(rng.normal(0.0, price * 0.0007))
            l = min(o, c) - abs(rng.normal(0.0, price * 0.0007))
            rows.append((ts, o, h, l, c, 1000.0, sess))
            price = c
    bars = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume", "session"])
    bars = bars.set_index("timestamp")
    bars.attrs["timeframe"] = "60m"
    return bars


def test_registered_and_primary_params():
    strat = get_strategy("regime_swing_60m")
    assert isinstance(strat, RegimeSwing60m)
    variants = parameter_variants(strat.default_params, strat.primary_params)
    assert len(variants) == 3**4 - 1


def test_input_validation():
    strat = RegimeSwing60m()
    bars = _make_60m_bars(days=5)
    bad_tf = bars.copy()
    bad_tf.attrs["timeframe"] = "4h"
    with pytest.raises(ValueError, match="60m"):
        strat.generate_signals(bad_tf, strat.default_params)

    no_sess = bars.drop(columns=["session"])
    with pytest.raises(ValueError, match="60m"):
        strat.generate_signals(no_sess, strat.default_params)

    with pytest.raises(ValueError, match="ema_window"):
        strat.generate_signals(bars, dict(strat.default_params, ema_window=1))

    with pytest.raises(ValueError, match="finite and positive"):
        strat.generate_signals(bars, dict(strat.default_params, stop_atr_mult=0.0))


def test_strict_causality_prefix_invariance():
    strat = RegimeSwing60m(blackout_calendar=RollBlackoutCalendar())
    bars = _make_60m_bars(days=125, trend=0.002, seed=42)
    full = strat.generate_signals(bars, strat.default_params)
    assert full.isin((-1, 0, 1)).all()
    # Check several cut points inside the active region (after 100-day warmup).
    for cut in (len(bars) - 200, len(bars) - 100, len(bars) - 23, len(bars) - 5):
        prefix = strat.generate_signals(bars.iloc[:cut], strat.default_params)
        # Note: the last bar of prefix cannot know if next session is blackout (no blackout here),
        # so every bar in prefix must match full[:cut] identically.
        pd.testing.assert_series_equal(prefix, full.iloc[:cut])


def test_roll_blackout_flattens_positions():
    bars = _make_60m_bars(days=130, trend=0.002, seed=42)
    base_strat = RegimeSwing60m(blackout_calendar=RollBlackoutCalendar())
    base_sig = base_strat.generate_signals(bars, base_strat.default_params)
    active_sessions = bars.loc[base_sig != 0, "session"].unique()
    assert len(active_sessions) > 0, "expected active trades on trending synthetic bars"

    blackout_day = pd.Timestamp(active_sessions[0]).date()
    cal_strat = RegimeSwing60m(blackout_calendar=RollBlackoutCalendar([blackout_day]))
    cal_sig = cal_strat.generate_signals(bars, cal_strat.default_params)
    assert (cal_sig.loc[bars["session"] == pd.Timestamp(blackout_day)] == 0).all()


def test_friday_close_flattens_open_positions():
    strat = RegimeSwing60m(blackout_calendar=RollBlackoutCalendar())
    bars = _make_60m_bars(days=140, trend=0.002, seed=11)
    sig = strat.generate_signals(bars, strat.default_params)
    et = bars.index.tz_convert("America/New_York")
    friday_close_bars = (et.dayofweek == 4) & (et.hour >= 15)
    assert (sig.loc[friday_close_bars] == 0).all()
    res = backtest(bars, sig)
    assert len(res.trades) > 0
