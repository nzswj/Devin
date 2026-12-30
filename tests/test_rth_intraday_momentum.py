import numpy as np
import pandas as pd
import pytest

from mnq_factory.backtest import backtest
from mnq_factory.strategies.rth_intraday_momentum import RthIntradayMomentum, short_sessions


STRATEGY = RthIntradayMomentum()
PARAMS = {**STRATEGY.default_params, "lookback": 2, "atr_period": 2}
DAYS = pd.bdate_range("2022-01-03", periods=3)


def session(day, closes=None, lows=None):
    """A flat warm-up session, or one whose closes and lows are overridden by ET clock."""
    clocks = pd.date_range(f"{day:%Y-%m-%d} 09:30", periods=26, freq="15min", tz="America/New_York")
    rows, previous = [], 100.0
    for stamp in clocks:
        clock = stamp.strftime("%H:%M")
        close = float((closes or {}).get(clock, previous))
        low = (lows or {}).get(clock, min(previous, close))
        high = max(previous, close)
        if closes is None:
            high, low = 105.0, 95.0
        rows.append((stamp.tz_convert("UTC"), pd.Timestamp(day), previous, high, min(low, previous, close), close, 100))
        previous = close
    return rows


def make_bars(*sessions, days=DAYS):
    rows = [row for day, kwargs in zip(days, ({}, {}, *sessions)) for row in session(day, **kwargs)]
    bars = pd.DataFrame(rows, columns=["timestamp", "session", "open", "high", "low", "close", "volume"])
    bars = bars.set_index("timestamp")
    bars.attrs["timeframe"] = "15m"
    return bars


def held(bars, params=PARAMS):
    signals = STRATEGY.generate_signals(bars, params)
    active = signals[signals != 0]
    return signals, [stamp.strftime("%H:%M") for stamp in active.index.tz_convert("America/New_York")]


@pytest.mark.parametrize("direction", [1, -1])
def test_breakout_fills_next_open_and_is_flat_by_1545(direction):
    bars = make_bars({"closes": {"09:45": 100 + 2 * direction}})
    signals, clocks = held(bars)

    assert set(signals[signals != 0]) == {direction}
    assert clocks[0] == "09:45" and clocks[-1] == "15:15"
    trades = backtest(bars, signals).trades
    assert len(trades) == 1
    assert [t.tz_convert("America/New_York").strftime("%H:%M") for t in
            (trades.entry_date[0], trades.exit_date[0])] == ["10:00", "15:45"]


def test_stop_touch_exits_and_blocks_reentry():
    bars = make_bars({"closes": {"09:45": 102, "11:45": 104}, "lows": {"10:30": 90}})
    _, clocks = held(bars)

    assert clocks == ["09:45", "10:00", "10:15"]


def test_entries_only_on_half_hours_until_1500():
    assert held(make_bars({"closes": {"10:00": 102}}))[1][0] == "10:15"
    assert held(make_bars({"closes": {"15:00": 102}}))[1] == []


def test_short_sessions_and_roll_sessions_are_not_traded():
    move = {"closes": {"09:45": 102}}
    holiday = pd.DatetimeIndex(["2022-01-13", "2022-01-14", "2022-01-17"])
    roll = pd.DatetimeIndex(["2022-03-10", "2022-03-11", "2022-03-14"])

    assert held(make_bars(move, days=holiday))[1] == []
    assert held(make_bars(move, days=roll))[1] == []


def test_signals_do_not_depend_on_later_bars():
    bars = make_bars({"closes": {"09:45": 102, "11:45": 90, "13:00": 110}})
    signals, _ = held(bars)

    for end in range(53, len(bars)):
        prefix = bars.iloc[:end]
        np.testing.assert_array_equal(held(prefix)[0], signals.iloc[:end])


def test_short_session_calendar_2022_and_2023():
    assert list(short_sessions(pd.Timestamp("2022-06-01"), pd.Timestamp("2022-12-31")).strftime("%m-%d")) == [
        "06-20", "07-04", "09-05", "11-24", "11-25",
    ]
    assert pd.Timestamp("2023-07-03") in short_sessions(pd.Timestamp("2023-01-01"), pd.Timestamp("2023-12-31"))


def test_requires_15m_bars():
    bars = make_bars({})
    bars.attrs["timeframe"] = "60m"
    with pytest.raises(ValueError, match="15m"):
        STRATEGY.generate_signals(bars, PARAMS)
