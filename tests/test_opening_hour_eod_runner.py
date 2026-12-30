from datetime import date, time
import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.opening_hour_eod_runner import OpeningHourEodRunnerStrategy
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave11_track2_open_hour_eod_runner as wave


OHLC = ["open", "high", "low", "close"]


def timestamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def minutes(day="2020-01-08", start="09:30", end="16:45", price=100., symbol="H0"):
    index = pd.date_range(timestamp(day, start), timestamp(day, end), freq="min")
    return pd.DataFrame(dict(open=price, high=price + .25, low=price - .25, close=price,
                             volume=1, session=pd.Timestamp(day), symbol=symbol), index=index)


def replay(raw, decisions, *, rolls=()):
    bars = aggregate_minutes(raw, "5m")
    entries = pd.Series(0, index=bars.index)
    for day, clock in decisions:
        entries.loc[timestamp(day, clock)] = 1
    risk = pd.Series(2., index=bars.index).where(entries.ne(0))
    strategy = OpeningHourEodRunnerStrategy(trail_atr_mult=3.)
    return strategy.replay(raw, bars, rolls, Costs(), orders=EngineOrders(entries, risk, None),
                           atr=pd.Series(2., index=bars.index))


def test_runner_without_profit_target_stays_open_until_1640():
    day = "2020-01-08"
    raw = minutes()
    raw.loc[timestamp(day, "09:51"):, OHLC] += 5.
    raw.loc[timestamp(day, "09:50"), ["high", "close"]] = 105.
    raw.loc[timestamp(day, "16:40"), OHLC] += 1.
    result = replay(raw, [(day, "09:45")])
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date, trade.entry_price, trade.exit_price) == (
        timestamp(day, "09:50"), timestamp(day, "16:40"), 100., 106.,
    )
    assert result.daily_pnl.sum() == pytest.approx(trade.net_pnl)


@pytest.mark.parametrize(("last_bar", "expected_stop"), [
    (1, 100.), (2, 102.), (3, 104.),
])
def test_runner_stages_then_trails_on_subsequent_minute(last_bar, expected_stop):
    day = "2020-01-08"
    raw = minutes()
    start = timestamp(day, "09:50")
    path = [[100., 102.25, 99.75, 102.], [102., 104.25, 101.5, 104.],
            [104., 110., 103., 109.], [109., 110., 103., 109.]]
    path[last_bar][2] = expected_stop - .25
    raw.loc[start:start + pd.Timedelta(minutes=3), OHLC] = path
    result = replay(raw, [(day, "09:45"), (day, "09:55"), (day, "10:00")])
    trade, = result.trades.itertuples()
    assert trade.exit_date == start + pd.Timedelta(minutes=last_bar)
    assert trade.exit_price == expected_stop - .25


def test_actual_entry_clock_cutoff_and_roll_blackout():
    day = "2020-01-08"
    raw = minutes(start="09:20")
    result = replay(raw, [(day, "09:20"), (day, "10:25"), (day, "10:30")])
    assert result.trades.entry_date.tolist() == [timestamp(day, "10:30")]
    late = raw.drop(timestamp(day, "10:30"))
    assert replay(late, [(day, "10:25"), (day, "10:30")]).trades.empty
    assert replay(raw, [(day, "10:25")], rolls=(date(2020, 1, 8),)).trades.empty
    assert result.trades.exit_date.iloc[0].tz_convert(EXCHANGE_TZ).time() == time(16, 40)


def signal_bars(*, rolled=False, bad_gap=False):
    prior = [
        minutes("2020-01-06", price=100.),
        minutes("2020-01-07", price=102.),
    ]
    day = "2020-01-08"
    current = minutes(day, price=103.)
    current.loc[timestamp(day, "09:45"):timestamp(day, "09:49"), OHLC] = [103., 104.75, 103., 104.5]
    current.loc[timestamp(day, "09:50"):, OHLC] += 1.5
    if rolled:
        overnight = minutes(day, start="08:00", end="08:00", price=1000., symbol="M0")
        current.loc[:, OHLC] += 898. if not bad_gap else 896.
        current["symbol"] = "M0"
        prior.append(overnight)
    return aggregate_minutes(pd.concat([*prior, current]), "5m")


