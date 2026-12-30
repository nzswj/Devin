import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory import cli
from mnq_factory.backtest import backtest
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies import CompressionBreakoutVwapPullback15m
from mnq_factory.strategy import get_strategy


def _bars(days, periods=32):
    days = [pd.Timestamp(day) for day in days]
    index = pd.DatetimeIndex([
        stamp for day in days
        for stamp in pd.date_range(day + pd.Timedelta(hours=9, minutes=30), periods=periods,
                                   freq="15min", tz=EXCHANGE_TZ)
    ]).tz_convert("UTC")
    close = np.arange(len(index), dtype=float) + 1000
    bars = pd.DataFrame({"open": close - 0.75, "high": close + 0.10, "low": close - 1, "close": close,
                         "volume": 10, "session": np.repeat(days, periods), "symbol": "MNQH2"}, index=index)
    bars.attrs.update(timeframe="15m", roll_dates=())
    return bars


def test_signals_do_not_read_future_prices():
    strategy = CompressionBreakoutVwapPullback15m()
    bars = _bars(pd.bdate_range("2022-01-03", periods=6))
    params = dict(strategy.default_params, trend_ema=20, channel=8, compression=2.0)
    targets = strategy.generate_signals(bars, params)
    split = 4 * 32
    assert targets.iloc[:split].eq(1).any()
    altered = bars.copy()
    altered.iloc[split:, altered.columns.get_indexer(["open", "high", "low", "close"])] *= 2
    pd.testing.assert_series_equal(targets.iloc[:split], strategy.generate_signals(altered, params).iloc[:split])
    pd.testing.assert_series_equal(targets.iloc[:split - 1], strategy.generate_signals(bars.iloc[:split], params).iloc[:-1])


def test_entry_does_not_depend_on_next_bar_availability(monkeypatch):
    strategy = CompressionBreakoutVwapPullback15m()
    bars = _bars(["2022-01-03"], periods=5)
    panel = pd.DataFrame({"compression_breakout": [0, 1, 0, 0, 0], "vwap_trend_pullback": 0,
                          "atr": 1.0, "ema": 1000.0}, index=bars.index)
    monkeypatch.setattr(strategy, "_indicators", lambda frame, _: panel.loc[frame.index])
    params = strategy.default_params
    full = strategy.generate_signals(bars, params)
    assert full.iloc[1] == 1
    for frame in (bars.drop(bars.index[2]), bars.iloc[:2]):
        pd.testing.assert_series_equal(strategy.generate_signals(frame, params).iloc[:2], full.iloc[:2])


def test_single_slot_stop_starts_at_actual_fill_and_exits_next_open(monkeypatch):
    strategy = CompressionBreakoutVwapPullback15m()
    bars = _bars(["2022-01-03"], periods=5)
    bars.loc[:, ["open", "high", "low", "close"]] = [
        [999, 1001, 998, 1000], [1050, 1051, 1048, 1049], [1049, 1051, 1046, 1048],
        [1043, 1046, 1042, 1044], [1045, 1048, 1044, 1046],
    ]
    panel = pd.DataFrame({"compression_breakout": [1, 0, 0, 0, 0], "vwap_trend_pullback": 1,
                          "atr": 1.0, "ema": 1000.0}, index=bars.index)
    monkeypatch.setattr(strategy, "_indicators", lambda *_: panel)
    targets = strategy.generate_signals(bars, strategy.default_params)
    assert targets.tolist() == [1, 1, 0, 0, 0]
    assert targets.isin((-1, 0, 1)).all() and targets.isin((0, 1)).all()
    trades = backtest(bars, targets).trades
    assert len(trades) == 1
    assert trades.loc[0, ["entry_date", "entry_price", "exit_date", "exit_price"]].tolist() == [
        bars.index[1], 1050, bars.index[3], 1043,
    ]


