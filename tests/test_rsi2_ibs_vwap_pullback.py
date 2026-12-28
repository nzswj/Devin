import json

import numpy as np
import pandas as pd
import pytest

from conftest import make_bars
from mnq_factory import cli
from mnq_factory.metrics import calculate_metrics, parameter_variants
from mnq_factory.strategies.rsi2_ibs_vwap_pullback import (
    Rsi2IbsVwapPullback, Rsi2IbsVwapPullbackDaily,
)

SPEC = "mnq_factory.strategies.rsi2_ibs_vwap_pullback:Rsi2IbsVwapPullback"


def intraday_bars(timestamps, sessions, price=100.0, volume=100):
    index = pd.DatetimeIndex(timestamps).tz_localize("America/New_York").tz_convert("UTC")
    bars = pd.DataFrame({
        "open": price, "high": price + 1, "low": price - 1, "close": price, "volume": volume,
        "session": pd.DatetimeIndex(sessions),
    }, index=index.rename("timestamp"))
    bars.attrs["timeframe"] = "60m"
    return bars


def daily_bars(count=12):
    bars = make_bars(pd.bdate_range("2022-01-03", periods=count), [100.0] * count, [100.0] * count)
    bars["high"], bars["low"] = 101.0, 99.0
    return bars


def scripted(base, entries=(), rsi_exits=()):
    """A strategy whose entry and RSI-exit bars are fixed, with ATR 2 (stop 4 points below entry)."""

    class Scripted(base):
        def indicators(self, bars, params):
            data = pd.DataFrame(
                {"ema": 0.0, "rsi": 50.0, "ibs": 0.5, "vwap": 1000.0, "atr": 2.0}, index=bars.index,
            )
            data.iloc[list(entries), data.columns.get_loc("rsi")] = 5.0
            data.iloc[list(rsi_exits), data.columns.get_loc("rsi")] = 80.0
            return data

    return Scripted()


def targets(strategy, bars, **overrides):
    return strategy.generate_signals(bars, {**strategy.default_params, **overrides}).tolist()


def test_indicator_values():
    bars = make_bars(pd.bdate_range("2022-01-03", periods=3), [100, 101, 103], [101, 103, 102])
    bars["high"], bars["low"] = [102, 104, 105], [99, 100, 101]
    params = {"trend_ema": 2, "rsi_period": 2, "atr_period": 2}
    data = Rsi2IbsVwapPullbackDaily().indicators(bars, params)
    assert data["rsi"].iloc[2] == pytest.approx(100 * 1 / 1.5)
    assert data["ibs"].tolist() == pytest.approx([2 / 3, 3 / 4, 1 / 4])
    assert data["atr"].iloc[1:].tolist() == pytest.approx([3.5, 3.75])
    assert data["ema"].iloc[1] == pytest.approx(101 + 2 * 2 / 3)


def test_vwap_is_anchored_to_the_session_or_the_week():
    bars = intraday_bars(
        ["2022-01-02 18:00", "2022-01-02 19:00", "2022-01-03 18:00"],
        ["2022-01-03", "2022-01-03", "2022-01-04"],
    )
    bars[["high", "low", "close"]] = [[10, 10, 10], [20, 20, 20], [40, 40, 40]]
    bars["volume"] = [1, 3, 1]
    strategy = Rsi2IbsVwapPullback()
    assert strategy.indicators(bars, strategy.default_params)["vwap"].tolist() == [10, 17.5, 40]

    daily = make_bars(["2022-01-06", "2022-01-07", "2022-01-10"], [10, 20, 40], [10, 20, 40])
    daily["volume"] = [1, 3, 1]
    strategy = Rsi2IbsVwapPullbackDaily()
    assert strategy.indicators(daily, strategy.default_params)["vwap"].tolist() == [10, 17.5, 40]


@pytest.mark.parametrize(("close", "low", "high", "vwap_bar_volume", "expected"), [
    (99.1, 99.0, 101.0, 100, 1),    # IBS 0.05, below VWAP, above EMA
    (100.9, 99.0, 101.0, 100, 0),   # neither oversold condition
    (99.1, 99.0, 101.0, 0, 0),      # no traded volume, so no VWAP
])
def test_entry_requires_trend_oversold_and_below_vwap(close, low, high, vwap_bar_volume, expected):
    bars = daily_bars(5)
    bars["close"] = [90.0, 92.0, 94.0, 96.0, close]
    bars["open"] = bars["close"]
    bars["high"], bars["low"] = bars["close"] + 0.1, bars["close"] - 0.9
    bars.iloc[-1, bars.columns.get_indexer(["high", "low"])] = [high, low]
    bars["volume"] = vwap_bar_volume
    # Monday-anchored week: inflate the VWAP above the last close with an early high print.
    bars.iloc[0, bars.columns.get_loc("high")] = 200.0
    params = {"trend_ema": 3, "atr_period": 2, "rsi_entry": 0.0}
    assert targets(Rsi2IbsVwapPullbackDaily(), bars, **params)[-1] == expected
    if expected:
        bars.iloc[0, bars.columns.get_loc("high")] = 90.1
        assert targets(Rsi2IbsVwapPullbackDaily(), bars, **params)[-1] == 0
        bars.iloc[0, bars.columns.get_loc("high")] = 200.0
        assert targets(Rsi2IbsVwapPullbackDaily(), bars, **{**params, "trend_ema": 6})[-1] == 0


def test_rsi_entry_alone_is_sufficient():
    strategy = scripted(Rsi2IbsVwapPullbackDaily, entries=[1])
    assert targets(strategy, daily_bars(4)) == [0, 1, 1, 1]


