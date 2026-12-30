import pandas as pd
import pytest

from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.macro_trend_60m import MacroTrend60mStrategy
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave15_macro_trend_60m as wave


DAY = "2023-07-11"
CONFIG = MacroTrend60mStrategy(12, 1.5, 2., 3.)


def _ts(clock, day=DAY):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def _minutes(day=DAY):
    previous = (pd.Timestamp(day) - pd.Timedelta(days=1)).date()
    index = pd.date_range(_ts("18:00", previous), _ts("16:45", day), freq="min")
    return pd.DataFrame(dict(open=1000., high=1000.25, low=999.75, close=1000., volume=1,
                             session=pd.Timestamp(day), symbol="U3"), index=index)


def _breakout(raw, clock, side):
    extreme = "high" if side == 1 else "low"
    raw.loc[_ts(clock), [extreme, "close"]] = 1000. + 2 * side


def test_donchian_uses_preceding_globex_bars_and_current_close_only():
    raw = _minutes()
    raw.loc[_ts("04:30"), "high"] = 1003.
    _breakout(raw, "08:59", 1)
    _breakout(raw, "10:59", -1)
    raw.loc[_ts("10:59"), "low"] = 990.
    hourly = aggregate_minutes(raw, "60m")
    orders, atr = CONFIG.prepare(hourly)
    assert orders.entries.at[_ts("08:00")] == 0
    assert orders.entries.at[_ts("10:00")] == -1
    assert orders.risk_points.at[_ts("10:00")] == pytest.approx(1.5 * atr.at[_ts("10:00")])
    prefix = hourly.loc[:_ts("10:00")]
    prefix_orders, prefix_atr = CONFIG.prepare(prefix)
    pd.testing.assert_series_equal(prefix_orders.entries, orders.entries.loc[prefix.index])
    pd.testing.assert_series_equal(prefix_atr, atr.loc[prefix.index])


def test_60m_alignment_fills_next_hour_and_flattens_on_raw_1640_open():
    raw = _minutes()
    _breakout(raw, "07:59", -1)
    _breakout(raw, "08:59", 1)
    raw.loc[_ts("16:40"), ["open", "high"]] = 1000.50
    hourly = aggregate_minutes(raw, "60m")
    orders, _ = CONFIG.prepare(hourly)
    assert orders.entries.at[_ts("07:00")] == 0
    assert orders.entries.at[_ts("08:00")] == 1
    trades = CONFIG.replay(raw, hourly, ()).trades
    assert trades["entry_date"].tolist() == [_ts("09:00")]
    assert trades["exit_date"].tolist() == [_ts("16:40")]
    assert trades["exit_price"].tolist() == [1000.50]


def test_missing_next_hour_does_not_shift_entry_to_nonconsecutive_bucket():
    raw = _minutes()
    _breakout(raw, "08:59", 1)
    raw = raw.loc[~raw.index.to_series().between(_ts("09:00"), _ts("09:59"))]
    assert CONFIG.replay(raw, aggregate_minutes(raw, "60m"), ()).trades.empty


def test_signal_window_and_exclusive_fill_cutoff():
    raw = _minutes()
    _breakout(raw, "13:59", 1)
    _breakout(raw, "14:59", -1)
    hourly = aggregate_minutes(raw, "60m")
    orders, _ = CONFIG.prepare(hourly)
    assert orders.entries.at[_ts("13:00")] == 1
    assert orders.entries.at[_ts("14:00")] == 0
    assert CONFIG.replay(raw, hourly, ()).trades.empty


def test_benchmark_cap_rejects_rather_than_clamps_oversized_stop():
    raw = _minutes()
    _breakout(raw, "08:59", 1)
    hourly = aggregate_minutes(raw, "60m")
    oversized = MacroTrend60mStrategy(12, 200., 2., 3.)
    orders, _ = oversized.prepare(hourly)
    assert orders.entries.at[_ts("08:00")] == 1
    assert orders.risk_points.at[_ts("08:00")] * 2 > 1000. * 2 * .20 * .025
    assert oversized.replay(raw, hourly, ()).trades.empty
    assert len(CONFIG.replay(raw, hourly, ()).trades) == 1


