from dataclasses import replace
from datetime import date
import gzip
from pathlib import Path
from runpy import run_path

import pandas as pd
import pytest

from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.strategies.wave8_afternoon_drift import Params, Wave8AfternoonDrift


@pytest.fixture
def runner():
    return run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "wave8_afternoon_drift.py"))


def timestamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def make_bars(day, signal="13:15", direction=1, history_days=14, history_end=None):
    day = pd.Timestamp(day)
    history = pd.bdate_range(end=history_end or day - pd.offsets.BDay(), periods=history_days)
    sessions = history.append(pd.DatetimeIndex([day]))
    index = pd.DatetimeIndex([t for session in sessions for t in pd.date_range(
        timestamp(session.date(), "09:30"), periods=27, freq="15min")])
    bars = pd.DataFrame(dict(open=10000., high=10050., low=9950., close=10000., volume=100,
                             symbol="MNQH4", session=sessions.repeat(27)), index=index)
    start = timestamp(day.date(), "09:30")
    bars.loc[start:, ["high", "low"]] = [10005, 9995]
    signal_t = timestamp(day.date(), signal)
    close = 10000 + 60 * direction
    bars.loc[signal_t, ["high", "low", "close"]] = [max(10000, close) + 5, min(10000, close) - 5, close]
    bars.loc[signal_t + pd.Timedelta(minutes=15):, ["open", "high", "low", "close"]] = [
        close, close + 5, close - 5, close]
    bars.attrs["timeframe"] = "15m"
    return bars


@pytest.fixture
def bars():
    return make_bars("2024-03-22")


@pytest.mark.parametrize(("signal", "entry"), [("13:15", "13:30"), ("15:00", "15:15")])
def test_entry_window_and_flat_at_1600(signal, entry):
    day = "2024-03-22"
    bars = make_bars(day, signal)
    flat = timestamp(day, "16:00")
    bars.loc[flat, ["open", "high", "low", "close"]] = [10070, 10100, 9900, 10065]
    strategy = Wave8AfternoonDrift()
    plan = strategy.orders(bars, Params())
    trade, = strategy.run(bars, Params()).trades.itertuples()
    assert trade.entry_date == timestamp(day, entry)
    assert trade.exit_date == flat
    assert trade.exit_price == 10070
    assert plan.side.loc[timestamp(day, "15:45")] == 0
    assert plan.stop.loc[timestamp(day, entry):timestamp(day, "15:45")].eq(10010).all()
    assert plan.limit.isna().all()


@pytest.mark.parametrize("signal", ["13:00", "15:15"])
def test_no_entry_outside_window(signal):
    assert Wave8AfternoonDrift().run(make_bars("2024-03-22", signal), Params()).trades.empty


def test_intrabar_stop_on_entry_bar_does_not_reenter(bars):
    entry = timestamp("2024-03-22", "13:30")
    bars.loc[entry, "low"] = 10010
    bars.loc[timestamp("2024-03-22", "13:45"), ["high", "close"]] = [10095, 10090]
    strategy = Wave8AfternoonDrift()
    plan = strategy.orders(bars, Params())
    trade, = strategy.run(bars, Params()).trades.itertuples()
    assert trade.entry_date == trade.exit_date == entry
    assert trade.exit_price == 10009.75
    assert plan.side.loc[entry:].eq(0).all()
    assert plan.stop.loc[entry:].dropna().to_dict() == {entry: 10010}


def test_completed_bars_only_drive_entry_and_stop(bars):
    strategy = Wave8AfternoonDrift()
    signal = timestamp("2024-03-22", "13:15")
    entry = timestamp("2024-03-22", "13:30")
    original = strategy.orders(bars, Params())
    bars.loc[entry:, ["high", "low", "volume"]] = [12000, 8000, 100000]
    modified = strategy.orders(bars, Params())
    pd.testing.assert_series_equal(original.side.loc[:signal], modified.side.loc[:signal])
    pd.testing.assert_series_equal(original.stop.loc[:entry], modified.stop.loc[:entry])
    assert modified.stop.loc[entry] == 10010


