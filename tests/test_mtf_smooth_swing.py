import numpy as np
import pandas as pd
import pytest

from mnq_factory.backtest import Costs, backtest
from mnq_factory.evaluate_mtf_smooth_swing import _summary
from mnq_factory.metrics import yearly_capital
from mnq_factory.stops import StagedStopManager
from mnq_factory.strategies import MTFSmoothSwing
from mnq_factory.strategies import mtf_smooth_swing
from mnq_factory.strategy import Strategy, get_strategy


def _bars(intraday):
    sessions = pd.bdate_range("2022-03-07", periods=8)
    if intraday:
        starts = sessions - pd.Timedelta(hours=6)
        index = pd.DatetimeIndex([
            start + pd.Timedelta(hours=hour) for start in starts for hour in range(23)
        ]).tz_localize("America/New_York").tz_convert("UTC")
    else:
        index = pd.bdate_range("2022-03-07", periods=184)
    n = np.arange(len(index))
    close = 100 + n * 0.3 + 2 * np.sin(n / 2)
    bars = pd.DataFrame({
        "open": close - 0.1, "high": close + 1.0, "low": close - 2.0, "close": close,
    }, index=index)
    if intraday:
        bars["session"] = sessions.repeat(23)
        bars.attrs["timeframe"] = "60m"
    return bars


def test_registered():
    strategy = get_strategy("mtf_smooth_swing")
    assert isinstance(strategy, Strategy)
    assert isinstance(strategy, MTFSmoothSwing)
    assert 3 <= len(strategy.primary_params) <= 4


@pytest.mark.parametrize("prior, expected_trades", [(0, 2), (1, 1), (-1, 1)])
def test_fold_preserves_fresh_entry_but_skips_inherited_trade(prior, expected_trades):
    bars = _bars(False).iloc[:7]
    direction = prior or 1
    signals = pd.Series([prior, direction, direction, 0, 1, 1, 0], index=bars.index)
    summary = _summary(bars, signals, yearly_capital(bars), Costs(), start=bars.index[1])
    assert summary["trades"] == expected_trades


@pytest.mark.parametrize("intraday", [False, True])
def test_strategy_and_htf_are_prefix_invariant(intraday):
    bars = _bars(intraday)
    strategy = MTFSmoothSwing()
    params = dict(strategy.default_params, htf_ema=3, pullback_atr=0.1)
    htf = mtf_smooth_swing._completed_htf_closes(bars)
    first_session = [3, 7, 11, 15, 19, 22] if intraday else [3, 7, 11, 15, 19, 23]
    assert htf.index[:6].equals(bars.index[first_session])
    signals = strategy.generate_signals(bars, params)
    assert signals.eq(1).any()
    for n in range(1, len(bars)):
        prefix = bars.iloc[:n]
        pd.testing.assert_series_equal(mtf_smooth_swing._completed_htf_closes(prefix),
                                       htf.loc[:prefix.index[-1]])
        pd.testing.assert_series_equal(strategy.generate_signals(prefix, params), signals.iloc[:n])
    simulation = backtest(bars, signals)
    assert len(simulation.trades) > 0
    assert simulation.trades.net_pnl.sum() == pytest.approx(simulation.daily_pnl.sum())
    assert len(simulation.daily_pnl) == (8 if intraday else len(bars))


def test_incomplete_intraday_bucket_is_not_used():
    bars = _bars(True).iloc[:8]
    htf = mtf_smooth_swing._completed_htf_closes(bars.drop(bars.index[1]))
    assert htf.index.equals(bars.index[[7]])


def test_empty_and_misaligned_bars():
    strategy = MTFSmoothSwing()
    bars = _bars(True)
    empty = bars.iloc[:0]
    pd.testing.assert_series_equal(strategy.generate_signals(empty, strategy.default_params),
                                   pd.Series(index=empty.index, dtype=int))
    bars.index += pd.Timedelta(minutes=30)
    with pytest.raises(ValueError, match="start on the hour"):
        strategy.generate_signals(bars, strategy.default_params)


@pytest.mark.parametrize("side", [1, -1])
def test_fill_anchor_locks_trail_and_next_open_stop_exit(monkeypatch, side):
    bars = _bars(False).iloc[:21].copy()
    prices = np.r_[np.arange(100.0, 115.0), 120.0, 130.0, 133.0, 135.0, 133.0, 132.0]
    bars[["open", "high", "low", "close"]] = np.column_stack([prices] * 4)
    bars.loc[bars.index[15], ["low", "high"]] = [110.0, 120.0]
    bars.loc[bars.index[16], ["low", "high"]] = [129.0, 132.0]
    if side == -1:
        bars[["open", "high", "low", "close"]] = 300 - bars[["open", "low", "high", "close"]].to_numpy()
    monkeypatch.setattr(mtf_smooth_swing, "_atr", lambda bars, close, window: pd.Series(1.0, index=bars.index))
    opened, updates = [], []

    class RecordingManager(StagedStopManager):
        def open_position(self, side, entry_price, initial_stop):
            opened.append((side, entry_price, initial_stop))
            super().open_position(side, entry_price, initial_stop)

        def on_bar(self, *args):
            result = super().on_bar(*args)
            updates.append(result)
            return result

    monkeypatch.setattr(mtf_smooth_swing, "StagedStopManager", RecordingManager)
    strategy = MTFSmoothSwing()
    params = dict(strategy.default_params, htf_ema=2, init_stop_atr=2, atr_trail_mult=1.5,
                  atr_trail_activate_r=2, allow_short=1)
    signals = strategy.generate_signals(bars, params)
    assert signals.iloc[15:].tolist() == [side, side, side, side, 0, 0]
    fill = bars["open"].iloc[16]
    assert opened == [(side, fill, fill - side * 2.0)]
    assert [update.stage for update in updates] == [1, 1, 2, 2]
    assert [update.next_stop for update in updates] == [
        fill, fill, fill + side * 3.5, fill + side * 3.5
    ]
    assert updates[-1].stopped
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade["entry_price"] == fill
    assert trade["exit_price"] == bars["open"].iloc[20]
    assert trade["exit_date"] == bars.index[20]
    if side == -1:
        assert strategy.generate_signals(bars, dict(params, allow_short=0)).eq(0).all()