def test_first_net_loss_blocks_further_session_fills():
    raw = _minutes()
    _breakout(raw, "08:59", 1)
    raw.loc[_ts("09:01"), "low"] = 998.
    _breakout(raw, "10:59", -1)
    raw.loc[_ts("10:59"), ["low", "close"]] = 997.
    hourly = aggregate_minutes(raw, "60m")
    orders, _ = CONFIG.prepare(hourly)
    assert orders.entries.at[_ts("10:00")] == -1
    trades = CONFIG.replay(raw, hourly, ()).trades
    assert trades["exit_date"].tolist() == [_ts("09:01")]
    assert trades["net_pnl"].iloc[0] < 0


def test_invalid_config_and_timeframe():
    with pytest.raises(ValueError, match="lookback"):
        MacroTrend60mStrategy(0, 1.5, 2., 3.)
    with pytest.raises(ValueError, match="reward_r"):
        MacroTrend60mStrategy(12, 1.5, 2., float("nan"))
    with pytest.raises(ValueError, match="60m Globex"):
        CONFIG.prepare(aggregate_minutes(_minutes(), "30m"))


def _passing_metrics():
    metrics = {name: threshold for name, _, threshold, _, _ in wave.IS_BARS}
    metrics.update(total_trials=357, without_best_year=.1, years_elapsed=4, includes_2020_and_2022=True,
                   stress_net_usd=1., trimmed={"pf": 1.15, "net_usd": 1.})
    return metrics


@pytest.mark.parametrize("passes", [False, True])
def test_preregister_all_ten_and_gate_certification(tmp_path, monkeypatch, passes):
    raw = pd.concat([_minutes(str(day)) for day in wave.IS])
    hourly = aggregate_minutes(raw, "60m")
    ledger = TrialLedger(tmp_path / "ledger.json")
    report = tmp_path / "card.md"
    monkeypatch.setattr(wave, "_load_is", lambda _: (raw, hourly, ()))
    seen, locked = [], []

    def replay(*args):
        assert ledger.total_trials == 357
        assert ledger.wave_trials(wave.WAVE) == 10

    def summarize(*args, **kwargs):
        seen.append(1)
        metrics = _passing_metrics()
        metrics["return_drawdown"] = float(len(seen))
        if not passes or len(seen) not in (3, 4):
            metrics["trimmed"]["pf"] = 1.149
        return metrics

    def certify(root, supplied_ledger, trial, *args):
        assert passes
        assert supplied_ledger.total_trials == 357 and len(seen) == 10
        locked.append(trial)
        return "Certification invoked.\n"

    monkeypatch.setattr(MacroTrend60mStrategy, "replay", replay)
    monkeypatch.setattr(wave, "summarize_backtests", summarize)
    monkeypatch.setattr(wave, "_certification", certify)
    monkeypatch.setattr(wave, "_load_holdout", lambda _: pytest.fail("Unexpected OOS load"))
    wave.run(tmp_path, report, ledger)
    assert len(seen) == 10
    assert locked == ([4] if passes else [])
    assert ("Failed V1.2 IS Gate — OOS Sealed" in report.read_text()) is not passes
    assert ledger.wave_trials(wave.wave14.WAVE) == 10
    assert ledger.wave_trials(wave.wave14.PLATEAU_WAVE) == 14
    assert ledger.wave_trials(wave.PLATEAU_WAVE) == 0
    assert not list(tmp_path.glob("*oos-lock*"))


@pytest.mark.parametrize(("dsr", "pf"), [(.79, 1.4), (.8, 1.29)])
def test_certification_keeps_oos_sealed_if_audited_is_fails(tmp_path, monkeypatch, dsr, pf):
    raw = _minutes()
    hourly = aggregate_minutes(raw, "60m")
    ledger = TrialLedger(tmp_path / "ledger.json")
    ledger.seed_if_empty(wave.history())
    ledger.record_wave(wave.WAVE, CONFIG.name, 10, wave_limit=10)
    result = CONFIG.replay(raw, hourly, ())
    monkeypatch.setattr(wave, "deflated_sharpe", lambda _, total: dsr if total == 365 else pytest.fail("Wrong M"))
    monkeypatch.setattr(wave, "profit_factor", lambda _: pf)
    monkeypatch.setattr(wave, "_load_holdout", lambda _: pytest.fail("Unexpected OOS load"))
    text = wave._certification(tmp_path, ledger, 1, CONFIG, _passing_metrics(), (result,), raw, hourly, ())
    assert "Failed V1.2 IS Gate — OOS Sealed" in text
    assert ("parameter_plateau" if pf < 1.30 else "dsr") in text
    assert ledger.total_trials == 365
    assert ledger.wave_trials(wave.PLATEAU_WAVE) == 8
    assert not list(tmp_path.glob("*oos-lock*"))