def test_breakout_uses_completed_opening_range_and_prior_day_only():
    strategy = OpeningHourEodRunnerStrategy(or_minutes=15, trend_ema=2, atr_period=2, daily_atr_period=1)
    bars = signal_bars()
    decision = timestamp("2020-01-08", "09:45")
    orders, atr = strategy.orders(bars)
    assert orders.entries.loc[:decision].to_numpy().nonzero()[0].size == 1
    assert orders.entries.loc[decision] == 1
    prefix, prefix_atr = strategy.orders(bars.loc[:decision])
    future = bars.copy()
    future.loc[future.index > decision, OHLC] += 1000.
    future.loc[future.index > decision, "symbol"] = "M0"
    changed, changed_atr = strategy.orders(future)
    pd.testing.assert_series_equal(orders.entries.loc[:decision], prefix.entries)
    pd.testing.assert_series_equal(changed.entries.loc[:decision], prefix.entries)
    pd.testing.assert_series_equal(changed.risk_points.loc[:decision], prefix.risk_points)
    pd.testing.assert_series_equal(atr.loc[:decision], prefix_atr)
    pd.testing.assert_series_equal(changed_atr.loc[:decision], prefix_atr)
    assert not orders.entries.loc[timestamp("2020-01-08", "10:30"):].any()


def test_roll_gap_and_prior_ema_are_back_adjusted_and_noise_is_rejected():
    strategy = OpeningHourEodRunnerStrategy(or_minutes=15, trend_ema=2, daily_atr_period=1)
    decision = timestamp("2020-01-08", "09:45")
    assert strategy.orders(signal_bars(rolled=True))[0].entries.loc[decision] == 1
    assert strategy.orders(signal_bars(rolled=True, bad_gap=True))[0].entries.loc[decision] == 0
    wide = signal_bars()
    wide.loc[timestamp("2020-01-08", "09:30"), "low"] = 99.
    assert strategy.orders(wide)[0].entries.loc[decision] == 0
    choppy = signal_bars()
    choppy.loc[decision, "low"] = 100.
    assert strategy.orders(choppy)[0].entries.loc[decision] == 0


def test_strategy_no_signal_and_invalid_parameters():
    raw = minutes()
    assert OpeningHourEodRunnerStrategy().run(raw, ()).trades.empty
    with pytest.raises(ValueError, match="or_minutes"):
        OpeningHourEodRunnerStrategy(or_minutes=13)
    for reward in (0., -1., np.inf, np.nan):
        with pytest.raises(ValueError, match="reward_r"):
            EngineOrders(pd.Series(dtype=int), pd.Series(dtype=float), reward)


def passing_metrics():
    return dict(annual_return=.28, max_drawdown=.20, return_drawdown=1.4, pf=1.60, stress_pf=1.35,
                sharpe=1., dsr=.50, recovery_days=180, trade_count=200, years_elapsed=4.)


@pytest.mark.parametrize(("key", "failure"), [
    ("annual_return", .219), ("max_drawdown", .201), ("return_drawdown", 1.299),
    ("pf", 1.599), ("stress_pf", 1.349), ("sharpe", .999), ("recovery_days", 181),
    ("dsr", .499), ("trade_count", 199),
])
def test_is_gate_requires_every_threshold_and_no_redline(key, failure):
    metrics = passing_metrics()
    assert wave.is_gate(metrics) == (True, [])
    metrics[key] = failure
    assert not wave.is_gate(metrics)[0]