@pytest.mark.parametrize(("day", "checkpoint_bar"), [("2022-01-03", 24), ("2022-11-25", 12)])
def test_losing_trade_flattens_after_missing_carry_checkpoint(monkeypatch, day, checkpoint_bar):
    strategy = CompressionBreakoutVwapPullback15m()
    bars = _bars([day], periods=checkpoint_bar + 4)
    checkpoint, fallback, next_open = bars.index[checkpoint_bar:checkpoint_bar + 3]
    bars.loc[:, ["open", "high", "low", "close"]] = [1000.0, 1001.0, 998.0, 999.0]
    panel = pd.DataFrame({"compression_breakout": 0, "vwap_trend_pullback": 0,
                          "atr": 1.0, "ema": 1000.0}, index=bars.index)
    panel.iloc[0, 0] = 1
    monkeypatch.setattr(strategy, "_indicators", lambda frame, _: panel.loc[frame.index])

    for missing, expected_flat, expected_fill in (
        ([], checkpoint, fallback), ([checkpoint], fallback, next_open),
    ):
        frame = bars.drop(missing)
        targets = strategy.generate_signals(frame, strategy.default_params)
        assert targets.loc[targets.index < expected_flat].eq(1).all()
        assert targets.loc[expected_flat:].eq(0).all()
        trades = backtest(frame, targets).trades
        assert trades["exit_date"].tolist() == [expected_fill]


def test_roll_blackout_is_scheduled_and_resets_indicators(monkeypatch):
    strategy = CompressionBreakoutVwapPullback15m()
    bars = _bars(["2022-03-10", "2022-03-11", "2022-03-14", "2022-03-15"])
    switch = 64
    bars.iloc[switch:, bars.columns.get_loc("symbol")] = "MNQM2"
    bars.attrs["roll_dates"] = ["2022-03-13"]
    params = dict(strategy.default_params, trend_ema=20)
    indicators = strategy._indicators(bars, params)
    assert indicators["atr"].iloc[switch - 1] > 0 and indicators["ema"].iloc[switch - 1] > 0
    assert indicators[["atr", "ema"]].iloc[switch].isna().all()
    forced = indicators.assign(compression_breakout=1, vwap_trend_pullback=0, atr=1.0)
    monkeypatch.setattr(strategy, "_indicators", lambda frame, _: forced.loc[frame.index])
    targets = strategy.generate_signals(bars, params)
    assert targets.iloc[:31].eq(1).any() and targets.iloc[31:96].eq(0).all()
    assert targets.iloc[96:].eq(1).any()
    pd.testing.assert_series_equal(targets.iloc[:switch], strategy.generate_signals(bars.iloc[:switch], params))
    bars.attrs["roll_dates"] = ()
    with pytest.raises(ValueError, match="outside the configured roll blackout"):
        strategy.generate_signals(bars, params)


def test_missing_roll_dates_and_symbols_are_rejected():
    strategy = CompressionBreakoutVwapPullback15m()
    bars = _bars(["2022-01-03"])
    with pytest.raises(ValueError, match="dated contract symbols"):
        strategy.generate_signals(bars.drop(columns="symbol"), strategy.default_params)
    del bars.attrs["roll_dates"]
    with pytest.raises(ValueError, match="explicit roll dates"):
        strategy.generate_signals(bars, strategy.default_params)


def test_registry_cli_gzip_and_plateau(tmp_path):
    strategy = get_strategy(CompressionBreakoutVwapPullback15m.name)
    assert isinstance(strategy, CompressionBreakoutVwapPullback15m)
    variants = parameter_variants(strategy.default_params, strategy.primary_params)
    assert len(variants) == 80
    assert sum(sum(v[key] != strategy.default_params[key] for key in strategy.primary_params) == 1 for v in variants) == 8
    bars = _bars(pd.bdate_range("2022-01-03", periods=4), periods=3).drop(columns="session")
    path, roll, output = (tmp_path / name for name in ("bars.csv.gz", "roll.csv", "score.json"))
    bars.rename_axis("ts").to_csv(path)
    pd.DataFrame({"ts": ["2022-01-03"], "symbol": ["MNQH2"]}).to_csv(roll, index=False)
    cli.main(["--strategy", strategy.name, "--provider", "local", "--data-file", str(path), "--roll-dates", str(roll),
              "--data-timeframe", "15m", "--timeframe", "15m", "--start", "2022-01-01", "--end", "2022-01-10",
              "--trials", "40", "--json-out", str(output)])
    card = json.loads(output.read_text())
    assert (card["strategy"], card["bars"], card["timeframe"]) == (strategy.name, 12, "15m")
    assert card["metrics"]["total_trials"] == 120
    assert card["metrics"]["trade_count"] == 0