def test_atr_uses_prior_true_ranges_including_price_gaps(bars):
    prior = bars.session.iloc[-28]
    columns = ["open", "high", "low", "close"]
    bars.loc[bars.session.eq(prior), columns] += 100
    entry = timestamp("2024-03-22", "13:30")
    stop = Wave8AfternoonDrift().orders(bars, Params()).stop.loc[entry]
    assert stop == pytest.approx(10060 - .50 * (13 * 100 + 150) / 14)


def test_causal_volatility_and_vwap_filters(bars):
    strategy = Wave8AfternoonDrift()
    assert strategy.run(bars, replace(Params(), max_vol_pct=.009)).trades.empty
    assert strategy.run(bars, replace(Params(), max_exhaustion_atr=.60)).trades.empty
    earlier = timestamp("2024-03-22", "12:45")
    bars.loc[earlier, ["open", "high", "low", "close", "volume"]] = [10080, 10085, 10075, 10080, 100000]
    assert strategy.run(bars, Params()).trades.empty


def test_short_toggle(bars):
    short_bars = make_bars("2024-03-22", direction=-1)
    strategy = Wave8AfternoonDrift()
    trade, = strategy.run(short_bars, Params()).trades.itertuples()
    assert trade.side == -1
    assert strategy.run(short_bars, Params(allow_short=False)).trades.empty
    assert len(strategy.run(bars, Params(allow_short=False)).trades) == 1


def test_sessions_blocked(bars):
    params = Params()
    assert Wave8AfternoonDrift([date(2024, 3, 22)]).run(bars, params).trades.empty
    bars.loc[timestamp("2024-03-22", "15:00"):, "symbol"] = "MNQM4"
    strategy = Wave8AfternoonDrift()
    assert strategy.run(bars, params).trades.empty
    assert strategy.run(make_bars("2024-11-29", history_days=16), params).trades.empty
    assert strategy.run(make_bars("2025-01-02", history_days=16, history_end="2024-12-31"), params).trades.empty


def test_invalid_bars_and_missing_execution_bar_fail_closed(bars):
    strategy = Wave8AfternoonDrift()
    with pytest.raises(ValueError, match="requires 15m"):
        strategy.orders(bars.drop(columns="symbol"), Params())
    with pytest.raises(ValueError, match="missing 15m execution bar"):
        strategy.run(bars.drop(timestamp("2024-03-22", "16:00")), Params())
    assert strategy.run(bars.drop(timestamp("2024-03-22", "13:30")), Params()).trades.empty


def test_select_loader_stops_before_holdout_rows(tmp_path, runner):
    path = tmp_path / "mnq_15m_2020_2026.csv.gz"
    with gzip.open(path, "wt") as source:
        source.write("ts,open,high,low,close,volume,symbol\n"
                     "2023-12-29 20:45:00+00:00,100,102,99,101,10,MNQH4\n"
                     "2023-12-31 23:00:00+00:00,UNPARSED,102,99,101,10,MNQH4\n")
    assert len(runner["ReleaseProvider"](path, "15m").load(*runner["IS"])) == 1
    assert runner["load"](tmp_path, runner["IS"][1]).session.tolist() == [pd.Timestamp("2023-12-29")]


def test_neighbors_form_eight_point_joint_grid(runner):
    center = Params(allow_short=False, min_ret_atr=.55, stop_atr=.50)
    grid = runner["neighbors"](center)
    assert len(grid) == 8
    assert set(grid) == {replace(center, min_ret_atr=center.min_ret_atr * a, stop_atr=center.stop_atr * b)
                         for a in (.8, 1., 1.2) for b in (.8, 1., 1.2) if (a, b) != (1., 1.)}