def test_is_failure_does_not_load_oos_run_plateau_or_restart_wave(tmp_path, monkeypatch):
    first, last = (minutes(day.isoformat(), end="09:34") for day in wave.IS)
    raw = pd.concat([first, last])
    (tmp_path / "mnq_roll_dates.csv").write_text("ts,symbol\n2020-01-01,H0\n")
    loaded = []

    def load(root, period):
        loaded.append(period)
        assert period == wave.IS
        return raw, aggregate_minutes(raw, "5m")

    def forbidden(*args, **kwargs):
        pytest.fail("an IS failure must not invoke OOS or plateau")

    monkeypatch.setattr(wave, "load", load)
    monkeypatch.setattr(wave, "simulations", lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(wave, "summarize_backtests", lambda *args, **kwargs: dict(passing_metrics(), pf=1.))
    monkeypatch.setattr(wave, "validate_winner", forbidden)
    monkeypatch.setattr(wave, "plateau", forbidden)
    ledger = TrialLedger(tmp_path / "ledger.json")
    work = tmp_path / "work"
    wave.screen(tmp_path, work, ledger)
    assert ledger.total_trials == 253
    assert ledger.wave_trials(wave.WAVE) == 16
    assert loaded == [wave.IS]
    assert "0/16" in (work / "is-table.md").read_text()
    assert not (work / "oos-result.json").exists()
    with pytest.raises(ValueError, match="already started"):
        wave.screen(tmp_path, work, ledger)


def test_simulations_preserve_timeframe_when_is_and_oos_metadata_differ():
    day = "2020-01-08"
    raw = minutes(day, price=103.)
    full = signal_bars()
    history = full.loc[full["session"] < pd.Timestamp(day)].copy()
    bars = full.loc[full["session"] == pd.Timestamp(day)].copy()
    history.attrs["filtered_out_of_session"] = 2
    bars.attrs["filtered_out_of_session"] = 3
    strategy = OpeningHourEodRunnerStrategy(or_minutes=15, trend_ema=2, daily_atr_period=1)

    baseline, stress = wave.simulations(strategy, raw, bars, (), history=history)

    assert baseline.trades.entry_date.tolist() == stress.trades.entry_date.tolist() == [timestamp(day, "09:50")]


def test_unlocked_holdout_runs_once_with_is_history_and_cumulative_dsr(tmp_path, monkeypatch):
    before_1m = pd.concat([minutes(day.isoformat(), end="09:34") for day in wave.IS])
    after_1m = pd.concat([minutes(day, end="09:34") for day in ("2024-01-02", "2026-11-25")])
    before_5m = aggregate_minutes(before_1m, "5m").assign(source="test")
    after_5m = aggregate_minutes(after_1m, "5m").assign(source="test")

    def results(raw):
        index = pd.DatetimeIndex(raw["session"].unique())
        pnl = pd.Series([50., -10.], index=index)
        result = BacktestResult(pd.DataFrame({"net_pnl": pnl}), pnl)
        return result, result

    config = wave.grid()[0]
    ledger = TrialLedger(tmp_path / "ledger.json")
    ledger.seed_if_empty(wave.PRIOR)
    ledger.record_wave(wave.WAVE, wave.STRATEGY, 16, wave_limit=16)
    loaded = []

    def load(root, period):
        loaded.append(period)
        return after_1m, after_5m

    def simulate(strategy, bars_1m, bars_5m, rolls, *, history):
        assert strategy == config and history is before_5m
        assert bars_1m is after_1m and bars_5m is after_5m
        return results(bars_1m)

    def plateau(*args):
        ledger.record_wave(f"{wave.WAVE}-plateau", wave.STRATEGY, 8)
        return dict(neighbor_count=8, fraction_pf_130=.75, fraction_pf_140=.75,
                    isolated=False, no_axial_cliff=False)

    monkeypatch.setattr(wave, "load", load)
    monkeypatch.setattr(wave, "simulations", simulate)
    monkeypatch.setattr(wave, "plateau", plateau)
    rows = [(1, config, {"total_trials": 253}, True, [])]
    args = (config, results(before_1m), before_1m, before_5m, (), tmp_path, tmp_path, ledger, rows)
    wave.validate_winner(*args)
    with pytest.raises(FileExistsError):
        wave.validate_winner(*args)
    assert loaded == [wave.OOS]
    card = json.loads((tmp_path / "oos-result.json").read_text())
    assert card["metrics"]["total_trials"] == 261
    assert card["metrics"]["registered_trials"] == 253
    assert card["gates"]["4_qc_reproduction"] == "pending"
