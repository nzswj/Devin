from dataclasses import replace
from datetime import time
import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders, EngineSpec, SingleSlotArbiter
from mnq_factory.backtest import backtest_magnified
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes, dual_price_bars
from mnq_factory.stops import StagedStopConfig
from mnq_factory.strategies import Pr15Pr17LowCorrArbiter1m
from mnq_factory.strategies.pr15_pr17_low_corr_arbiter import BREAKOUT, MOMENTUM, PULLBACK
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave11_track1_pr15_pr17_arbiter as runner


def stamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def minutes(day, start="09:30", end="16:45", price=100.0, symbol="MNQH0"):
    index = pd.date_range(stamp(day, start), stamp(day, end), freq="min")
    frame = pd.DataFrame({
        "open": price, "high": price + 0.25, "low": price - 0.25, "close": price,
        "volume": 10, "session": pd.Timestamp(day), "symbol": symbol, "source": "fixture",
    }, index=index)
    frame.attrs["timeframe"] = "1m"
    return frame


def order(signals, requests=(), risk=10, reward=None, *, exit_rows=(), loser_rows=()):
    sides = pd.Series(0, index=signals.index)
    for row, side in requests:
        sides.loc[row] = side
    distances = pd.Series(float(risk), index=signals.index).where(sides.ne(0))
    return EngineOrders(sides, distances, reward, pd.Series(signals.index.isin(exit_rows), index=signals.index),
                        pd.Series(signals.index.isin(loser_rows), index=signals.index))


def test_cutoff_uses_delayed_actual_fill_and_flatten_is_independent_of_entry_gate():
    day = "2020-01-02"
    raw = minutes(day, start="15:45")
    raw = raw.drop(pd.date_range(stamp(day, "16:15"), stamp(day, "16:24"), freq="min"))
    raw.loc[stamp(day, "16:33"), "high"] = 106
    signals = aggregate_minutes(raw, "15m")
    config = Pr15Pr17LowCorrArbiter1m()
    orders = {
        BREAKOUT: order(signals, [(stamp(day, "15:45"), 1)]),
        PULLBACK: order(signals),
        MOMENTUM: order(signals, [(stamp(day, "16:00"), -1)]),
    }
    result = config.replay(raw, signals, orders, None, ())
    assert result.trade_engines == (BREAKOUT,)
    assert result.trades.loc[0, "entry_date"] == stamp(day, "16:00")
    assert result.trades.loc[0, "exit_date"] == stamp(day, "16:40")

    orders[BREAKOUT] = order(signals)
    blocked = config.replay(raw, signals, orders, None, ())
    assert blocked.trades.empty
    allowed = backtest_magnified(
        raw, signals, arbiter=SingleSlotArbiter([EngineSpec(MOMENTUM, 0)]),
        engine_orders={MOMENTUM: orders[MOMENTUM]},
        engine_stop_configs={MOMENTUM: StagedStopConfig()}, flatten_at=time(16, 40),
    )
    assert allowed.trades.loc[0, "entry_date"] == stamp(day, "16:25")


def test_no_fixed_target_and_owner_conditional_exit_uses_decision_close():
    day = "2020-01-02"
    raw = minutes(day, end="10:30")
    raw.loc[stamp(day, "09:46"), "high"] = 111
    raw.loc[stamp(day, "09:59"), ["low", "close"]] = 99
    raw.loc[stamp(day, "10:00"), ["open", "high", "low", "close"]] = [105, 105.25, 104.75, 105]
    signals = aggregate_minutes(raw, "15m")
    engine = order(signals, [(stamp(day, "09:30"), 1)], loser_rows=[stamp(day, "09:45")])

    def replay(orders):
        return backtest_magnified(
            raw, signals, arbiter=SingleSlotArbiter([EngineSpec(BREAKOUT, 0)]),
            engine_orders={BREAKOUT: orders}, staged_stop_config=StagedStopConfig(2, 0, 3, 1),
            flatten_at=time(16, 40),
        ).trades.iloc[0]

    no_limit = replay(engine)
    assert no_limit.exit_date == stamp(day, "10:00")
    assert no_limit.exit_price == 105
    limit = replay(replace(engine, reward_r=1))
    assert limit.exit_date == stamp(day, "09:46")
    assert limit.exit_price == 110


