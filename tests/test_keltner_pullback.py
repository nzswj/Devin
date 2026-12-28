import json

import pandas as pd
import pytest

from mnq_factory import cli
from mnq_factory.backtest import backtest
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies import KeltnerPullback


@pytest.fixture
def strategy():
    return KeltnerPullback()


@pytest.fixture
def short_windows(strategy):
    return dict(strategy.default_params, daily_ema=2, ema_window=4, atr_window=4, band_atr_mult=0.5)


def intraday(*sessions, hour_step=1):
    rows = []
    for day, values in zip(pd.bdate_range("2022-01-03", periods=len(sessions)), sessions):
        for bar, value in enumerate(values):
            ohlc = value if isinstance(value, tuple) else (value, value + 1, value - 1, value)
            timestamp = day + pd.Timedelta(hours=-6 + bar * hour_step)
            rows.append((timestamp, *ohlc, 1, day))
    bars = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume", "session"])
    bars = bars.set_index("timestamp")
    bars.index = pd.DatetimeIndex(bars.index, tz="America/New_York").tz_convert("UTC")
    return bars


def test_prior_session_trend_and_warmup(strategy, short_windows):
    bars = intraday(
        [100, 100, 70, 100], [110, 80, 110], [110, 80, (80, 81, 20, 50)], [55, 30, 140]
    )
    signals = strategy.generate_signals(bars, short_windows)

    # The first two sessions have no warmed-up prior daily EMA. Session three
    # can signal despite its eventual bearish close; session four cannot
    # signal on a pullback despite its eventual bullish close.
    assert signals.tolist() == [0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0]
    for n in range(1, len(bars)):
        pd.testing.assert_series_equal(
            strategy.generate_signals(bars.iloc[:n], short_windows), signals.iloc[:n]
        )


def test_lower_band_entry_and_ema_recovery_fill_at_next_open(strategy, short_windows):
    bars = intraday([100], [110], [110, 103, 80, (83, 84, 80, 81), 111, (113, 115, 112, 114)])
    signals = strategy.generate_signals(bars, short_windows)

    assert signals.tolist() == [0, 0, 0, 0, 1, 1, 0, 0]
    trades = backtest(bars, signals).trades
    assert trades[["entry_price", "exit_price", "side"]].values.tolist() == [[83, 113, 1]]


@pytest.mark.parametrize(("low", "hits_stop"), [(58.25, True), (58.50, False)])
def test_atr_stop_uses_signal_atr_and_actual_entry_open(strategy, short_windows, low, hits_stop):
    # Signal ATR = (2 + 11 + 2 + 31) / 4 = 11.5. The open is 87,
    # not the signal close of 80, so the stop is 87 - 2.5 * 11.5 = 58.25.
    bars = intraday([100], [110], [110, 80, (87, 88, low, 81), (75, 82, 74, 81), 110])
    signals = strategy.generate_signals(bars, short_windows)

    assert signals.iloc[3] == 1
    assert signals.iloc[4] == (0 if hits_stop else 1)
    trades = backtest(bars, signals).trades
    assert trades.iloc[0].entry_price == 87
    if hits_stop:
        assert trades.iloc[0].exit_price == 75
        assert trades.iloc[0].exit_date == bars.index[5]


def test_time_stop_counts_ten_trading_sessions_starting_at_entry(strategy, short_windows):
    # Signal is on the preceding session's final bar. Two bars per holding
    # session and intervening weekends distinguish sessions from bars/days.
    bars = intraday([100], [110], [110, 80], *([[80, 80]] * 11))
    signals = strategy.generate_signals(bars, short_windows)
    entry, exit_trigger = 4, 4 + 9 * 2

    assert signals.iloc[entry - 1:exit_trigger].eq(1).all()
    assert signals.iloc[exit_trigger] == 0
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade.entry_date == bars.index[entry]
    assert trade.exit_date == bars.index[exit_trigger + 1]
    assert (bars["session"].iloc[exit_trigger] - bars["session"].iloc[entry]).days > 9


def test_empty_intraday_is_flat(strategy):
    bars = intraday([100]).iloc[:0]
    pd.testing.assert_series_equal(
        strategy.generate_signals(bars, strategy.default_params),
        pd.Series(index=bars.index, dtype=int),
    )


@pytest.mark.parametrize("invalid", ["daily", "15m"])
def test_rejects_other_timeframes(strategy, invalid):
    bars = intraday([100])
    if invalid == "daily":
        bars = bars.drop(columns="session")
    else:
        bars.attrs["timeframe"] = invalid
    with pytest.raises(ValueError, match="requires 60m or 4h"):
        strategy.generate_signals(bars, strategy.default_params)


def test_factory_plateau_grid(strategy):
    center = strategy.default_params
    variants = parameter_variants(center, strategy.primary_params)

    assert center == {
        "daily_ema": 100, "ema_window": 20, "atr_window": 20, "band_atr_mult": 2.0,
        "stop_atr_mult": 2.5, "max_hold_days": 10,
    }
    assert set(strategy.primary_params) == set(center)
    assert len({tuple(variant.values()) for variant in variants}) == len(variants) == 3**6 - 1
    assert center not in variants
    for key, value in center.items():
        axis = sorted({variant[key] for variant in variants if
                       all(variant[k] == v for k, v in center.items() if k != key)})
        assert axis == pytest.approx([0.8 * value, 1.2 * value])


def write_cli_fixture(path, timeframe="60m"):
    sessions = []
    for day in range(132):
        price = 1000 + day
        sessions.append([price, price - 25 if day % 7 == 5 else price, price, price])
    bars = intraday(*sessions, hour_step=1 if timeframe == "60m" else 4)
    bars.assign(source="synthetic fixture").drop(columns="session").to_csv(path)


@pytest.mark.parametrize("timeframe", ["60m", "4h"])
def test_cli_fixture_counts_current_grid_and_preserves_prior_trials(timeframe, tmp_path, capsys):
    path, output = tmp_path / "fixture.csv", tmp_path / "card.json"
    write_cli_fixture(path, timeframe)
    cli.main([
        "--strategy", "keltner_pullback", "--provider", "local", "--data-file", str(path),
        "--timeframe", timeframe, "--data-timeframe", timeframe, "--start", "2022-01-01",
        "--end", "2022-07-15", "--trials", "7", "--json-out", str(output),
    ])

    card = json.loads(output.read_text())
    assert card["strategy"] == "keltner_pullback"
    assert (card["timeframe"], card["bars"], card["sessions"]) == (timeframe, 528, 132)
    assert card["sources"] == {"synthetic fixture": 528}
    assert card["metrics"]["trade_count"] > 0
    assert card["metrics"]["plateau"]["neighbor_count"] == 728
    assert card["metrics"]["registered_trials"] == 7
    assert card["metrics"]["total_trials"] == 735
    assert card["gates"]["7_registered_trials"] == "pass"
    assert "across 132 sessions" in capsys.readouterr().out
