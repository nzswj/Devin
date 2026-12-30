import numpy as np
import pandas as pd
import pytest

from mnq_factory.backtest import backtest_magnified
from mnq_factory.intraday import aggregate_minutes, dual_price_bars
from mnq_factory.metrics import calculate_metrics
from mnq_factory.stops import StagedStopConfig
from mnq_factory.strategy import Strategy


def minutes(n=20):
    index = pd.date_range("2024-01-02 14:30", periods=n, freq="min", tz="UTC")
    return pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=1,
                             session=pd.Timestamp("2024-01-02"), symbol="H4"), index=index)


@pytest.mark.parametrize("timeframe", ["5m", "15m", "30m"])
def test_magnifier_uses_first_observed_minute_after_closed_signal(timeframe):
    size = int(timeframe[:-1])
    raw = minutes(3 * size)
    at = raw.index
    raw = raw.drop(at[size])
    raw.loc[at[size + 1], ["open", "high", "close"]] = 102
    bars = aggregate_minutes(raw, timeframe)
    result = backtest_magnified(raw, bars, pd.Series([1, 0, -1], index=bars.index))
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date) == (at[size + 1], at[2 * size])
    assert trade.entry_price == 102
    assert result.daily_pnl.index.tolist() == [pd.Timestamp("2024-01-02")]
    assert result.daily_pnl.sum() == pytest.approx(trade.net_pnl)


@pytest.mark.parametrize(("touch", "exit_price"), [("both", 96.75), ("target", 104.0)])
def test_stop_priority_gap_fill_and_no_minute_reentry(touch, exit_price):
    raw = minutes()
    at = raw.index
    raw.loc[at[6], ["open", "high", "low", "close"]] = [97, 106, 96, 100] if touch == "both" else [106, 107, 103, 105]
    bars = aggregate_minutes(raw, "5m")
    stop = pd.Series(98, index=bars.index)
    target = pd.Series(104, index=raw.index)
    result = backtest_magnified(raw, bars, pd.Series([1, 0, 0, 0], index=bars.index),
                                stop_price=stop, target_price=target)
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date, trade.exit_price) == (at[5], at[6], exit_price)
    assert result.daily_pnl.sum() == pytest.approx(trade.net_pnl)


@pytest.mark.parametrize(("moves", "config", "atr_values", "expected"), [
    ([(103, 99, 101), (102, 99, 101)], StagedStopConfig(), None, 99.75),
    ([(103, 99, 101), (105, 101, 104), (104, 101, 103)], StagedStopConfig(), None, 101.75),
    ([(103, 99, 102), (103, 100, 102)], StagedStopConfig(atr_trail_mult=1), [1., 100., 100.], 101.75),
])
def test_staged_stop_tightens_only_for_next_minute(moves, config, atr_values, expected):
    raw = minutes(15)
    for offset, (high, low, close) in enumerate(moves, 5):
        raw.iloc[offset, raw.columns.get_indexer(["open", "high", "low", "close"])] = [
            max(low, 100 if offset == 5 else raw.close.iloc[offset - 1]), high, low, close,
        ]
    bars = aggregate_minutes(raw, "5m")
    atr = None if atr_values is None else pd.Series(atr_values, index=bars.index)
    result = backtest_magnified(raw, bars, pd.Series([1, 0, 0], index=bars.index),
                                staged_stop_config=config, atr=atr,
                                initial_stop_price=pd.Series(98., index=bars.index))
    trade, = result.trades.itertuples()
    assert trade.exit_date == raw.index[4 + len(moves)]
    assert trade.exit_price == expected


def test_roll_flattens_on_previous_raw_minute_and_adjusts_both_roll_gaps():
    raw = minutes()
    at = raw.index
    raw["source"] = "fixture"
    raw["instrument_id"] = np.repeat([1, 2, 3], [7, 5, 8])
    raw.loc[at[7]:at[11], ["open", "high", "low", "close"]] += 100
    raw.loc[at[12]:, ["open", "high", "low", "close"]] += 50
    adjusted, execution = dual_price_bars(raw)
    assert execution is raw
    pd.testing.assert_frame_equal(adjusted[["volume", "session", "symbol", "source", "instrument_id"]],
                                  raw[["volume", "session", "symbol", "source", "instrument_id"]])
    assert adjusted.open.tolist() == [150] * len(raw)
    assert adjusted.high.tolist() == [151] * len(raw)
    bars = aggregate_minutes(raw, "5m")
    result = backtest_magnified(raw, bars, pd.Series([1, 0, 0, 0, 0, 0], index=bars.index))
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date, trade.exit_price) == (at[5], at[6], 100)
    assert result.daily_pnl.sum() == pytest.approx(-2.24)


def test_scoring_supplies_adjusted_indicators_and_uses_raw_b():
    raw = minutes(20)
    raw.loc[raw.index[10]:, "symbol"] = "M4"
    raw.loc[raw.index[10]:, ["open", "high", "low", "close"]] += 100
    bars = aggregate_minutes(raw, "5m")

    class GapCheck(Strategy):
        name = "gap_check"
        default_params = {}
        primary_params = ()

        def generate_signals(self, data, params):
            assert data.open.tolist() == [200] * 4
            assert data.close.tolist() == [200] * 4
            return pd.Series([1, 0, 0, 0], index=data.index)

    metrics = calculate_metrics(bars, GapCheck(), bars_1m=raw)
    assert metrics["annual"][0]["capital_usd"] == 40.
    assert metrics["net_usd"] == pytest.approx(-2.24)


def test_flat_and_invalid_magnifier_inputs():
    raw = minutes(15)
    bars = aggregate_minutes(raw, "5m")
    signals = pd.Series(0, index=bars.index)
    flat = backtest_magnified(raw, bars, signals)
    assert flat.trades.empty and flat.daily_pnl.tolist() == [0.]
    with pytest.raises(ValueError, match="nonempty"):
        backtest_magnified(raw.iloc[:0], bars, signals)
    with pytest.raises(ValueError, match="aligned"):
        backtest_magnified(raw, bars, signals.iloc[:1])
    with pytest.raises(ValueError, match="execution minute"):
        backtest_magnified(raw.iloc[:10], bars, signals)
    with pytest.raises(ValueError, match="initial_stop_price"):
        backtest_magnified(raw, bars, signals, staged_stop_config=StagedStopConfig())
