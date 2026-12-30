import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import backtest
from mnq_factory.strategies import NoiseAreaBreakoutStrategy
from mnq_factory.strategy import get_strategy


def _bars(rows):
    frame = pd.DataFrame(rows, columns=["ts", "open", "close"])
    et = pd.DatetimeIndex(frame.pop("ts")).tz_localize("America/New_York")
    frame.index = et.tz_convert("UTC")
    frame["session"] = et.tz_localize(None).normalize()
    frame["low"] = frame[["open", "close"]].min(axis=1)
    frame["high"] = frame[["open", "close"]].max(axis=1)
    frame["volume"] = 1
    frame.attrs["timeframe"] = "5m"
    return frame


def test_noise_area_uses_only_prior_rth_days_and_exact_et_slots_across_dst():
    bars = _bars([
        ("2023-03-09 09:30", 100, 101),
        ("2023-03-09 09:35", 101, 102),
        ("2023-03-09 15:55", 102, 110),
        ("2023-03-10 09:30", 100, 103),
        ("2023-03-10 09:35", 103, 106),
        ("2023-03-10 15:55", 106, 120),
        ("2023-03-13 09:25", 150, 151),
        ("2023-03-13 09:30", 105, 110),
        ("2023-03-13 09:35", 110, 160),
        ("2023-03-14 09:30", 180, 250),
    ])
    strategy = get_strategy("noise_area_breakout")
    assert isinstance(strategy, NoiseAreaBreakoutStrategy)
    assert strategy.default_params["lookback_days"] == 14
    assert strategy.param_grid_keys() == ("k", "lookback_days")
    params = {"k": 1.5, "lookback_days": 2}
    stats = strategy.indicators(bars, params)
    assert stats["sigma"].iloc[:7].isna().all()
    assert stats["sigma"].iloc[7:9].tolist() == pytest.approx([0.02, 0.04])
    assert stats[["upper_ref", "lower_ref", "ub", "lb"]].iloc[8].tolist() == pytest.approx(
        [120, 105, 127.2, 98.7],
    )
    assert stats[["upper_ref", "lower_ref"]].iloc[-1].tolist() == [180, 160]
    prefix = strategy.indicators(bars.iloc[:8], params)
    pd.testing.assert_frame_equal(prefix, stats.iloc[:8])
    assert stats["vwap"].iloc[7] == pytest.approx((105 + 110 + 110) / 3)


def _entries():
    return _bars([
        ("2023-03-13 09:30", 100, 100),
        ("2023-03-13 09:35", 100, 100),
        ("2023-03-13 09:40", 100, 100),
        ("2023-03-13 09:45", 100, 100),
        ("2023-03-13 09:50", 100, 100),
        ("2023-03-13 15:55", 100, 100),
        ("2023-03-14 09:25", 140, 140),
        ("2023-03-14 09:30", 100, 110),
        ("2023-03-14 09:35", 110, 98),
        ("2023-03-14 09:40", 98, 90),
        ("2023-03-14 09:45", 90, 105),
        ("2023-03-14 09:50", 105, 89),
        ("2023-03-14 15:50", 89, 89),
        ("2023-03-14 15:55", 89, 89),
    ])


@pytest.mark.parametrize(("params", "targets"), [
    ({}, [1, 0, 0, 0, 0]),
    ({"max_entries_per_day": 2}, [1, 0, -1, 0, 0]),
    ({"one_per_direction": True}, [1, 0, -1, 0, 0]),
])
def test_entries_and_vwap_exits_obey_daily_limits(params, targets):
    actual = NoiseAreaBreakoutStrategy().generate_signals(
        _entries(), {"lookback_days": 1, "exit_mode": "vwap", **params},
    )
    assert actual.iloc[6:].tolist() == [0, *targets, 0, 0]
    assert not actual.iloc[:6].any()


