from datetime import date
import json
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mnq_factory import cli
from mnq_factory.backtest import Costs, backtest
from mnq_factory.intraday import DatabentoProvider, LocalFileProvider, fetch_intraday
from mnq_factory.metrics import out_of_sample, yearly_capital
from mnq_factory.scorecard import score
from mnq_factory.strategies import BaselineDonchian
from mnq_factory.strategies.vol_channel_breakout import VolChannelBreakout


def minute_history(timestamps, prices=None):
    if prices is None:
        prices = np.arange(len(timestamps), dtype=float) + 100
    return pd.DataFrame({
        "timestamp": timestamps, "open": prices, "high": prices + 2,
        "low": prices - 1, "close": prices + 1, "volume": 2,
    })


@pytest.mark.parametrize(("timeframe", "utc_hours", "opens", "volumes"), [
    ("15m", ["22:00", "22:15", "23:00", "02:00"], [100, 103, 104, 105], [6, 2, 2, 2]),
    ("60m", ["22:00", "23:00", "02:00"], [100, 104, 105], [8, 2, 2]),
    ("4h", ["22:00", "02:00"], [100, 105], [10, 2]),
])
def test_et_csv_aggregation(timeframe, utc_hours, opens, volumes, tmp_path):
    path = tmp_path / "finz.csv"
    rows = minute_history([
        "2022-03-13 18:00", "2022-03-13 18:01", "2022-03-13 18:14",
        "2022-03-13 18:15", "2022-03-13 19:00", "2022-03-13 22:00",
    ])
    rows.rename(columns={"timestamp": "DateTime", "open": "Open", "volume": "Volume"}).to_csv(path, index=False)
    bars = fetch_intraday(LocalFileProvider(path), date(2022, 3, 14), date(2022, 3, 14), timeframe)
    assert bars.index.strftime("%H:%M").tolist() == utc_hours
    assert bars.open.tolist() == opens
    assert bars.volume.tolist() == volumes
    assert bars.iloc[0][["high", "low", "close"]].tolist() == [100 + volumes[0] / 2 + 1, 99, 100 + volumes[0] / 2]
    assert bars.session.tolist() == [pd.Timestamp("2022-03-14")] * len(opens)
    assert bars.attrs["timeframe"] == timeframe


def test_parquet_session_boundaries_and_dst(tmp_path):
    path = tmp_path / "local.parquet"
    minute_history(pd.to_datetime([
        "2022-03-11 21:59Z", "2022-03-11 22:00Z", "2022-03-11 23:00Z",
        "2022-03-13 21:59Z", "2022-03-13 22:00Z",
        "2022-03-14 20:59Z", "2022-03-14 21:00Z", "2022-03-14 22:00Z",
    ], utc=True)).set_index("timestamp").to_parquet(path)
    bars = fetch_intraday(LocalFileProvider(path), date(2022, 3, 11), date(2022, 3, 15), "4h")
    assert bars.index.strftime("%a %H:%M").tolist() == ["Fri 19:00", "Sun 22:00", "Mon 18:00", "Mon 22:00"]
    assert bars.session.dt.strftime("%F").tolist() == ["2022-03-11", "2022-03-14", "2022-03-14", "2022-03-15"]
    assert bars.close.tolist() == [101, 105, 106, 108]
    assert bars.attrs["filtered_out_of_session"] == 4


def test_local_csv_normalizes_mixed_dst_offset_formats(tmp_path):
    path = tmp_path / "offsets.csv"
    minute_history([
        "2022-01-02 18:00:00-05", "2022-01-02 19:00:00-0500",
        "2022-07-10T18:00:00-04", "2022-07-10T19:00:00-04:00",
        "2022-07-11T00:00:00+00", "2022-07-11T01:00:00Z",
    ]).to_csv(path, index=False)
    bars = fetch_intraday(LocalFileProvider(path, timezone="UTC"),
                          date(2022, 1, 1), date(2022, 7, 11), "60m")
    assert bars.index.strftime("%m-%d %H:%M").tolist() == [
        "01-02 23:00", "01-03 00:00", "07-10 22:00",
        "07-10 23:00", "07-11 00:00", "07-11 01:00",
    ]
    assert bars.session.dt.strftime("%F").tolist() == ["2022-01-03"] * 2 + ["2022-07-11"] * 4


