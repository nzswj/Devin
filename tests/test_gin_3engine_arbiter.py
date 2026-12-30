from dataclasses import replace
import gzip

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.backtest import BacktestResult
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.gin_3engine_arbiter import G, I, N, GIN3EngineArbiter1m, GINSignals
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave18_gin_3engine_arbiter as wave


def _stamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def _frame(day, freq, start="09:30", end="16:45", level=1000.):
    return pd.DataFrame(dict(open=level, high=level + 2, low=level - 2, close=level, volume=1,
                             session=pd.Timestamp(day), symbol="MNQH0", source="synthetic"),
                        index=pd.date_range(_stamp(day, start), _stamp(day, end), freq=freq))


@pytest.mark.parametrize("side", (1, -1))
def test_clean_sheet_signals_fire_in_both_directions_and_preserve_is_prefix(side):
    days = pd.bdate_range("2020-01-06", periods=17).strftime("%Y-%m-%d")
    day = days[-2]
    prefix = pd.concat([_frame(d, "5min", level=1000. + k) for k, d in enumerate(days[:-1])])
    prefix.attrs["timeframe"] = "5m"
    for clock, values in {
        "09:30": (1020, 1025, 1019, 1024),
        "09:55": (1024, 1024.5, 1023.5, 1024),
        "10:00": (1024, 1032, 1023, 1031),
        "10:25": (1019, 1025, 1017, 1024),
    }.items():
        prefix.loc[_stamp(day, clock), ["open", "high", "low", "close"]] = values
    if side == -1:
        prefix[["open", "high", "low", "close"]] = 2000 - prefix[["open", "low", "high", "close"]].to_numpy()
    future = _frame(days[-1], "5min", level=1300.)
    future["symbol"] = "MNQM0"
    whole = pd.concat([prefix, future])
    whole.attrs["timeframe"] = "5m"
    config = GIN3EngineArbiter1m(g_drive_atr=.60, n_trend_atr=.20, n_pb_atr=1.)
    sealed = config.prepare(prefix)
    replayed = config.prepare(whole)
    assert sealed.bars is prefix
    for name, clock in ((G, "09:30"), (I, "10:00"), (N, "10:25")):
        assert sealed.orders[name].entries.loc[_stamp(day, clock)] == side
        pd.testing.assert_series_equal(sealed.orders[name].entries, replayed.orders[name].entries.loc[prefix.index])
        pd.testing.assert_series_equal(sealed.orders[name].risk_points,
                                       replayed.orders[name].risk_points.loc[prefix.index])


def test_risk_router_enforces_shared_halt_cap_flat_and_roll_blackout():
    a, b, c = ("2020-01-06", "2020-01-07", "2020-01-08")
    minutes = pd.concat([_frame(day, "min") for day in (a, b, c)])
    minutes[["high", "low"]] = (1000.25, 999.75)
    minutes.loc[_stamp(a, "09:36"), "low"] = 998.5
    bars = aggregate_minutes(minutes, "5m")
    orders = {}
    for name, requests in {
        G: [(a, "09:30", 1.), (b, "09:30", 4.001), (c, "09:30", 1.)],
        I: [(a, "09:55", 1.), (b, "09:55", 4.)],
        N: [(b, "14:25", 1.)],
    }.items():
        entries, risk = pd.Series(0, index=bars.index), pd.Series(np.nan, index=bars.index)
        for day, clock, points in requests:
            entries.loc[_stamp(day, clock)] = 1
            risk.loc[_stamp(day, clock)] = points
        orders[name] = EngineOrders(entries, risk, None)
    result = GIN3EngineArbiter1m().replay(minutes, GINSignals(bars, orders, pd.Series(2., index=bars.index)), [c])
    assert result.trade_engines == (G, I)
    assert result.trades.entry_date.tolist() == [_stamp(a, "09:35"), _stamp(b, "10:00")]
    assert result.trades.exit_date.tolist() == [_stamp(a, "09:36"), _stamp(b, "16:40")]
    assert result.trades.exit_price.iloc[0] == 998.75