@pytest.mark.parametrize("use_calendar", [False, True])
def test_roll_blackout_applies_to_entire_session(use_calendar):
    bars = _entries()
    calendar = None
    if use_calendar:
        calendar = RollBlackoutCalendar([pd.Timestamp("2023-03-14")])
    else:
        bars["symbol"] = np.where(np.arange(len(bars)) < 9, "MNQH3", "MNQM3")
    assert not NoiseAreaBreakoutStrategy(calendar).generate_signals(
        bars, {"lookback_days": 1},
    ).any()


@pytest.mark.parametrize("side", [1, -1])
def test_vwap_band_uses_tighter_of_band_and_vwap(side):
    bars = _bars([
        ("2023-03-13 09:30", 100, 105),
        ("2023-03-13 09:35", 105, 120),
        ("2023-03-13 15:55", 120, 100),
        ("2023-03-14 09:30", 100, 110),
        ("2023-03-14 09:35", 110, 112),
    ])
    if side == -1:
        bars[["open", "close", "high", "low"]] = 200 - bars[["open", "close", "low", "high"]].to_numpy()
    strategy = NoiseAreaBreakoutStrategy()
    params = {"lookback_days": 1}
    assert strategy.generate_signals(bars, {**params, "exit_mode": "vwap"}).iloc[-2:].tolist() == [side, side]
    assert strategy.generate_signals(bars, {**params, "exit_mode": "vwap_band"}).iloc[-2:].tolist() == [side, 0]


@pytest.mark.parametrize("side", [1, -1])
def test_staged_stop_starts_at_fill_and_tightens_only_for_next_bar(side):
    bars = _bars([
        ("2023-03-13 09:30", 100, 102),
        ("2023-03-13 09:35", 102, 102),
        ("2023-03-13 09:40", 102, 102),
        ("2023-03-13 15:55", 102, 100),
        ("2023-03-14 09:30", 100, 105),
        ("2023-03-14 09:35", 110, 115),
        ("2023-03-14 09:40", 113, 111),
        ("2023-03-14 09:45", 107, 107),
    ])
    if side == -1:
        bars[["open", "close", "high", "low"]] = 200 - bars[["open", "close", "low", "high"]].to_numpy()
    result = NoiseAreaBreakoutStrategy().generate_signals(
        bars, {"lookback_days": 1, "exit_mode": "staged_stop"},
    )
    assert result.iloc[-4:].tolist() == [side, side, 0, 0]
    trade = backtest(bars, result).trades.iloc[0]
    assert trade["entry_price"] == 100 + 10 * side
    assert trade["exit_price"] == 100 + 7 * side


@pytest.mark.parametrize(("day", "trigger", "flat", "next_bar"), [
    ("2023-11-22", "15:50", "15:55", "16:00"),
    ("2023-11-24", "12:50", "12:55", "13:00"),
])
def test_flat_target_fills_at_scheduled_open_and_blocks_late_entries(day, trigger, flat, next_bar):
    bars = _bars([
        ("2023-11-21 09:30", 100, 100),
        ("2023-11-21 15:55", 100, 100),
        (f"{day} 09:30", 100, 105),
        (f"{day} {trigger}", 105, 120),
        (f"{day} {flat}", 121, 125),
        (f"{day} {next_bar}", 130, 131),
    ])
    strategy = NoiseAreaBreakoutStrategy()
    params = {"lookback_days": 1, "exit_mode": "vwap"}
    signals = strategy.generate_signals(bars, params)
    assert signals.tolist() == [0, 0, 1, 0, 0, 0]
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade["exit_date"] == bars.index[-2]
    assert trade["exit_price"] == 121
    bars.iloc[2, bars.columns.get_loc("close")] = 100
    assert not strategy.generate_signals(bars, params).any()


def test_no_rth_bars_and_invalid_mode():
    bars = _bars([("2023-03-13 09:25", 100, 100)])
    strategy = NoiseAreaBreakoutStrategy()
    assert not strategy.generate_signals(bars, {}).any()
    with pytest.raises(ValueError, match="exit_mode"):
        strategy.generate_signals(bars, {"exit_mode": "unknown"})