@pytest.mark.parametrize("exit_field", ["exit_rows", "loser_rows"])
def test_owner_exit_survives_missing_bucket_but_entry_does_not(exit_field):
    day = "2020-01-02"
    raw = minutes(day, end="10:45")
    raw = raw.drop(pd.date_range(stamp(day, "10:00"), stamp(day, "10:17"), freq="min"))
    raw.loc[stamp(day, "10:18"), ["open", "high", "low", "close"]] = [105, 105.25, 104.75, 105]
    signals = aggregate_minutes(raw, "15m")
    config = Pr15Pr17LowCorrArbiter1m()
    decision = stamp(day, "09:45")
    orders = {
        BREAKOUT: order(signals, [(stamp(day, "09:30"), 1)], **{exit_field: [decision]}),
        PULLBACK: order(signals),
        MOMENTUM: order(signals, [(decision, -1)]),
    }
    result = config.replay(raw, signals, orders, None, ())
    assert result.trade_engines == (BREAKOUT,)
    assert result.trades.loc[0, "exit_date"] == stamp(day, "10:18")
    assert result.trades.loc[0, "exit_price"] == 105
    orders[BREAKOUT] = order(signals)
    assert config.replay(raw, signals, orders, None, ()).trades.empty


@pytest.mark.parametrize("fast_owner", [BREAKOUT, MOMENTUM])
def test_owner_specific_stops_tighten_for_next_minute_only(fast_owner):
    day = "2020-01-02"
    raw = minutes(day, end="10:15")
    raw.loc[stamp(day, "09:45"), ["high", "low"]] = [111, 98]
    raw.loc[stamp(day, "09:46"), "low"] = 99
    signals = aggregate_minutes(raw, "15m")
    result = backtest_magnified(
        raw, signals, arbiter=SingleSlotArbiter([EngineSpec(BREAKOUT, 0), EngineSpec(MOMENTUM, 1)]),
        engine_orders={name: order(signals, [(stamp(day, "09:30"), 1)] if name == BREAKOUT else ())
                       for name in (BREAKOUT, MOMENTUM)},
        staged_stop_config=StagedStopConfig(2, 0, 4, 1),
        engine_stop_configs={fast_owner: StagedStopConfig(1, 0, 2, 1)}, flatten_at=time(16, 40),
    )
    expected_exit = "09:46" if fast_owner == BREAKOUT else "10:15"
    assert result.trades.loc[0, "exit_date"] == stamp(day, expected_exit)


def test_group_halts_other_engine_after_loss_resets_next_day_and_respects_blackout():
    first, second = "2020-01-02", "2020-01-03"
    raw = pd.concat([minutes(first, end="10:45"), minutes(second, end="10:45")])
    raw.loc[stamp(first, "09:45"), "low"] = 98
    signals = aggregate_minutes(raw, "15m")
    config = Pr15Pr17LowCorrArbiter1m()
    orders = {
        BREAKOUT: order(signals, [(stamp(first, "09:30"), 1)], risk=1),
        PULLBACK: order(signals),
        MOMENTUM: order(signals, [(stamp(first, "10:00"), 1), (stamp(second, "10:00"), 1)]),
    }
    result = config.replay(raw, signals, orders, None, ())
    assert result.trade_engines == (BREAKOUT, MOMENTUM)
    assert result.trades.loc[0, "net_pnl"] < 0
    assert result.trades.loc[1, "entry_date"] == stamp(second, "10:15")
    blackout = config.replay(raw, signals, orders, None, [pd.Timestamp(first).date()])
    assert blackout.trade_engines == (MOMENTUM,)
    assert blackout.trades.loc[0, "entry_date"] == stamp(second, "10:15")


def test_pr15_suborders_share_one_daily_fill_even_after_a_winner():
    day = "2020-01-02"
    raw = minutes(day, end="11:00")
    raw.loc[stamp(day, "10:00"), ["open", "high", "low", "close"]] = [110, 110.25, 109.75, 110]
    signals = aggregate_minutes(raw, "15m")
    orders = {
        BREAKOUT: order(signals, [(stamp(day, "09:30"), 1)], exit_rows=[stamp(day, "09:45")]),
        PULLBACK: order(signals, [(stamp(day, "10:15"), 1)]),
        MOMENTUM: order(signals, [(stamp(day, "10:30"), 1)]),
    }
    result = Pr15Pr17LowCorrArbiter1m().replay(raw, signals, orders, None, ())
    assert result.trade_engines == (BREAKOUT, MOMENTUM)
    assert result.trades.loc[0, "net_pnl"] > 0