def test_local_csv_normalizes_hour_only_offsets(tmp_path):
    path = tmp_path / "hour-only.csv"
    minute_history([
        "2022-01-02T18-05", "2022-07-10T18:00:00-04",
        "2022-07-11T00Z",
    ]).to_csv(path, index=False)
    bars = fetch_intraday(LocalFileProvider(path), date(2022, 1, 1), date(2022, 7, 11), "60m")
    assert bars.index.strftime("%m-%d %H:%M").tolist() == ["01-02 23:00", "07-10 22:00", "07-11 00:00"]
    assert bars.session.dt.strftime("%F").tolist() == ["2022-01-03", "2022-07-11", "2022-07-11"]


def test_preaggregated_and_invalid_input(tmp_path):
    path = tmp_path / "pre.csv"
    raw = minute_history(["2022-03-13T18:00:00-04:00", "2022-03-13T19:00:00-04:00"])
    raw.to_csv(path, index=False)
    day = date(2022, 3, 14)
    p = LocalFileProvider(path, "60m")
    bars = fetch_intraday(p, day, day, "60m")
    assert bars.open.tolist() == [100, 101]
    assert fetch_intraday(p, day, day, "4h").volume.tolist() == [4]
    with pytest.raises(ValueError, match="cannot upsample"):
        fetch_intraday(p, day, day, "15m")
    with pytest.raises(ValueError, match="no intraday bars"):
        fetch_intraday(p, date(2022, 3, 10), date(2022, 3, 10), "60m")
    pd.concat([raw, raw]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="unique"):
        fetch_intraday(p, day, day, "60m")
    raw.assign(timestamp=["2022-03-13 18:01", "2022-03-13 19:00"]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="aligned"):
        fetch_intraday(p, day, day, "60m")
    raw.assign(low=0).to_csv(path, index=False)
    with pytest.raises(ValueError, match="positive"):
        fetch_intraday(p, day, day, "60m")


def test_gzipped_minute_history_preserves_symbol_and_splits_roll_bucket(tmp_path):
    path = tmp_path / "history.csv.gz"
    timestamps = pd.date_range("2026-03-16 00:00Z", periods=8, freq="min")
    minute_history(timestamps, np.array([100, 101, 102, 200, 201, 202, 203, 204])).assign(
        symbol=["MNQH6"] * 3 + ["MNQM6"] * 5, instrument_id=1,
    ).to_csv(path, index=False)
    day = date(2026, 3, 16)
    provider = LocalFileProvider(path)
    minute = fetch_intraday(provider, day, day, "1m")
    assert minute.index.tolist() == timestamps.tolist()
    assert minute.symbol.tolist() == ["MNQH6"] * 3 + ["MNQM6"] * 5
    assert minute.attrs["roll_jumps"] == 1
    five = fetch_intraday(provider, day, day, "5m")
    assert five.index.tolist() == timestamps[[0, 3, 5]].tolist()
    assert five.symbol.tolist() == ["MNQH6", "MNQM6", "MNQM6"]
    assert five.attrs["roll_jumps"] == 1
    assert five[["open", "high", "low", "close", "volume"]].values.tolist() == [
        [100, 104, 99, 103, 6], [200, 203, 199, 202, 4], [202, 206, 201, 205, 6],
    ]
    card = score(five, BaselineDonchian())
    assert card.to_dict()["roll_jumps"] == 1
    assert card.to_dict()["roll_gaps_in_pnl"] is False
    assert "Roll gaps are excluded from execution P&L" in card.format_markdown()


def test_gzipped_five_minute_input_supports_native_and_coarser_bars(tmp_path):
    path = tmp_path / "five.csv.gz"
    timestamps = pd.date_range("2026-03-16 00:00Z", periods=3, freq="5min")
    minute_history(timestamps).assign(symbol="MNQH6").to_csv(path, index=False)
    day = date(2026, 3, 16)
    provider = LocalFileProvider(path, "5m")
    assert fetch_intraday(provider, day, day, "5m").attrs["roll_jumps"] == 0
    assert fetch_intraday(provider, day, day, "15m").volume.tolist() == [6]
    with pytest.raises(ValueError, match="cannot upsample"):
        fetch_intraday(provider, day, day, "1m")


