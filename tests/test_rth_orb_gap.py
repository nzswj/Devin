import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import backtest
from mnq_factory.strategies import RthOrbGapStrategy
from mnq_factory.strategy import get_strategy


ET = "America/New_York"
OHLC = ["open", "high", "low", "close"]


def _session(day, opening=100, high=100.5, low=99.5, close=100, last="15:55"):
    index = pd.date_range(f"{day} 09:30", f"{day} {last}", freq="5min", tz=ET)
    return pd.DataFrame({
        "open": float(opening), "high": float(high), "low": float(low), "close": float(close),
        "volume": 100, "session": pd.Timestamp(day), "symbol": "MNQH",
    }, index=index)


def _history(day):
    warmup = pd.bdate_range(end=pd.Timestamp(day) - pd.Timedelta(days=1), periods=20)
    return pd.concat([_session(value.date(), high=105, low=95) for value in warmup])


def _normal_day(day):
    data = _session(day)
    move = pd.Timestamp(f"{day} 13:00", tz=ET)
    data.loc[move, OHLC] = [100, 109.5, 99.9, 109]
    data.loc[move + pd.Timedelta(minutes=5):, OHLC] = [109, 109.5, 108.5, 109]
    return data


def _orb_day(day, last="15:55"):
    data = _session(day, last=last)
    breakout = pd.Timestamp(f"{day} 10:15", tz=ET)
    data.loc[breakout, OHLC] = [100, 101.6, 100, 101.5]
    data.loc[breakout + pd.Timedelta(minutes=5):, OHLC] = [101.5, 101.6, 101.2, 101.5]
    return data


def _signals(bars, **overrides):
    strategy = RthOrbGapStrategy()
    return strategy.generate_signals(bars, dict(strategy.default_params, **overrides))


def test_registration_and_locked_metadata():
    strategy = get_strategy("rth_orb_gap")
    assert type(strategy) is RthOrbGapStrategy
    assert strategy.primary_params == ("stop_r20", "pm_move_r20", "pm_eff_min")
    assert strategy.default_params == {
        "stop_r20": .20, "pm_move_r20": .85, "pm_eff_min": .55, "be_r": .75,
        "lock1_r": 1.50, "or_max_r20": .30, "or_buf_r20": .05, "orb_minutes": 15,
        "max_trades_per_day": 1, "engines": ("orb", "pm_trend"), "min_gap_r20": .35,
    }


def test_scale_invariance_including_nonzero_trades():
    day = "2023-07-12"
    bars = pd.concat([_history(day), _orb_day(day), _normal_day("2023-07-13")])
    scaled = bars.copy()
    scaled[OHLC] *= 2.5
    signals = _signals(bars)
    assert len(backtest(bars, signals).trades) == 2
    pd.testing.assert_series_equal(signals, _signals(scaled))


def test_rth_flat_by_cutoff_and_before_early_session_final_bar():
    day, early = "2023-11-22", "2023-11-24"
    early_bars = _orb_day(early, last="12:55")
    bars = pd.concat([_history(day), _normal_day(day), early_bars])
    trades = backtest(bars, _signals(bars)).trades
    assert list(trades.entry_date) == [pd.Timestamp(f"{day} 13:05", tz=ET),
                                      pd.Timestamp(f"{early} 10:20", tz=ET)]
    assert list(trades.exit_date) == [pd.Timestamp(f"{day} 15:55", tz=ET),
                                     pd.Timestamp(f"{early} 12:15", tz=ET)]
    assert (trades.entry_date.dt.date == trades.exit_date.dt.date).all()
    assert trades.exit_date.iloc[-1] < early_bars.index[-1]


def test_off_hours_and_missing_flatten_bar_are_rejected():
    day = "2023-07-12"
    bars = pd.concat([_history(day), _normal_day(day)])
    off_hours = bars.iloc[-1:].set_axis(pd.DatetimeIndex([pd.Timestamp(f"{day} 16:00", tz=ET)]))
    with pytest.raises(ValueError, match="ET RTH session"):
        _signals(pd.concat([bars, off_hours]))
    missing = pd.concat([bars.iloc[:-1], _session("2023-07-13")])
    with pytest.raises(ValueError, match="carry exposure"):
        _signals(missing)


@pytest.mark.parametrize("cutoff", ["09:35", "10:15", "10:20", "11:00", "13:00", "13:15", "15:50"])
def test_signal_prefix_matches_when_future_bars_are_truncated(cutoff):
    day = "2023-07-12"
    request = pd.Timestamp(f"{day} {cutoff}", tz=ET)
    for active in (_orb_day(day), _normal_day(day)):
        bars = pd.concat([_history(day), active, _normal_day("2023-07-13")])
        prefix = bars.loc[:request]
        pd.testing.assert_series_equal(_signals(bars).loc[:request], _signals(prefix))


def test_zero_volume_does_not_create_pm_signal_and_r20_needs_twenty_sessions():
    day = "2023-07-12"
    assert not _signals(pd.concat([_history(day), _normal_day(day).assign(volume=0)])).any()
    warmup = _history(day).iloc[78:]
    assert not _signals(pd.concat([warmup, _orb_day(day)])).any()


@pytest.mark.parametrize("stage", [1, 2])
def test_arbiter_cap_and_staged_stop_use_actual_fill_and_next_open(stage):
    day = "2023-07-12"
    active = _orb_day(day)

    def at(stamp):
        return pd.Timestamp(f"{day} {stamp}", tz=ET)

    active.loc[at("10:20"), OHLC] = [101.5, 103.1, 100.5, 102.5]
    if stage == 1:
        active.loc[at("10:25"), OHLC] = [102.5, 102.6, 101.4, 102.5]
        flatten = at("10:30")
        active.loc[flatten, OHLC] = [101.25, 101.3, 101.1, 101.25]
    else:
        active.loc[at("10:25"), OHLC] = [102.5, 104.6, 102.4, 104.0]
        active.loc[at("10:30"), OHLC] = [104.0, 104.1, 103.4, 103.7]
        flatten = at("10:35")
        active.loc[flatten, OHLC] = [103.25, 103.3, 103.1, 103.25]
    pm = _normal_day(day).loc[at("13:00"):]
    active.loc[pm.index, OHLC] = pm[OHLC]
    bars = pd.concat([_history(day), active])
    trades = backtest(bars, _signals(bars)).trades
    assert list(trades.exit_date) == [flatten]
    assert trades.iloc[0].entry_price == 101.5
    assert trades.iloc[0].exit_price == active.at[flatten, "open"]
    assert len(backtest(bars, _signals(bars, max_trades_per_day=2)).trades) == 2


def test_roll_blackout_and_optional_gap_continuation():
    day = "2023-07-12"
    active = _session(day, opening=105, high=106.5, low=105, close=106)
    active = pd.concat([active, _session("2023-07-13", opening=106, high=106.5, low=105.5, close=106)])
    bars = pd.concat([_history(day), active])
    params = dict(RthOrbGapStrategy.default_params, engines=("gap_cont", "orb", "pm_trend"))
    strategy = RthOrbGapStrategy()
    expected = pd.Timestamp(f"{day} 09:35", tz=ET)
    assert list(backtest(bars, strategy.generate_signals(bars, params)).trades.entry_date) == [expected]
    explicit = RthOrbGapStrategy(RollBlackoutCalendar([pd.Timestamp(day)]))
    assert not explicit.generate_signals(bars, params).any()
    bars.loc[bars.session >= pd.Timestamp(day), "symbol"] = "MNQM"
    assert not strategy.generate_signals(bars, params).any()
