from datetime import date

import numpy as np
import pandas as pd
import pytest

from mnq_factory.strategies.wave8_rth import Wave8UltraSelectiveRth


@pytest.fixture
def rth():
    days = pd.bdate_range("2024-01-16", periods=16)
    index = pd.DatetimeIndex(np.concatenate([
        pd.date_range(day + pd.Timedelta(hours=9, minutes=30), periods=26, freq="15min").to_numpy()
        for day in days
    ])).tz_localize("America/New_York").tz_convert("UTC")
    price = np.repeat(10000. + 2 * np.arange(len(days)), 26)
    bars = pd.DataFrame(dict(open=price, high=price + 50, low=price - 50, close=price,
                             volume=10, symbol="MNQH4", session=days.repeat(26)), index=index)
    bars.attrs["timeframe"] = "15m"
    current = bars.index[-26:]
    bars.loc[current[:2], ["high", "low"]] = [10070, 10020]
    bars.loc[current[1], "close"] = 10060
    bars.loc[current[2]:, ["open", "high", "low", "close"]] = [10062, 10080, 10040, 10065]
    return bars


def test_opening_signal_uses_prior_rth_atr_and_exits_1545(rth):
    strategy = Wave8UltraSelectiveRth()
    orders = strategy.orders(rth, {"trend_sma_days": 3})
    signal, entry, flat = rth.index[[-25, -24, -1]]
    assert orders.side.idxmax() == signal
    assert orders.stop.loc[entry] == 10025
    assert orders.side.iloc[-2] == 0
    trade, = strategy.run(rth, {"trend_sma_days": 3}).trades.itertuples()
    assert trade.entry_date == entry
    assert trade.exit_date == flat
    assert trade.exit_date.tz_convert("America/New_York").strftime("%H:%M") == "15:45"

    changed = rth.copy()
    changed.loc[flat, ["high", "low", "close"]] = [12000, 9000, 9100]
    pd.testing.assert_frame_equal(orders, strategy.orders(changed, {"trend_sma_days": 3}))


def test_resting_stop_on_entry_does_not_reenter(rth):
    strategy = Wave8UltraSelectiveRth()
    entry = rth.index[-24]
    rth.loc[entry, "low"] = 10020
    trade, = strategy.run(rth, {"trend_sma_days": 3}).trades.itertuples()
    assert trade.entry_date == trade.exit_date == entry
    assert trade.exit_price == 10024.75


def test_breakeven_is_only_active_on_following_bar(rth):
    strategy = Wave8UltraSelectiveRth()
    entry, following = rth.index[[-24, -23]]
    rth.loc[entry, "high"] = 10100
    params = {"trend_sma_days": 3, "be_trigger_r": 1.0}
    orders = strategy.orders(rth, params)
    assert orders.stop.loc[entry] == 10025
    assert orders.stop.loc[following] == 10062
    trade, = strategy.run(rth, params).trades.itertuples()
    assert trade.entry_date == entry
    assert trade.exit_date == following


@pytest.mark.parametrize("side", (1, -1))
def test_initial_and_breakeven_stops_round_away_from_the_position(rth, side):
    entry, following = rth.index[[-24, -23]]
    rth.loc[entry, ["open", "high"]] = [10062.1, 10100]
    if side == -1:
        rth[["open", "high", "low", "close"]] = 20000 - rth[["open", "low", "high", "close"]].to_numpy()
    params = {"trend_sma_days": 3, "stop_atr_mult": .351, "be_trigger_r": 1.0}
    orders = Wave8UltraSelectiveRth().orders(rth, params)
    assert (orders.stop.dropna() % .25 == 0).all()
    assert orders.stop.loc[entry] == 10000 + side * 24.75
    assert orders.stop.loc[following] == 10000 + side * 62.0


def test_symmetric_short_and_long_only_policy(rth):
    strategy = Wave8UltraSelectiveRth()
    short = rth.copy()
    short[["open", "high", "low", "close"]] = 20000 - rth[["open", "low", "high", "close"]].to_numpy()
    trade, = strategy.run(short, {"trend_sma_days": 3}).trades.itertuples()
    assert trade.side == -1
    assert strategy.run(short, {"trend_sma_days": 3, "allow_short": False}).trades.empty


def test_skip_roll_early_close_and_unwarmed_sessions(rth):
    strategy = Wave8UltraSelectiveRth()
    params = {"trend_sma_days": 3}
    day = rth.session.iloc[-1].date()
    assert strategy.run(rth, params, (day,)).trades.empty
    assert strategy.run(rth.iloc[-26:], params).trades.empty

    early = rth.copy()
    offset = pd.Timedelta(days=(date(2024, 11, 29) - day).days)
    early.session += offset
    clock = rth.index.tz_convert("America/New_York").tz_localize(None) + offset
    early.index = clock.tz_localize("America/New_York").tz_convert("UTC")
    assert strategy.run(early, params).trades.empty


def test_reject_incomplete_execution_or_invalid_configuration(rth):
    strategy = Wave8UltraSelectiveRth()
    with pytest.raises(ValueError, match="incomplete 15m execution bars"):
        strategy.run(rth.iloc[:-1], {"trend_sma_days": 3})
    with pytest.raises(ValueError, match="stop_atr_mult"):
        strategy.run(rth, {"stop_atr_mult": 0})