def test_vol_band_and_orders_are_prefix_invariant_across_future_roll():
    days = ["2020-01-02", "2020-01-03", "2020-01-06"]
    frames = [minutes(day, end="15:59") for day in days]
    for frame in frames[:2]:
        frame[["open", "high", "low", "close"]] += np.arange(len(frame))[:, None] * 0.0025
    frames[2][["open", "high", "low", "close"]] += np.arange(len(frames[2]))[:, None] * 0.25
    future = minutes("2020-01-07", end="15:59", price=500, symbol="MNQM0")
    prefix = aggregate_minutes(pd.concat(frames), "15m")
    history = aggregate_minutes(pd.concat([*frames, future]), "15m")
    base = Pr15Pr17LowCorrArbiter1m(
        vol_min=0, vol_max=1, momentum_atr_period=2, momentum_lookback=2, trend_ema=3,
    )
    all_orders, atr = base.orders(prefix)
    candidate = all_orders[MOMENTUM].entries.loc[lambda s: s.ne(0)].index[0]
    adjusted, _ = dual_price_bars(history)
    raw_ratio = atr.loc[candidate] / prefix.loc[candidate, "close"]
    wrong_ratio = atr.loc[candidate] / adjusted.loc[candidate, "close"]
    assert wrong_ratio < raw_ratio
    config = replace(base, vol_max=(raw_ratio + wrong_ratio) / 2)
    expected, expected_atr = config.orders(prefix)
    actual, actual_atr = config.orders(history)
    assert expected[MOMENTUM].entries.loc[candidate] == 0
    for name in expected:
        pd.testing.assert_series_equal(expected[name].entries, actual[name].entries.loc[prefix.index])
        pd.testing.assert_series_equal(expected[name].risk_points, actual[name].risk_points.loc[prefix.index])
    pd.testing.assert_series_equal(expected_atr, actual_atr.loc[prefix.index], check_exact=True)


def test_atr_stop_distances_snap_to_nearest_mnq_tick_with_a_one_tick_minimum(monkeypatch):
    day = "2020-01-02"
    bars = aggregate_minutes(minutes(day), "15m")
    proposals = [stamp(day, clock) for clock in ("13:00", "13:15", "13:30")]

    def momentum(self, adjusted, raw, minute, short_days):
        decisions = pd.Series(0, index=raw.index)
        risk = pd.Series(np.nan, index=raw.index)
        decisions.loc[proposals] = [1, -1, 1]
        risk.loc[proposals] = [0.05, 1.37, 1.39]
        return decisions, risk

    monkeypatch.setattr(Pr15Pr17LowCorrArbiter1m, "_momentum", momentum)
    orders, _ = Pr15Pr17LowCorrArbiter1m(vol_max=0.01).orders(bars)
    risk = orders[MOMENTUM].risk_points
    assert risk.dropna().tolist() == [0.25, 1.25, 1.50]
    assert (risk.dropna() % 0.25 == 0).all()


def test_no_rth_orders_and_input_validation():
    raw = minutes("2020-01-02", start="01:00", end="08:00")
    config = Pr15Pr17LowCorrArbiter1m()
    assert config.run(raw, ()).trades.empty
    with pytest.raises(ValueError, match="vol_min"):
        replace(config, vol_min=config.vol_max)
    with pytest.raises(ValueError, match="15m Globex"):
        config.orders(raw)
    with pytest.raises(ValueError, match="reward_r"):
        EngineOrders(pd.Series(dtype=int), pd.Series(dtype=float), 0)


def test_annual_b_cap_checks_all_engines_and_preserves_exact_limit():
    first_day, next_year = "2020-12-31", "2021-01-04"
    first = minutes(first_day, end="10:00")
    first.loc[first.index[-1], ["open", "high", "low", "close"]] = 200.0
    raw = pd.concat([first, minutes(next_year, end="10:00")])
    signals = aggregate_minutes(raw, "15m")
    requests = [(stamp(day, "09:30"), 1) for day in (first_day, next_year)]
    orders = {
        MOMENTUM: order(signals, requests, risk=0.75),
        BREAKOUT: order(signals, requests, risk=0.5),
        PULLBACK: order(signals, requests, risk=2),
    }
    config = Pr15Pr17LowCorrArbiter1m(momentum_first=True)
    assert config.replay(raw, signals, orders, None, ()).trade_engines == (MOMENTUM, MOMENTUM)
    capped = replace(config, max_stop_pct_of_b=0.025)
    result = capped.replay(raw, signals, orders, None, ())
    assert result.trade_engines == (BREAKOUT, MOMENTUM)
    assert result.trades.entry_date.tolist() == [stamp(day, "09:45") for day in (first_day, next_year)]
    assert orders[MOMENTUM].entries.sum() == 2
    first_signals = aggregate_minutes(first, "15m")
    assert capped.replay(first, first_signals, {
        name: order(first_signals, requests[:1], risk=risk)
        for name, risk in ((MOMENTUM, 0.75), (BREAKOUT, 0.5), (PULLBACK, 2))
    }, None, ()).trade_engines == (BREAKOUT,)
    assert replace(capped, max_stop_pct_of_b=0.01).replay(raw, signals, orders, None, ()).trades.empty


