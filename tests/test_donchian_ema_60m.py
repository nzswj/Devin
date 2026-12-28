from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory import cli
from mnq_factory.backtest import backtest
from mnq_factory.intraday import LocalFileProvider, fetch_intraday
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies.donchian_ema_60m import DonchianEMA60m


SPEC = "mnq_factory.strategies.donchian_ema_60m:DonchianEMA60m"


@pytest.fixture
def hourly_bars():
    def build(side, tail):
        rows = [(price, price + 2, price - 2, price) for price in range(100, 130)]
        rows.extend(tail)
        index = pd.date_range("2022-01-02 23:00", periods=len(rows), freq="h", tz="UTC")
        bars = pd.DataFrame(rows, index=index, columns=["open", "high", "low", "close"])
        if side == -1:
            reflected = 300 - bars
            bars = reflected.rename(columns={"high": "low", "low": "high"})[bars.columns]
        bars["session"] = pd.Timestamp("2022-01-03")
        bars.attrs["timeframe"] = "60m"
        return bars
    return build


@pytest.fixture
def strategy_params():
    return dict(DonchianEMA60m.default_params, breakout=3, exit=2, ema_fast=3, ema_slow=12)


@pytest.mark.parametrize("side", [1, -1])
def test_breakout_then_reverse_channel_exit(hourly_bars, strategy_params, side):
    bars = hourly_bars(side, [
        (132, 133, 130, 131),  # exactly at the prior channel boundary
        (132, 136, 131, 134),
        (135, 137, 133, 135),
        (130, 131, 120, 122),
        (121, 124, 120, 123),
    ])
    strategy = DonchianEMA60m()
    params = dict(strategy_params, stop_atr_multiple=10.0)
    before = bars.copy(deep=True)
    signals = strategy.generate_signals(bars, params)
    pd.testing.assert_frame_equal(bars, before)
    assert signals.tolist() == [0] * 31 + [side, side, 0, 0]
    pd.testing.assert_series_equal(strategy.generate_signals(bars.iloc[:32], params), signals.iloc[:32])
    trade = backtest(bars, signals).trades.iloc[0]
    assert (trade.side, trade.entry_date, trade.exit_date) == (side, bars.index[32], bars.index[34])
    assert trade.entry_price == bars["open"].iloc[32]
    assert trade.exit_price == bars["open"].iloc[34]


@pytest.mark.parametrize("side", [1, -1])
def test_ema_rejects_countertrend_breakout(hourly_bars, strategy_params, side):
    bars = hourly_bars(side, [(129, 130, 123, 124)])
    assert DonchianEMA60m().generate_signals(bars, strategy_params).eq(0).all()


def test_optional_adx_is_strict_for_shorts_only(hourly_bars, strategy_params):
    strategy = DonchianEMA60m()
    for side, threshold, expected in [(-1, 25, -1), (-1, 100, 0), (1, 100, 1)]:
        bars = hourly_bars(side, [(132, 136, 131, 134)])
        signals = strategy.generate_signals(bars, dict(strategy_params, adx_short_min=threshold))
        assert signals.iloc[-1] == expected


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("hit_on_fill_bar", [True, False])
def test_stop_uses_fill_open_and_signal_bar_atr(hourly_bars, strategy_params, side, hit_on_fill_bar):
    # Signal bar TR = 7, prior ATR = 4; stop = 142 - 2 * (4 + 3/14) on the long side.
    bars = hourly_bars(side, [
        (132, 136, 131, 134),
        (142, 155, 133.5 if hit_on_fill_bar else 134, 150),
        *([(150, 152, 133.5, 150)] if not hit_on_fill_bar else []),
        (140, 142, 138, 140),
    ])
    signals = DonchianEMA60m().generate_signals(bars, strategy_params)
    assert signals.iloc[30:].tolist() == ([side, 0, 0] if hit_on_fill_bar else [side, side, 0, 0])
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade.entry_price == bars["open"].iloc[31]
    assert trade.exit_price == bars["open"].iloc[-1]


def test_empty_and_not_warmed_up(hourly_bars):
    bars = hourly_bars(1, [(132, 136, 131, 134)])
    strategy = DonchianEMA60m()
    empty = strategy.generate_signals(bars.iloc[:0], strategy.default_params)
    pd.testing.assert_series_equal(empty, pd.Series(index=bars.index[:0], dtype=int))
    assert strategy.generate_signals(bars, strategy.default_params).eq(0).all()


@pytest.mark.parametrize("attrs", [{}, {"timeframe": "15m"}])
def test_rejects_wrong_timeframe(hourly_bars, strategy_params, attrs):
    bars = hourly_bars(1, [])
    bars.attrs = attrs
    with pytest.raises(ValueError, match="requires 60m bars"):
        DonchianEMA60m().generate_signals(bars, strategy_params)


def write_cli_fixture(path):
    starts = pd.bdate_range("2022-01-03", periods=20) - pd.Timedelta(hours=6)
    timestamps = [start + pd.Timedelta(hours=hour) for start in starts for hour in range(23)]
    prices = 1000 + 150 * np.sin(np.arange(len(timestamps)) / 17)
    pd.DataFrame({
        "timestamp": timestamps, "open": prices, "high": prices + 1,
        "low": prices - 1, "close": prices, "volume": 100, "source": "synthetic fixture",
    }).to_csv(path, index=False)


def test_plateau_grid():
    strategy = DonchianEMA60m()
    params = strategy.default_params
    variants = parameter_variants(params, strategy.primary_params)
    assert len({tuple(sorted(variant.items())) for variant in variants}) == len(variants) == 242
    assert params not in variants
    for name, values in {
        "breakout": {16, 20, 24}, "exit": {8, 10, 12}, "ema_fast": {40, 50, 60},
        "ema_slow": {160, 200, 240}, "stop_atr_multiple": {1.6, 2.0, 2.4}, "adx_short_min": {0},
    }.items():
        assert {variant[name] for variant in variants} == values


def test_cli_dry_run_counts_grid_trials(tmp_path, capsys):
    path = tmp_path / "hourly.csv"
    write_cli_fixture(path)
    bars = fetch_intraday(LocalFileProvider(path, "60m"), date(2022, 1, 1), date(2022, 1, 31), "60m")
    signals = DonchianEMA60m().generate_signals(bars, DonchianEMA60m.default_params)
    assert signals.iloc[:199].eq(0).all()
    assert set(signals) == {-1, 0, 1}
    output = tmp_path / "card.json"
    cli.main(["--strategy-spec", SPEC, "--provider", "local", "--data-file", str(path),
              "--data-timeframe", "60m", "--timeframe", "60m", "--start", "2022-01-01",
              "--end", "2022-01-31", "--trials", "7", "--json-out", str(output)])
    card = json.loads(output.read_text())
    assert (card["strategy"], card["timeframe"], card["bars"], card["sessions"]) == (
        "donchian_ema_60m", "60m", 460, 20,
    )
    assert card["sources"] == {"synthetic fixture": 460}
    assert card["metrics"]["trade_count"] > 0
    assert card["metrics"]["plateau"]["neighbor_count"] == 242
    assert card["metrics"]["registered_trials"] == 7
    assert card["metrics"]["total_trials"] == 249
    assert "Input including baseline: 7; additional grid trials: 242; DSR N: 249." in capsys.readouterr().out
