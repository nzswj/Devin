from datetime import time

import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import Costs, backtest
from mnq_factory.strategies import FastLockBreakout15m
from mnq_factory.strategy import get_strategy


ET = "America/New_York"
DAY = pd.Timestamp("2023-08-01")


def stamp(day, clock):
    return pd.Timestamp(f"{day.date()} {clock}", tz=ET).tz_convert("UTC")


def bars_for(day=DAY, last="15:45", overrides=None, opening_range=(104, 96)):
    rows = [
        (stamp(past, "09:30"), past, 100, 112, 88, 100)
        for past in pd.bdate_range(end=day - pd.offsets.BDay(), periods=20)
    ]
    current = [
        ("09:15", 100, 180, 20, 100),
        *[(clock, 100, *opening_range, 100) for clock in ("09:30", "09:45", "10:00")],
        ("10:15", 100, 106, 100, 105),
    ]
    overrides = overrides or {}
    for clock in pd.date_range(stamp(day, "10:30"), stamp(day, last), freq="15min").tz_convert(ET):
        hm = clock.strftime("%H:%M")
        current.append((hm, *overrides.get(hm, (105, 105.5, 104.5, 105))))
    current.append(("16:00", 105, 180, 20, 105))
    rows.extend((stamp(day, clock), day, op, hi, lo, cl) for clock, op, hi, lo, cl in current)
    return pd.DataFrame(rows, columns=["timestamp", "session", "open", "high", "low", "close"]).set_index(
        "timestamp"
    )


def signals(bars, strategy=None, **params):
    strategy = strategy or FastLockBreakout15m()
    return strategy.generate_signals(bars, dict(strategy.default_params, **params))


def test_registered_and_symmetric():
    assert isinstance(get_strategy("fast_lock_breakout_15m"), FastLockBreakout15m)
    bars = bars_for()
    reflected = bars.assign(
        open=200 - bars["open"], high=200 - bars["low"], low=200 - bars["high"], close=200 - bars["close"],
    )
    long = signals(bars)
    assert long.at[stamp(DAY, "10:15")] == 1
    pd.testing.assert_series_equal(signals(reflected), -long)


def test_targets_do_not_use_later_bars():
    bars = bars_for()
    until = stamp(DAY, "10:45")
    changed = bars.copy()
    changed.loc[changed.index > until, ["open", "high", "low", "close"]] = [130, 150, 121, 135]
    expected = signals(bars.loc[:until])
    assert expected.at[stamp(DAY, "10:15")] == 1
    pd.testing.assert_series_equal(expected, signals(changed).loc[:until])


@pytest.mark.parametrize(("day", "last", "flat"), [
    (DAY, "15:45", "15:30"),
    (pd.Timestamp("2023-11-24"), "13:00", "12:45"),
    (pd.Timestamp("2023-11-23"), "12:45", "12:30"),
])
def test_rth_and_early_close_flatten_at_next_open(day, last, flat):
    bars = bars_for(day, last)
    overrides = {day.date(): time(13)} if last == "13:00" else None
    targets = signals(bars, FastLockBreakout15m(early_close_last_bars=overrides))
    flat_stamp = stamp(day, flat)
    assert targets.loc[flat_stamp - pd.Timedelta(minutes=15)] == 1
    assert not targets.loc[flat_stamp:].any()
    assert targets.at[stamp(day, "09:15")] == 0
    trade, = backtest(bars, targets).trades.itertuples(index=False)
    assert trade.entry_date == stamp(day, "10:30")
    assert trade.exit_date == stamp(day, last)
    assert trade.entry_price == trade.exit_price == 105
    assert trade.net_pnl == pytest.approx(-2 * Costs().per_side)


@pytest.mark.parametrize("last", ["12:45", "13:00"])
def test_default_holiday_exit_works_with_either_last_bar(last):
    day = pd.Timestamp("2023-11-24")
    bars = bars_for(day, last)
    targets = signals(bars)
    assert targets.at[stamp(day, "12:15")] == 1
    assert not targets.loc[stamp(day, "12:30"):].any()
    trade, = backtest(bars, targets).trades.itertuples(index=False)
    assert trade.exit_date == stamp(day, "12:45")


def test_blackout_has_no_trade_and_previous_session_is_flat():
    next_day = DAY + pd.Timedelta(days=1)
    bars = pd.concat([bars_for(), bars_for(next_day).loc[lambda b: b["session"].eq(next_day)]])
    calendar = RollBlackoutCalendar([next_day])
    targets = signals(bars, FastLockBreakout15m(blackout_calendar=calendar))
    assert not targets.loc[stamp(next_day, "09:15"):].any()
    trade, = backtest(bars, targets).trades.itertuples(index=False)
    assert trade.exit_date == stamp(DAY, "15:45")


def test_r_lock_tightens_for_next_bar_and_no_reentry():
    bars = bars_for(overrides={
        "10:30": (105, 125, 104, 106),
        "10:45": (107, 109, 104, 107),
        "11:00": (108, 111, 107, 110),
    })
    targets = signals(bars)
    assert targets.loc[stamp(DAY, "10:15"):stamp(DAY, "11:00")].tolist() == [1, 1, 0, 0]
    assert not targets.loc[stamp(DAY, "10:45"):].any()
    trade, = backtest(bars, targets).trades.itertuples(index=False)
    assert (trade.entry_price, trade.exit_price) == (105, 108)
    assert trade.exit_date == stamp(DAY, "11:00")
    assert trade.net_pnl == pytest.approx(6 - 2 * Costs().per_side)


def test_no_trade_without_prior_atr_or_with_low_volatility():
    bars = bars_for()
    assert not signals(bars.loc[bars["session"].eq(DAY)]).any()
    assert not signals(bars_for(opening_range=(101, 99))).any()
    assert not signals(bars.loc[[stamp(DAY, "16:00")]]).any()


def test_missing_active_bar_and_invalid_override_are_rejected():
    bars = bars_for().drop(stamp(DAY, "10:30"))
    with pytest.raises(ValueError, match="missing consecutive 15m"):
        signals(bars)
    with pytest.raises(ValueError, match="early close override"):
        FastLockBreakout15m(early_close_last_bars={DAY.date(): time(12, 59)})


def test_final_missing_exit_bar_cannot_fill_at_later_non_rth_open():
    bars = bars_for().drop(stamp(DAY, "15:45"))
    rth_prefix = bars.loc[:stamp(DAY, "15:30")]
    assert signals(rth_prefix).iloc[-2:].tolist() == [1, 0]
    with pytest.raises(ValueError, match="missing consecutive 15m RTH"):
        signals(bars)