@pytest.mark.parametrize("cap", [0, -0.025, float("inf"), float("nan")])
def test_annual_b_cap_rejects_invalid_limits(cap):
    with pytest.raises(ValueError, match="max_stop_pct_of_b"):
        Pr15Pr17LowCorrArbiter1m(max_stop_pct_of_b=cap)


def test_runner_grid_reserves_plateau_and_ledger_never_resets(tmp_path):
    ledger = TrialLedger(tmp_path / "ledger.json")
    ledger.seed_if_empty(runner.PRIOR)
    assert ledger.total_trials == 255
    configs = tuple(runner.grid())
    assert len(set(configs)) == len(configs) == 8
    for config in configs:
        runner._record(ledger, "test IS selection", config)
    for params in runner._neighbors(configs[0]):
        runner._record(ledger, "test IS plateau", replace(configs[0], **params))
    assert ledger.wave_trials(runner.WAVE) == 16
    with pytest.raises(ValueError, match="16-trial limit"):
        runner._record(ledger, "test extra", configs[0])
    ledger.seed_if_empty(runner.PRIOR)
    assert ledger.total_trials == 271


def test_runner_failed_is_does_not_load_or_evaluate_holdout(tmp_path, monkeypatch):
    called = []

    def load(root, end):
        called.append(end)
        assert end == runner.IS[1]
        return minutes("2020-01-02", end="10:15")

    monkeypatch.setattr(runner, "load", load)
    monkeypatch.setattr(runner, "load_rolls", lambda root: ())
    monkeypatch.setattr(runner, "grid", lambda: iter([Pr15Pr17LowCorrArbiter1m()]))
    ledger = TrialLedger(tmp_path / "ledger.json")
    runner.run(tmp_path, tmp_path, ledger)
    assert called == [runner.IS[1]]
    assert not (tmp_path / "holdout-lock.json").exists()
    report = json.loads((tmp_path / "is-scorecard.json").read_text())
    assert report["oos_evaluated"] is False
    assert report["N_wave"] == 1 and report["M"] == 256
    assert report["winner_trial"] is None
    with pytest.raises(ValueError, match="already started"):
        runner.run(tmp_path, tmp_path, ledger)


@pytest.mark.parametrize(("metric", "below"), [("stress_pf", 1.34), ("sharpe", 0.99), ("dsr", 0.79)])
def test_is_gate_requires_promotion_thresholds_for_cost_stress_sharpe_and_dsr(metric, below):
    metrics = dict(annual_return=0.26, max_drawdown=0.2, return_drawdown=1.3, pf=1.6,
                   recovery_days=180, stress_pf=1.35, sharpe=1.0, dsr=0.80)
    assert runner.is_gate(metrics) == (True, [])
    metrics[metric] = below
    assert runner.is_gate(metrics) == (False, [f"promotion:{metric}"])
    metrics[metric] = None
    passed, failures = runner.is_gate(metrics)
    assert not passed and f"promotion:{metric}" in failures


def test_runner_pass_locks_one_holdout_and_scores_all_gates(tmp_path, monkeypatch):
    is_minutes = minutes("2020-01-02", end="10:15")
    holdout_minutes = minutes("2024-01-02", end="10:15")
    called = []

    def load(root, end):
        called.append(end)
        if end == runner.IS[1]:
            return is_minutes
        assert (root / "holdout-lock.json").exists()
        return pd.concat([is_minutes, holdout_minutes])

    actual_summary = runner.summarize_backtests

    def passing_is(bars, *args, **kwargs):
        metrics = actual_summary(bars, *args, **kwargs)
        if bars is is_minutes:
            metrics.update(annual_return=0.32, max_drawdown=0.18, return_drawdown=1.78, pf=1.7, stress_pf=1.35,
                           recovery_days=170, sharpe=1.1, trade_count=250, years_elapsed=4,
                           trade_cost_multiple=5, dsr=0.81, without_best_year=0.3)
        return metrics

    monkeypatch.setattr(runner, "load", load)
    monkeypatch.setattr(runner, "load_rolls", lambda root: ())
    monkeypatch.setattr(runner, "grid", lambda: iter([Pr15Pr17LowCorrArbiter1m()]))
    monkeypatch.setattr(runner, "summarize_backtests", passing_is)
    ledger = TrialLedger(tmp_path / "ledger.json")
    runner.run(tmp_path, tmp_path, ledger)
    assert called == [runner.IS[1], runner.OOS[1]]
    report = json.loads((tmp_path / "scorecard.json").read_text())
    assert report["oos_evaluated"] is True and report["M"] == 264
    assert report["metrics"]["plateau"]["neighbor_count"] == 8
    assert len(report["gates"]) == 7
    assert report["gates"]["4_qc_reproduction"] == "pending"
    assert report["metrics"]["oos"]["out_of_sample"]["start"] == "2024-01-02"
