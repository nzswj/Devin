from datetime import date

import pandas as pd
import pytest

from mnq_factory.backtest import backtest
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies.daily_ibs_swing_15m import DailyIbsSwing15m, _daily_signals


@pytest.fixture
def bars():
    rows = [
        ("2023-03-08", "15:30", 100, 105, 95, 100),
        ("2023-03-09", "15:30", 100, 105, 95, 100),
        ("2023-03-10", "09:30", 120, 130, 110, 125),
        ("2023-03-10", "15:30", 115, 117, 110, 111),
        ("2023-03-10", "15:45", 112, 115, 100, 115),
        ("2023-03-13", "09:30", 116, 121, 115, 120),
        ("2023-03-13", "15:30", 121, 128, 120, 127),
        ("2023-03-13", "15:45", 127, 132, 126, 130),
    ]
    frame = pd.DataFrame(rows, columns=["session", "clock", "open", "high", "low", "close"])
    frame.index = pd.DatetimeIndex(frame["session"] + " " + frame.pop("clock")).tz_localize(
        "America/New_York",
    ).tz_convert("UTC")
    frame["session"] = pd.to_datetime(frame["session"])
    frame.attrs["timeframe"] = "15m"
    return frame


def targets(bars, strategy=None, **overrides):
    strategy = strategy or DailyIbsSwing15m(roll_dates=[])
    params = dict(strategy.default_params, trend_sma=2, atr_window=1, **overrides)
    return strategy.generate_signals(bars, params)


def test_daily_ibs_recovery_and_1545_fills_across_dst(bars):
    signals = targets(bars)
    assert list(signals) == [0, 0, 0, 1, 1, 1, 0, 0]
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade.entry_date == pd.Timestamp("2023-03-10 20:45Z")
    assert trade.exit_date == pd.Timestamp("2023-03-13 19:45Z")
    assert (trade.entry_price, trade.exit_price) == (112, 127)
    pd.testing.assert_series_equal(targets(bars.iloc[:6]), signals.iloc[:6])


def test_missing_1545_bar_does_not_change_the_entry_signal(bars):
    missing = bars.drop(bars.index[4])
    signals = targets(missing)
    assert signals.loc[bars.index[3]] == 1
    assert backtest(missing, signals).trades.iloc[0].entry_date == bars.index[5]


def test_staged_stop_is_initialized_from_the_actual_fill(bars):
    bars.loc[bars.index[4], "open"] = 114
    bars.loc[bars.index[4], "low"] = 83
    trade = backtest(bars, targets(bars, atr_stop=1.0)).trades.iloc[0]
    assert trade.entry_price == 114
    assert trade.exit_date == bars.index[5]


def test_time_stop_counts_sessions_from_fill(bars):
    bars.loc[bars.index[6], "close"] = 121
    assert list(targets(bars, max_hold=2)) == [0, 0, 0, 1, 1, 1, 0, 0]
    assert targets(bars, max_hold=4).iloc[6] == 1


@pytest.mark.parametrize("mode", ["symbol", "fixed"])
def test_roll_exit_fills_before_switch(bars, mode):
    extra = bars.iloc[[7]].copy()
    extra.index = pd.DatetimeIndex(["2023-03-14 19:45Z"])
    extra["session"] = pd.Timestamp("2023-03-14")
    frame = pd.concat([bars, extra])
    if mode == "symbol":
        frame["symbol"] = ["old"] * 8 + ["new"]
    strategy = DailyIbsSwing15m(roll_dates=[date(2023, 3, 14)])
    frame.loc[frame.index[6], "close"] = 121
    trade = backtest(frame, targets(frame, strategy)).trades.iloc[0]
    assert trade.exit_date == frame.index[6] < frame.index[8]
    assert trade.exit_price == 121


def test_early_close_blocks_entry_but_allows_recovery_exit(bars):
    entry_bars = bars.iloc[:5].copy()
    early_entry = entry_bars.copy()
    # Use the Friday after US Thanksgiving with an actual 12:45 ET bar.
    early_entry.index = pd.DatetimeIndex([
        "2023-11-21 20:30Z", "2023-11-22 20:30Z", "2023-11-24 14:30Z",
        "2023-11-24 17:30Z", "2023-11-24 17:45Z",
    ])
    early_entry["session"] = early_entry.index.tz_convert(None).normalize()
    assert not targets(early_entry).any()
    exit_bars = early_entry.iloc[[-2, -1]].copy()
    exit_bars[["open", "high", "low", "close"]] = [[120, 135, 118, 134], [135, 136, 134, 135]]
    frame = pd.concat([entry_bars, exit_bars])
    assert backtest(frame, targets(frame)).trades.iloc[0].exit_date == exit_bars.index[-1]