def test_exit_on_rsi_or_close_above_previous_high():
    strategy = scripted(Rsi2IbsVwapPullbackDaily, entries=[0], rsi_exits=[2])
    assert targets(strategy, daily_bars(4)) == [1, 1, 0, 0]

    bars = daily_bars(4)
    bars.iloc[2, bars.columns.get_indexer(["high", "close"])] = [102.0, 101.5]
    assert targets(scripted(Rsi2IbsVwapPullbackDaily, entries=[0]), bars) == [1, 1, 0, 0]


def test_hard_stop_is_measured_from_the_fill_and_blocks_same_bar_reentry():
    bars = daily_bars(6)
    bars.iloc[1, bars.columns.get_indexer(["open", "low"])] = [100.5, 96.6]
    bars.iloc[2, bars.columns.get_loc("low")] = 96.5
    strategy = scripted(Rsi2IbsVwapPullbackDaily, entries=[0, 2])
    assert targets(strategy, bars) == [1, 1, 0, 0, 0, 0]
    assert targets(strategy, bars, atr_stop=2.4) == [1, 1, 1, 1, 1, 0]


def test_daily_time_stop_holds_max_sessions():
    strategy = scripted(Rsi2IbsVwapPullbackDaily, entries=[0])
    # Filled at bar 1, held for bars 1-5, sold at bar 6's open.
    assert targets(strategy, daily_bars(8)) == [1, 1, 1, 1, 1, 0, 0, 0]
    assert targets(strategy, daily_bars(8), max_hold=2) == [1, 1, 0, 0, 0, 0, 0, 0]


def test_intraday_time_stop_counts_sessions_and_handles_early_close():
    times = ["2022-01-03 10:00", "2022-01-03 16:00", "2022-01-04 10:00", "2022-01-04 16:00",
             "2022-01-05 10:00"]
    sessions = [t[:10] for t in times]
    strategy = scripted(Rsi2IbsVwapPullback, entries=[0])
    assert targets(strategy, intraday_bars(times, sessions), max_hold=2) == [1, 1, 1, 0, 0]
    early = intraday_bars(times[:3] + ["2022-01-04 12:00"] + times[4:], sessions)
    assert targets(strategy, early, max_hold=2) == [1, 1, 1, 1, 0]


def fixture_minutes(days=90):
    times = pd.DatetimeIndex(np.concatenate([
        pd.date_range(pd.Timestamp(day) - pd.Timedelta(hours=6), periods=600, freq="min").to_numpy()
        for day in pd.bdate_range("2022-01-03", periods=days)
    ]))
    steps = np.arange(len(times))
    prices = 1000 + steps * 0.01 + 20 * np.sin(steps / 97) + 7 * np.sin(steps / 23)
    return pd.DataFrame({
        "timestamp": times, "open": prices, "high": prices + 2, "low": prices - 2,
        "close": prices + np.sin(steps), "volume": 2,
    })


def test_signals_do_not_use_future_bars():
    raw = fixture_minutes().iloc[::60].set_index("timestamp")
    index = pd.DatetimeIndex(raw.index).tz_localize("America/New_York")
    bars = raw.set_axis(index.tz_convert("UTC"))
    bars["session"] = (raw.index + pd.Timedelta(hours=6)).normalize()
    bars.attrs["timeframe"] = "60m"
    strategy = Rsi2IbsVwapPullback()
    full = strategy.generate_signals(bars, strategy.default_params)
    assert full.sum() > 0
    for cut in (250, 473, 700):
        prefix = strategy.generate_signals(bars.iloc[:cut], strategy.default_params)
        pd.testing.assert_series_equal(prefix, full.iloc[:cut])


@pytest.mark.parametrize(("strategy", "bars"), [
    (Rsi2IbsVwapPullback(), daily_bars()),
    (Rsi2IbsVwapPullbackDaily(), intraday_bars(["2022-01-03 10:00"], ["2022-01-03"])),
])
def test_rejects_the_wrong_bar_type(strategy, bars):
    with pytest.raises(ValueError, match="requires"):
        strategy.generate_signals(bars, strategy.default_params)


@pytest.mark.parametrize("timeframe", ["15m", "4h", None])
def test_hourly_strategy_rejects_other_intraday_timeframes(timeframe):
    bars = intraday_bars(["2022-01-03 10:00"], ["2022-01-03"])
    bars.attrs = {} if timeframe is None else {"timeframe": timeframe}
    strategy = Rsi2IbsVwapPullback()
    with pytest.raises(ValueError, match="requires 60m bars"):
        strategy.generate_signals(bars, strategy.default_params)


def test_every_grid_trial_counts_toward_n():
    strategy = Rsi2IbsVwapPullbackDaily()
    variants = parameter_variants(strategy.default_params, strategy.primary_params)
    assert len(variants) == 728
    for key in strategy.primary_params:
        assert len({variant[key] for variant in variants}) == 3
    metrics = calculate_metrics(daily_bars(), strategy, trials=2)
    assert metrics["total_trials"] == 730
    assert metrics["plateau"]["neighbor_count"] == 728


def test_cli_dry_run_on_fixture(tmp_path, capsys):
    path = tmp_path / "minute.csv"
    fixture_minutes().to_csv(path, index=False)
    output = tmp_path / "card.json"
    cli.main(["--strategy-spec", SPEC, "--provider", "local", "--data-file", str(path),
              "--start", "2022-01-01", "--end", "2022-05-31", "--timeframe", "60m",
              "--trials", "1", "--json-out", str(output)])
    card = json.loads(output.read_text())
    assert card["strategy"] == "rsi2_ibs_vwap_pullback"
    assert card["metrics"]["total_trials"] == 729
    assert card["metrics"]["trade_count"] > 0
    assert "`rsi2_ibs_vwap_pullback`" in capsys.readouterr().out