def test_vol_channel_scores_mid_bucket_roll_without_moving_contract_prices(tmp_path):
    path = tmp_path / "mid-roll.csv"
    timestamps = pd.date_range("2026-03-16 14:00Z", periods=30, freq="min")
    minute_history(timestamps).assign(symbol=["old"] * 7 + ["new"] * 23).to_csv(path, index=False)
    day = date(2026, 3, 16)
    bars = fetch_intraday(LocalFileProvider(path), day, day, "15m")
    assert bars.index.tolist() == timestamps[[0, 7, 15]].tolist()
    assert bars.symbol.tolist() == ["old", "new", "new"]
    assert bars.open.tolist() == [100, 107, 115]
    assert bars.close.tolist() == [107, 115, 130]
    assert score(bars, VolChannelBreakout()).to_dict()["roll_jumps"] == 1
    with pytest.raises(ValueError, match="15m-aligned"):
        VolChannelBreakout().generate_signals(bars.assign(symbol="old"), VolChannelBreakout.default_params)


def test_databento_requests_continuous_symbols_and_caches(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABENTO_API_KEY", "fixture-only-key")
    calls = []

    def request(**kwargs):
        calls.append(kwargs)
        start = "2019-05-03T20:59Z" if len(calls) == 1 else "2019-05-05T22:00Z"
        frame = minute_history(pd.to_datetime([start], utc=True)).set_index("timestamp")
        frame.index.name = "ts_event"
        frame["instrument_id"] = 123 + len(calls)
        return SimpleNamespace(to_df=lambda: frame)

    def historical(key):
        assert key == "fixture-only-key"
        return SimpleNamespace(timeseries=SimpleNamespace(get_range=request))

    monkeypatch.setitem(sys.modules, "databento", SimpleNamespace(Historical=historical))
    start, end = date(2019, 5, 3), date(2019, 5, 6)
    provider = DatabentoProvider(tmp_path)
    bars = fetch_intraday(provider, start, end, "60m")
    assert [call["symbols"] for call in calls] == [["NQ.v.0"], ["MNQ.v.0"]]
    assert all((c["dataset"], c["schema"], c["stype_in"]) == ("GLBX.MDP3", "ohlcv-1m", "continuous") for c in calls)
    assert calls[0]["start"] == pd.Timestamp("2019-05-02T22:00Z")
    assert calls[0]["end"] == calls[1]["start"] == pd.Timestamp("2019-05-05T22:00Z")
    assert calls[1]["end"] == pd.Timestamp("2019-05-06T21:00Z")
    assert bars.session.dt.strftime("%F").tolist() == ["2019-05-03", "2019-05-06"]
    assert bars.source.tolist() == ["Databento NQ.v.0", "Databento MNQ.v.0"]
    assert bars.attrs["instrument_switches"] == 1
    assert bars.attrs["roll_jumps"] == 1
    assert bars.instrument_id.tolist() == [124, 125]
    assert "Roll gaps are excluded from execution P&L" in score(bars, BaselineDonchian()).format_markdown()
    monkeypatch.delenv("DATABENTO_API_KEY")
    pd.testing.assert_frame_equal(fetch_intraday(provider, start, end, "60m"), bars)
    assert len(calls) == 2
    assert len(list(tmp_path.glob("*.parquet"))) == 1


def test_databento_configuration_and_errors(monkeypatch):
    day = date(2020, 1, 2)
    monkeypatch.delenv("DATABENTO_API_KEY", raising=False)
    with pytest.raises(ValueError, match="set DATABENTO_API_KEY"):
        DatabentoProvider().load(day, day)
    monkeypatch.setenv("DATABENTO_API_KEY", "fixture-only-key")
    monkeypatch.setitem(sys.modules, "databento", None)
    with pytest.raises(ValueError, match=r"mnq-factory\[databento\]"):
        DatabentoProvider().load(day, day)

    def fail(**kwargs):
        raise RuntimeError("fixture-only-key")

    client = SimpleNamespace(timeseries=SimpleNamespace(get_range=fail))
    monkeypatch.setitem(sys.modules, "databento", SimpleNamespace(Historical=lambda _: client))
    with pytest.raises(RuntimeError, match="download failed") as exc:
        DatabentoProvider().load(day, day)
    assert "fixture-only-key" not in str(exc.value)
    assert exc.value.__suppress_context__


def test_intraday_accounting_uses_session_closes_and_keeps_trade_timestamps(tmp_path):
    path = tmp_path / "local.csv"
    minute_history([
        "2021-12-30 18:00", "2021-12-31 16:00", "2022-01-02 18:00", "2022-01-03 16:00",
    ], np.array([100, 105, 111, 116])).to_csv(path, index=False)
    bars = fetch_intraday(LocalFileProvider(path), date(2021, 1, 1), date(2022, 1, 3), "60m")
    signals = pd.Series([1, 1, 1, 1], index=bars.index)
    baseline = backtest(bars, signals)
    assert baseline.daily_pnl.index.strftime("%F").tolist() == ["2021-12-31", "2022-01-03"]
    assert baseline.daily_pnl.tolist() == pytest.approx([0.88, 20.88])
    assert baseline.trades.exit_date.iloc[0] == bars.index[-1]
    assert baseline.trades.entry_date.iloc[0] == bars.index[1]
    assert baseline.daily_pnl.sum() == pytest.approx(baseline.trades.net_pnl.sum())
    assert backtest(bars, signals, Costs().doubled()).daily_pnl.sum() == pytest.approx(19.52)
    assert yearly_capital(bars).to_dict() == pytest.approx({2021: 40.0, 2022: 42.4})


def test_chronological_holdout_splits_complete_sessions(tmp_path):
    path = tmp_path / "uneven.csv"
    minute_history([
        "2022-01-02 18:00", "2022-01-02 19:00", "2022-01-02 20:00", "2022-01-02 21:00",
        "2022-01-03 18:00", "2022-01-04 18:00", "2022-01-04 19:00", "2022-01-05 18:00",
    ]).to_csv(path, index=False)
    bars = fetch_intraday(LocalFileProvider(path), date(2022, 1, 1), date(2022, 1, 6), "60m")
    signals = pd.Series(1, index=bars.index)
    result = out_of_sample(bars, signals, yearly_capital(bars), Costs(), .5, enforce_is_gate=False)
    assert result["in_sample"]["end"] == "2022-01-04"
    assert result["out_of_sample"]["start"] == "2022-01-05"
    assert result["out_of_sample"]["end"] == "2022-01-06"
    assert result["in_sample"]["trades"] == result["out_of_sample"]["trades"] == 1


def write_cli_fixture(path):
    times = pd.DatetimeIndex(np.concatenate([
        pd.date_range(pd.Timestamp(day) - pd.Timedelta(hours=6), periods=600, freq="min").to_numpy()
        for day in pd.bdate_range("2022-01-03", periods=20)
    ]))
    prices = 1000 + np.sin(np.arange(len(times)) / 900) * 150
    minute_history(times, prices).to_csv(path, index=False)


@pytest.mark.parametrize(("timeframe", "count"), [("15m", 800), ("30m", 400), ("60m", 200), ("4H", 60)])
def test_intraday_cli_fixture(timeframe, count, tmp_path, capsys):
    path = tmp_path / "minute.csv"
    write_cli_fixture(path)
    output = tmp_path / "card.json"
    cli.main(["--provider", "local", "--data-file", str(path), "--start", "2022-01-01",
              "--end", "2022-01-31", "--timeframe", timeframe, "--trials", "1", "--json-out", str(output)])
    card = json.loads(output.read_text())
    assert (card["timeframe"], card["bars"], card["sessions"]) == (timeframe.lower(), count, 20)
    assert card["start"] == "2022-01-03" and card["end"] == "2022-01-28"
    assert "across 20 sessions" in capsys.readouterr().out
    assert card["metrics"]["total_trials"] == 27
    if timeframe != "4H":
        assert card["metrics"]["trade_count"] > 0


def test_cli_requires_explicit_intraday_provider(capsys):
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--timeframe", "15m"])
    assert "intraday requires an explicit --provider" in capsys.readouterr().err
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--timeframe", "15m", "--provider", "local"])
    assert "--provider local requires --data-file" in capsys.readouterr().err