def test_empty_invalid_input_and_plateau(bars):
    assert targets(bars.iloc[:0]).empty
    with pytest.raises(ValueError, match="15m"):
        targets(bars.drop(columns="session"))
    with pytest.raises(ValueError, match="IBS thresholds"):
        targets(bars, ibs_entry=0.9)
    strategy = DailyIbsSwing15m()
    assert len(parameter_variants(strategy.default_params, strategy.primary_params)) == 8


def test_overnight_exit_at_next_rth_open(bars):
    morning = bars.iloc[[5]].copy()
    morning.index -= pd.Timedelta(minutes=15)
    full = pd.concat([bars, morning]).sort_index()
    trade = backtest(full, targets(full, overnight=1)).trades.iloc[0]
    assert trade.entry_date == pd.Timestamp("2023-03-10 20:45Z")
    assert trade.exit_date == pd.Timestamp("2023-03-13 13:30Z")
    missing = targets(bars, overnight=1)
    assert missing.loc[bars.index[3]] == 1
    assert missing.loc[bars.index[5]] == 0


@pytest.mark.parametrize("overnight", [0, 1])
@pytest.mark.parametrize("roll_dates", [None, [], [date(2023, 3, 14)]])
def test_every_prefix_matches_full_targets_through_entry_and_roll(bars, overnight, roll_dates):
    morning = bars.iloc[[5]].copy()
    morning.index -= pd.Timedelta(minutes=15)
    switch = bars.iloc[[-1]].copy()
    switch.index += pd.Timedelta(days=1)
    switch["session"] += pd.Timedelta(days=1)
    frame = pd.concat([bars, morning, switch]).sort_index()
    frame["symbol"] = ["old"] * (len(frame) - 1) + ["new"]
    strategy = DailyIbsSwing15m(roll_dates=roll_dates)
    full = targets(frame, strategy, overnight=overnight)
    assert full.loc[bars.index[3]] == 1
    for k in range(len(frame) + 1):
        pd.testing.assert_series_equal(targets(frame.iloc[:k], strategy, overnight=overnight), full.iloc[:k])


def test_two_sided_mirrors_long_with_prior_low_exit(bars):
    bars = bars.assign(open=220 - bars.open, high=220 - bars.low,
                       low=220 - bars.high, close=220 - bars.close)
    bars.loc[bars.index[6], ["low", "close"]] = [88, 89]
    signals = targets(bars, short_entry=0.60)
    assert list(signals) == [0, 0, 0, -1, -1, -1, 0, 0]
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade.side == -1
    assert trade.exit_date == bars.index[7]


def test_atr_filter_and_wilder_rsi2_seed(bars):
    assert not targets(bars, max_atr_pct=0.025).any()
    et = bars.index.tz_convert("America/New_York")
    minutes = et.hour * 60 + et.minute
    daily = _daily_signals(bars, pd.DatetimeIndex(bars["session"]), minutes,
                           15 * 60 + 30, {"rsi_entry": 25, "trend_sma": 2, "atr_window": 1})
    assert daily["rsi"].iloc[:2].isna().all()
    assert (daily["rsi"].iloc[2:] == 100).all()
    assert not targets(bars, rsi_entry=25, rsi_exit=70).any()
    with pytest.raises(ValueError, match="RSI thresholds"):
        targets(bars, rsi_entry=25)


def test_catastrophe_stop_does_not_ratchet_on_favorable_move(bars):
    bars.loc[bars.index[4], "high"] = 180
    bars.loc[bars.index[5], "low"] = 100
    normal = backtest(bars, targets(bars)).trades.iloc[0]
    catastrophe = backtest(bars, targets(bars, catastrophe_only=1)).trades.iloc[0]
    assert normal.exit_date == bars.index[6]
    assert catastrophe.exit_date == bars.index[7]
