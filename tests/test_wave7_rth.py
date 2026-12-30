from datetime import date

import numpy as np
import pandas as pd
import pytest

from mnq_factory.backtest import Costs
from mnq_factory.strategies.wave7_rth import Wave7Rth


@pytest.fixture
def rth():
    days = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    clock = pd.DatetimeIndex(np.concatenate([
        pd.date_range(day + pd.Timedelta(hours=9, minutes=30), periods=77, freq="5min").to_numpy()
        for day in days
    ])).tz_localize("America/New_York").tz_convert("UTC")
    bars = pd.DataFrame(dict(open=10000., high=10050., low=9950., close=10000., volume=10,
                             symbol="MNQH4", session=days.repeat(77)), index=clock)
    bars.attrs["timeframe"] = "5m"
    bars.iloc[77 + 5, bars.columns.get_loc("close")] = 10060
    bars.iloc[77 + 5, bars.columns.get_loc("high")] = 10060
    bars.iloc[77 + 6:154, bars.columns.get_loc("low")] = 9990
    return bars


def test_momentum_is_one_capped_rth_trade_and_flattens_before_1555(rth):
    strategy = Wave7Rth("momentum", .0125, .8, 0)
    orders = strategy.orders(rth, ())
    trade, = strategy.run(rth, ()).trades.itertuples()
    assert trade.entry_date == rth.index[83]
    assert trade.exit_date.tz_convert("America/New_York").strftime("%H:%M") == "15:50"
    assert orders.stop.iloc[83] == 9976.25
    assert (trade.entry_price - orders.stop.iloc[83]) * 2 + 2 * Costs().per_side < 4000 * .0125
    assert orders.side.iloc[76] == 0


def test_bracket_hit_does_not_reenter(rth):
    strategy = Wave7Rth("momentum", .0125, .8, 3)
    rth.loc[rth.index[83], "low"] = 9950
    trade, = strategy.run(rth, ()).trades.itertuples()
    assert trade.entry_date == trade.exit_date == rth.index[83]
    assert trade.exit_price == 9976.00
    assert trade.net_pnl >= -50


def test_roll_blackout_and_missing_flat_bar(rth):
    strategy = Wave7Rth("momentum", .0125, .8, 3)
    assert strategy.run(rth, [date(2024, 1, 3)]).trades.empty
    with pytest.raises(ValueError, match="missing 15:50 ET"):
        strategy.run(rth.drop(rth.index[153]), ())
    rth.loc[rth.index[82]:, "symbol"] = "MNQM4"
    assert strategy.run(rth, ()).trades.empty
    with pytest.raises(ValueError, match="requires 5m"):
        strategy.orders(rth.drop(columns="symbol"), ())


def test_future_unscheduled_roll_does_not_erase_completed_trade(rth):
    strategy = Wave7Rth("momentum", .0125, .8, 3)
    rth.loc[rth.index[83], "low"] = 9950
    expected = strategy.run(rth, ())
    rth.loc[rth.index[100]:, "symbol"] = "MNQM4"
    actual = strategy.run(rth, ())
    assert len(expected.trades) == 1
    pd.testing.assert_frame_equal(actual.trades, expected.trades)
    pd.testing.assert_series_equal(actual.daily_pnl, expected.daily_pnl)


def test_unscheduled_roll_exits_old_contract_and_does_not_reenter(rth):
    strategy = Wave7Rth("momentum", .0125, .8, 3)
    rth.loc[rth.index[100]:, "symbol"] = "MNQM4"
    trade, = strategy.run(rth, ()).trades.itertuples()
    assert trade.exit_date == rth.index[99]
    assert trade.exit_price == rth.close.iloc[99]


def test_compression_pullback_uses_session_vwap_and_can_trade(rth):
    strategy = Wave7Rth("compression", .0125, .50, 2)
    bars = rth.copy()
    bars.loc[bars.index[81], ["high", "close"]] = [10025, 9980]
    trade, = strategy.run(bars, ()).trades.itertuples()
    assert trade.side == 1
    assert trade.entry_date == bars.index[83]
    assert strategy.run(bars, [date(2024, 1, 3)]).trades.empty
