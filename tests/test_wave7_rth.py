from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory.backtest import Costs
from mnq_factory.intraday import aggregate_minutes
from mnq_factory.strategies.wave7_rth import Wave7Rth
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave7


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


def test_preknown_first_year_b_allows_first_trading_session(rth):
    first_day = rth.iloc[:77].copy()
    first_day.loc[first_day.index[5], ["high", "close"]] = 10060
    first_day.loc[first_day.index[6]:, "low"] = 9990
    trade, = Wave7Rth("momentum", .0125, .8, 0).run(first_day, ()).trades.itertuples()
    assert trade.entry_date == first_day.index[6]


def test_wave7_refuses_to_load_oos_after_failed_is(rth, tmp_path, monkeypatch):
    config = vars(wave7.CENTERS[0])
    (tmp_path / "locked-winner.json").write_text(json.dumps(dict(trial=1, config=config, n=1)))
    (tmp_path / "is-trials.jsonl").write_text(json.dumps(dict(config=config, center=True)))
    ledger = TrialLedger(tmp_path / "trials.json")
    ledger.record_wave("wave7", "wave7_rth", 1)
    monkeypatch.setattr(wave7, "aggregate_minutes", lambda minutes, timeframe: rth)
    def historical(minutes, bars, rolls, config, capital):
        runner = Wave7Rth(**vars(config))
        return runner.run(rth, (), wave7.COSTS), runner.run(rth, (), wave7.COSTS.doubled())

    def unexpected_load(*_):
        pytest.fail("failed IS must not load the OOS data")

    monkeypatch.setattr(wave7, "simulations", historical)
    monkeypatch.setattr(wave7, "load", unexpected_load)
    with pytest.raises(ValueError, match="OOS blocked by IS redlines"):
        wave7.evaluate_winner(tmp_path, rth, (), tmp_path, ledger)
    assert not (tmp_path / "oos-result.json").exists()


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


def test_aggregated_split_rollover_bucket_does_not_reject_wave7(rth):
    minutes = rth.copy()
    minutes.attrs["timeframe"] = "1m"
    roll = minutes.index[100] + pd.Timedelta(minutes=2)
    minutes.loc[roll] = minutes.iloc[100]
    minutes = minutes.sort_index()
    minutes.loc[roll:, "symbol"] = "MNQM4"
    bars = aggregate_minutes(minutes, "5m")
    assert roll in bars.index
    strategy = Wave7Rth("momentum", .0125, .8, 3)
    trade, = strategy.run(bars, (), bars_1m=minutes).trades.itertuples()
    assert trade.exit_date == minutes.index[100]
    assert strategy.run(bars, [date(2024, 1, 3)], bars_1m=minutes).trades.empty
    with pytest.raises(ValueError, match="5m-aligned"):
        strategy.orders(bars.assign(symbol="MNQH4"), ())


def test_compression_pullback_uses_session_vwap_and_can_trade(rth):
    strategy = Wave7Rth("compression", .0125, .50, 2)
    bars = rth.copy()
    bars.loc[bars.index[81], ["high", "close"]] = [10025, 9980]
    trade, = strategy.run(bars, ()).trades.itertuples()
    assert trade.side == 1
    assert trade.entry_date == bars.index[83]
    assert strategy.run(bars, [date(2024, 1, 3)]).trades.empty