def test_empty_signals_and_bad_parameters():
    day = "2020-01-06"
    minutes = _frame(day, "min")
    bars = aggregate_minutes(minutes, "5m")
    config = GIN3EngineArbiter1m()
    assert config.replay(minutes, config.prepare(bars), ()).trades.empty
    with pytest.raises(ValueError, match="max_stop_pct_of_B"):
        replace(config, max_stop_pct_of_B=.0201)
    with pytest.raises(ValueError, match="i_nr_ratio"):
        replace(config, i_nr_ratio=.60)
    with pytest.raises(ValueError, match="5m"):
        config.prepare(minutes)


def test_is_reader_stops_at_cutoff_before_parsing_invalid_oos_bytes(tmp_path):
    path = tmp_path / "prices.csv.gz"
    with gzip.open(path, "wb") as output:
        output.write(b"ts,open\n2023-12-29 21:59:00,1000\n2024-01-02 14:30:00,\xff\n")
    provider = wave.SealedISProvider(path, "5m")
    assert provider.load(*wave.IS)["open"].tolist() == [1000]
    with pytest.raises(ValueError, match="fixed Wave 18 IS"):
        provider.load(*wave.OOS)


def _empty_replay(minutes, bars, rolls):
    return GIN3EngineArbiter1m().replay(minutes, GIN3EngineArbiter1m().prepare(bars), rolls)


def _unlocked_fixture(monkeypatch, passed):
    days = pd.to_datetime(["2020-01-02", "2021-01-04", "2022-01-03", "2023-12-29"]).strftime("%Y-%m-%d")
    minutes = pd.concat([_frame(day, "min") for day in days])
    bars = aggregate_minutes(minutes, "5m")
    result = _empty_replay(minutes, bars, ())
    assert isinstance(result, BacktestResult) and result.trades.empty
    opened = []

    def load(root, holdout=False):
        opened.append(holdout)
        assert not holdout
        return minutes, bars, ()

    monkeypatch.setattr(wave, "_load", load)
    monkeypatch.setattr(wave, "_replay", lambda *args: (result, result))
    real_summarize = wave.summarize_backtests

    def summarize(*args, **kwargs):
        metrics = real_summarize(*args, **kwargs)
        if passed:
            metrics.update(annual_return=.30, return_drawdown=2., pf=1.8, stress_pf=1.5, sharpe=1.2,
                           dsr=.9, trade_count=300, trade_cost_multiple=5., profitable_year_fraction=1.,
                           without_best_year=.4, stress_net_usd=100.)
            metrics["trimmed"].update(pf=1.3, net_usd=50.)
        return metrics

    monkeypatch.setattr(wave, "summarize_backtests", summarize)
    return opened


@pytest.mark.parametrize("passed", (False, True))
def test_gate_seals_oos_after_quantitative_or_plateau_failure(tmp_path, monkeypatch, passed):
    opened = _unlocked_fixture(monkeypatch, passed)
    plateaus = []

    def plateau(ledger, trial, config, *data):
        plateaus.append(trial)
        return dict(isolated=True, fraction_pf_130=0.), []

    monkeypatch.setattr(wave, "_plateau", plateau)
    monkeypatch.setattr(wave, "deflated_sharpe", lambda *args: .9)
    ledger = TrialLedger(tmp_path / "ledger.json")
    report = tmp_path / "report.md"
    wave.run(tmp_path, report, ledger)
    assert opened == [False]
    assert plateaus == ([1] if passed else [])
    assert "OOS remained sealed" in report.read_text()
    assert ledger.total_trials == 387
    assert ledger.wave_trials("wave17-mtf-4sleeve-arbiter-plateau") == 4
    with pytest.raises(ValueError, match="cannot be replayed"):
        wave.run(tmp_path, report, ledger)


def test_certification_reserves_lock_before_opening_holdout(tmp_path, monkeypatch):
    ledger = TrialLedger(tmp_path / "ledger.json")
    lock = tmp_path / "ledger.json.wave18-oos-lock.json"
    opened = []

    def load(root, holdout=False):
        assert holdout and lock.exists()
        opened.append(holdout)
        raise RuntimeError("synthetic loading error")

    monkeypatch.setattr(wave, "_load", load)
    args = (tmp_path, ledger, 1, GIN3EngineArbiter1m(), None, None, None, None)
    with pytest.raises(RuntimeError, match="synthetic loading error"):
        wave._certify(*args)
    with pytest.raises(FileExistsError):
        wave._certify(*args)
    assert opened == [True]
