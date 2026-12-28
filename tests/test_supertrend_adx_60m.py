from datetime import date
from itertools import product
import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory import cli
from mnq_factory.backtest import Costs, backtest
from mnq_factory.intraday import LocalFileProvider, fetch_intraday
from mnq_factory.strategies.supertrend_adx_60m import (
    SuperTrendADX60m,
    _adx,
    _flip_targets,
    _supertrend_direction,
    _true_range,
    _wilder_average,
)


def write_hourly_fixture(path):
    times = pd.DatetimeIndex([
        day - pd.Timedelta(hours=6 - hour)
        for day in pd.bdate_range("2022-01-03", periods=12)
        for hour in range(10)
    ])
    closes = 1000 + 10 * np.r_[0:40, 38:-2:-1, 0:40]
    pd.DataFrame({
        "timestamp": times, "open": closes, "high": closes + 1, "low": closes - 1,
        "close": closes, "volume": 100,
    }).to_csv(path, index=False)


@pytest.fixture
def hourly_file(tmp_path):
    path = tmp_path / "hourly.csv"
    write_hourly_fixture(path)
    return path


@pytest.fixture
def hourly_bars(hourly_file):
    provider = LocalFileProvider(hourly_file, "60m")
    return fetch_intraday(provider, date(2022, 1, 1), date(2022, 1, 31), "60m")


def test_supertrend_uses_gap_aware_wilder_atr_and_trailing_bands():
    close = pd.Series([10., 10., 12., 13., 11., 10., 8., 12.])
    high, low = close + 1, close - 1
    tr = _true_range(high, low, close)
    assert tr.tolist() == [2., 2., 3., 2., 3., 2., 3., 5.]
    np.testing.assert_allclose(
        _wilder_average(tr, 2), [np.nan, 2, 2.5, 2.25, 2.625, 2.3125, 2.65625, 3.828125]
    )
    assert _supertrend_direction(high, low, close, tr, 2, 1.0).tolist() == [
        0, -1, -1, 1, 1, -1, -1, 1,
    ]


@pytest.mark.parametrize(("closes", "spread", "expected"), [
    ([10., 12., 14., 12., 10.], 1, [np.nan, np.nan, np.nan, 50, 50]),
    ([10.] * 5, 0, [np.nan, np.nan, np.nan, 0, 0]),
])
def test_adx_wilder_seed_and_zero_range(closes, spread, expected):
    close = pd.Series(closes)
    high, low = close + spread, close - spread
    np.testing.assert_allclose(_adx(high, low, _true_range(high, low, close), 2), expected)


def test_flip_uses_strict_asymmetric_entry_gates_but_unconditional_exits():
    direction = pd.Series([0, -1, 1, 1, -1, -1, 1, 1, -1, -1, 1, -1, -1, 1, 1, -1])
    adx = pd.Series([99, 99, 20, 40, 25, 40, 21, 0, 25, 40, 21, 26, 0, 20, 40, 26])
    assert _flip_targets(direction, adx).tolist() == [0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 1, -1, -1, 0, 0, -1]


def test_hourly_signals_are_causal_and_fill_at_the_next_open(hourly_bars):
    bars = hourly_bars
    strategy = SuperTrendADX60m()
    params = strategy.default_params
    signals = strategy.generate_signals(bars, params)
    expected = pd.Series(0, index=bars.index)
    expected.iloc[43:83] = -1
    expected.iloc[83:] = 1
    pd.testing.assert_series_equal(signals, expected)
    pd.testing.assert_series_equal(strategy.generate_signals(bars.iloc[:60], params), signals.iloc[:60])
    trades = backtest(bars, signals).trades
    assert trades["side"].tolist() == [-1, 1]
    assert trades["entry_date"].tolist() == [bars.index[44], bars.index[84]]
    assert trades["exit_date"].tolist() == [bars.index[84], bars.index[-1]]
    assert trades["entry_price"].tolist() == bars["open"].iloc[[44, 84]].tolist()
    assert trades["cost"].tolist() == [2 * Costs().per_side] * 2


@pytest.mark.parametrize("size", [0, 9, 26])
def test_no_targets_during_indicator_warmup(hourly_bars, size):
    strategy = SuperTrendADX60m()
    sample = hourly_bars.iloc[:size]
    pd.testing.assert_series_equal(
        strategy.generate_signals(sample, strategy.default_params), pd.Series(0, index=sample.index)
    )


@pytest.mark.parametrize(("timeframe", "override", "error"), [
    ("15m", {}, "requires 60m bars"),
    ("60m", {"length": 0}, "positive integers"),
    ("60m", {"adx_length": 1.5}, "positive integers"),
    ("60m", {"mult": np.inf}, "finite and positive"),
])
def test_rejects_wrong_timeframe_or_invalid_parameters(timeframe, override, error):
    strategy = SuperTrendADX60m()
    bars = pd.DataFrame()
    bars.attrs["timeframe"] = timeframe
    with pytest.raises(ValueError, match=error):
        strategy.generate_signals(bars, {**strategy.default_params, **override})


def test_cli_runs_declared_plateau_and_counts_all_trials(hourly_file, tmp_path, capsys):
    output = tmp_path / "card.json"
    cli.main([
        "--strategy-spec", "mnq_factory.strategies.supertrend_adx_60m:SuperTrendADX60m",
        "--provider", "local", "--data-file", str(hourly_file), "--data-timeframe", "60m",
        "--timeframe", "60m", "--start", "2022-01-01", "--end", "2022-01-31",
        "--trials", "7", "--json-out", str(output),
    ])
    card = json.loads(output.read_text())
    assert (card["strategy"], card["timeframe"], card["bars"], card["sessions"]) == (
        "supertrend_adx_60m", "60m", 120, 12,
    )
    metrics = card["metrics"]
    assert metrics["parameters"] == {"length": 10, "mult": 3.0, "adx_length": 14}
    assert metrics["trade_count"] == 2
    plateau = metrics["plateau"]
    assert plateau["neighbor_count"] == 26
    assert {
        (entry["parameters"]["length"], round(entry["parameters"]["mult"], 1), entry["parameters"]["adx_length"])
        for entry in plateau["neighbors"]
    } == set(product((8, 10, 12), (2.4, 3.0, 3.6), (11, 14, 17))) - {(10, 3.0, 14)}
    assert metrics["registered_trials"] == 7
    assert metrics["total_trials"] == 33
    assert "DSR N: 33" in capsys.readouterr().out
