import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import backtest
from mnq_factory.calibrate_pure_gi import append_wide_stops, discovery_grid
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies.pure_gi_opening import PureGIOpeningStrategy


def opening_bars():
    days = pd.bdate_range("2023-01-03", periods=16)
    stamps = ["09:30", "09:35", "09:40", "12:50", "12:55"]
    index = pd.to_datetime([f"{day.date()} {stamp}" for day in days for stamp in stamps])
    bars = pd.DataFrame({
        "open": 100.0, "high": 110.0, "low": 90.0, "close": 100.0,
        "session": days.repeat(len(stamps)), "symbol": "MNQH3",
    }, index=index.tz_localize("America/New_York"))
    bars.attrs["timeframe"] = "5m"
    bars.loc[bars.index[69], "close"] = 108.0
    bars.loc[bars.index[70:75], ["open", "high", "low", "close"]] = [
        [103, 104, 102, 103], [101, 103.5, 100.5, 102],
        [102, 103, 100.75, 102], [102, 103, 101.5, 102], [104, 105, 103, 104],
    ]
    bars.loc[bars.index[75], "open"] = 104.0
    return bars, days[14]


def test_arbiter_winner_gets_staged_stop_at_actual_fill_and_loser_never_enters():
    bars, date = opening_bars()
    strategy = PureGIOpeningStrategy()
    params = dict(strategy.default_params, ibs_short=1)
    signals = strategy.generate_signals(bars, params)
    # At the open G asks to go long and the prior IBS of 0.9 makes I ask to short.
    assert signals[bars["session"].eq(date)].tolist() == [1, 1, 0, 0, 0]
    trade, = backtest(bars, signals).trades.itertuples(index=False)
    assert (trade.side, trade.entry_date, trade.exit_date) == (1, bars.index[71], bars.index[73])
    assert (trade.entry_price, trade.exit_price) == (101, 102)
    ibs_only = strategy.generate_signals(bars, dict(params, gap_min=0.40))
    assert ibs_only.iloc[70] == -1


@pytest.mark.parametrize("last_two", [("12:50", "12:55"), ("15:50", "15:55")])
def test_unstopped_trade_flattens_at_last_open_of_same_session(last_two):
    bars, date = opening_bars()
    bars.loc[bars.index[72], "low"] = 101.25
    index = bars.index.tolist()
    index[73:75] = [pd.Timestamp(f"{date.date()} {stamp}", tz=bars.index.tz) for stamp in last_two]
    bars.index = pd.DatetimeIndex(index)
    strategy = PureGIOpeningStrategy()
    signals = strategy.generate_signals(bars, strategy.default_params)
    assert signals.iloc[70:76].tolist() == [1, 1, 1, 0, 0, 0]
    trade, = backtest(bars, signals).trades.itertuples(index=False)
    assert trade.exit_date == bars.index[74]
    assert trade.exit_price == 104


@pytest.mark.parametrize("detected", [False, True])
def test_declared_and_detected_rolls_block_both_engines(detected):
    bars, date = opening_bars()
    if detected:
        bars.loc[bars["session"].ge(date), "symbol"] = "MNQM3"
    strategy = PureGIOpeningStrategy(None if detected else RollBlackoutCalendar([date]))
    signals = strategy.generate_signals(bars, dict(strategy.default_params, ibs_short=1))
    assert signals.iloc[70:75].eq(0).all()


def test_signals_do_not_use_future_prices_and_no_atr_means_no_trade():
    bars, _ = opening_bars()
    strategy = PureGIOpeningStrategy()
    params = strategy.default_params
    signals = strategy.generate_signals(bars, params)
    future = bars.copy()
    future.iloc[71:, :4] *= 2
    changed = strategy.generate_signals(future, params)
    pd.testing.assert_series_equal(signals.iloc[:71], changed.iloc[:71])
    warmup = bars.iloc[:70]
    assert strategy.generate_signals(warmup, params).eq(0).all()
    with pytest.raises(ValueError, match="thresholds"):
        strategy.generate_signals(bars, dict(params, ibs_threshold=0.6))


def test_discovery_reserves_budget_for_entire_two_axis_neighborhood():
    centers = discovery_grid()
    for anchor in centers:
        neighbors = parameter_variants(anchor, PureGIOpeningStrategy.primary_params)
        assert len(neighbors) == 8
        configs = {tuple(params.items()) for params in centers + neighbors}
        assert len(configs) == len(centers) + len(neighbors) == 16


def test_gap_continuation_enters_long_only_for_positive_gap():
    bars, _ = opening_bars()
    strategy = PureGIOpeningStrategy()
    params = dict(strategy.default_params, gap_continuation=1)
    assert strategy.generate_signals(bars, params).iloc[70] == 0
    bars.loc[bars.index[70], ["open", "high"]] = [114, 115]
    assert strategy.generate_signals(bars, params).iloc[70] == 1
    assert strategy.generate_signals(bars, strategy.default_params).iloc[70] == 0
    assert strategy.generate_signals(bars, dict(strategy.default_params, gap_short=1)).iloc[70] == -1
    with pytest.raises(ValueError, match="direction flags"):
        strategy.generate_signals(bars, dict(params, gap_short=1))


def test_trail_activation_is_independent_of_breakeven_and_stage_two():
    bars, _ = opening_bars()
    bars.loc[bars.index[71], "high"] = 104.5
    bars.loc[bars.index[72], ["open", "low", "close"]] = [102.75, 102.5, 103]
    strategy = PureGIOpeningStrategy()
    params = dict(strategy.default_params, trail_r=0.75)
    assert strategy.generate_signals(bars, params).iloc[70:74].tolist() == [1, 1, 1, 0]
    assert strategy.generate_signals(bars, dict(params, trail_activate_r=1.5)).iloc[70:74].tolist() == [1, 1, 0, 0]


@pytest.mark.parametrize("count", [0, 20])
def test_wide_stop_append_rejects_wrong_trial_count_before_loading(tmp_path, count):
    report = {"N": count, "trials": [{"trial": n} for n in range(1, count + 1)]}
    with pytest.raises(ValueError, match="original trials"):
        append_wide_stops(tmp_path, report)
