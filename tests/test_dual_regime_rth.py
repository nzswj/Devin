import gzip
import json

import numpy as np
import pandas as pd
import pytest

from mnq_factory import dual_regime_research as research
from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import Costs, backtest
from mnq_factory.dual_regime_research import (
    _remaining_trials, _worst_drawdown, load_is_bars, load_is_blackouts, measure_trial, simulate_trial,
)
from mnq_factory.strategies.dual_regime_rth import ENGINES, DualRegimeRTHStrategy as DualRegimeRTH


FIXTURE_PARAMS = {**DualRegimeRTH.default_params, "max_risk_pct_b": 0.5}


def make_bars(engine, end="15:55"):
    sessions = pd.bdate_range("2023-03-01", periods=21)
    index = pd.DatetimeIndex([
        stamp for day in sessions for stamp in pd.date_range(
            f"{day.date()} 09:30", f"{day.date()} {end}", freq="5min", tz="America/New_York",
        )
    ])
    bars = pd.DataFrame({
        "open": 100.0, "high": 100.25, "low": 99.75, "close": 100.0, "volume": 100.0,
        "session": index.tz_localize(None).normalize(),
    }, index=index)
    bars.attrs["timeframe"] = "5m"
    cols = ["open", "high", "low", "close", "volume"]
    first = bars.groupby("session", sort=False).head(1).index[:-1]
    bars.loc[first, ["high", "low"]] = [112.0, 88.0] if engine == ENGINES[1] else [105.0, 95.0]
    day = bars.index[-1].normalize()
    previous_day_close = bars.index[bars["session"].eq(sessions[-2])][-1]
    bars.loc[previous_day_close, ["high", "close"]] = [101.25, 101.0]
    if engine == ENGINES[0]:
        bars.loc[day + pd.Timedelta(hours=9, minutes=30), ["high", "low"]] = [101.75, 98.75]
        bars.loc[day + pd.Timedelta(hours=10), cols] = [100, 104, 100, 103.5, 100]
        bars.loc[day + pd.Timedelta(hours=10, minutes=5):, cols] = [104, 104.25, 103.75, 104, 100]
    elif engine == ENGINES[1]:
        for minute in range(30, 60, 5):
            stamp = day + pd.Timedelta(hours=9, minutes=minute)
            bars.loc[stamp, cols] = [100, 105, 100, 104, 1000] if minute == 30 else [104, 104.25, 103.75, 104, 1000]
        bars.loc[day + pd.Timedelta(hours=10), cols] = [100, 101.25, 98.5, 101, 100]
        bars.loc[day + pd.Timedelta(hours=10, minutes=5):, cols] = [104, 104.25, 103.75, 104, 100]
    return bars


@pytest.mark.parametrize("end", ["15:55", "12:55"])
def test_breakout_fills_flat_at_the_final_open_even_on_shortened_sessions(end):
    bars = make_bars(ENGINES[0], end)
    strategy = DualRegimeRTH()
    arbitration = strategy.arbitrate(bars, FIXTURE_PARAMS)
    trades = backtest(bars, arbitration.signals).trades
    assert len(trades) == 1
    assert trades.iloc[0]["entry_date"].strftime("%H:%M") == "10:05"
    assert trades.iloc[0]["exit_date"] == bars.index[-1]
    assert arbitration.active_engine.loc[trades.iloc[0]["entry_date"] - pd.Timedelta(minutes=5)] == ENGINES[0]
    assert arbitration.signals.loc[bars.groupby("session").tail(2).index].eq(0).all()


def test_breakout_stop_is_anchored_to_the_fill_and_fills_on_next_open():
    bars = make_bars(ENGINES[0])
    day = bars.index[-1].normalize()
    fill = day + pd.Timedelta(hours=10, minutes=5)
    bars.loc[fill, ["open", "high", "low", "close"]] = [110, 110.25, 104, 110]
    bars.loc[fill + pd.Timedelta(minutes=10), ["open", "high", "low", "close"]] = [100, 100.25, 99.75, 100]
    bars.loc[fill + pd.Timedelta(minutes=15), ["open", "high", "low", "close"]] = [100, 110, 99.75, 109]
    strategy = DualRegimeRTH()
    trades = backtest(bars, strategy.generate_signals(bars, FIXTURE_PARAMS)).trades
    assert len(trades) == 1
    assert trades.iloc[0]["entry_price"] == 110
    assert trades.iloc[0]["exit_date"] == fill + pd.Timedelta(minutes=5)
    assert trades.iloc[0]["exit_price"] == 104


def test_mean_reversion_exits_at_vwap_and_trial_attributes_the_fill():
    bars = make_bars(ENGINES[1])
    strategy = DualRegimeRTH()
    arbitration = strategy.arbitrate(bars, FIXTURE_PARAMS)
    trades = backtest(bars, arbitration.signals).trades
    assert len(trades) == 1
    assert trades.iloc[0]["side"] == 1
    assert trades.iloc[0]["exit_date"].strftime("%H:%M") == "10:10"
    row = measure_trial(bars, strategy, FIXTURE_PARAMS, Costs(), trials=30)
    assert row["engine_breakdown"][ENGINES[0]] == {"trades": 0, "net_usd": 0}
    assert row["engine_breakdown"][ENGINES[1]] == {"trades": 1, "net_usd": pytest.approx(-2.24)}
    assert row["mean_trade_cost_multiple"] == pytest.approx(-1)
    assert row["yearly_returns"] == {2023: pytest.approx(-2.24 / 40)}
    assert row["dsr_registered_trials"] == 30 and 0 <= row["dsr"] <= 1
    assert row["stress_net_usd"] == pytest.approx(-4.48)
    assert row["trimmed_winners"]["removed"] == 0
    assert row["underwater_at_end"]


def test_confirmed_mr_rejects_a_bear_regime_and_a_weak_close():
    bars = make_bars(ENGINES[1])
    strategy = DualRegimeRTH()
    bearish = bars.copy()
    previous_close = bearish.loc[bearish["session"].eq(bearish["session"].unique()[-2])].index[-1]
    bearish.loc[previous_close, ["low", "close"]] = [98.75, 99.0]
    assert strategy.generate_signals(bearish, FIXTURE_PARAMS).eq(0).all()
    signal = bars.index[-1].normalize() + pd.Timedelta(hours=10)
    bars.loc[signal, "close"] = 100.1
    assert strategy.generate_signals(bars, FIXTURE_PARAMS).eq(0).all()


def test_warmup_supplies_indicators_without_collecting_pre_boundary_pnl():
    bars = make_bars(ENGINES[0])
    after = bars.loc[bars["session"].eq(bars["session"].iloc[-1])]
    before = bars.loc[bars.index < after.index[0]]
    strategy = DualRegimeRTH()
    run = simulate_trial(after, strategy, FIXTURE_PARAMS, Costs(), warmup=before)
    assert len(run.baseline.daily_pnl) == 1
    assert run.engine_breakdown[ENGINES[0]]["trades"] == 1
    assert run.baseline.trades["entry_date"].iloc[0].strftime("%H:%M") == "10:05"


def test_breakout_trend_filter_and_opening_range_window():
    bars = make_bars(ENGINES[0])
    strategy = DualRegimeRTH()
    params = FIXTURE_PARAMS
    longer = {**params, "opening_range_minutes": 60}
    assert strategy.generate_signals(bars, longer).eq(0).all()
    penultimate_session = bars["session"].unique()[-2]
    previous_close = bars.loc[bars["session"].eq(penultimate_session)].index[-1]
    bars.loc[previous_close, ["low", "close"]] = [98.75, 99.0]
    assert strategy.generate_signals(bars, params).eq(0).all()
    off = {**params, "breakout_trend_filter": 0}
    assert strategy.generate_signals(bars, off).eq(1).any()


def test_breakout_opening_range_floor_and_daily_atr_stop_cap():
    bars = make_bars(ENGINES[0])
    strategy = DualRegimeRTH()
    params = FIXTURE_PARAMS
    assert strategy.generate_signals(bars, {**params, "min_or_ratio": 0.35}).eq(0).all()
    fill = bars.index[-1].normalize() + pd.Timedelta(hours=10, minutes=5)
    bars.loc[fill, "low"] = 102.75
    wide = backtest(bars, strategy.generate_signals(bars, params)).trades
    tighter = {**params, "breakout_stop_daily_cap_atr": 0.1}
    capped = backtest(bars, strategy.generate_signals(bars, tighter)).trades
    assert wide["exit_date"].tolist() == [bars.index[-1]]
    assert capped["exit_date"].tolist() == [fill + pd.Timedelta(minutes=5)]


@pytest.mark.parametrize("engine", ENGINES)
def test_entry_risk_cap_skips_signals_for_both_engines(engine):
    bars = make_bars(engine)
    strategy = DualRegimeRTH()
    assert strategy.generate_signals(bars, FIXTURE_PARAMS).abs().sum() > 0
    for scale in (1, 3.25):
        scaled = bars.copy()
        scaled[["open", "high", "low", "close"]] *= scale
        assert strategy.generate_signals(scaled, strategy.default_params).eq(0).all()


def test_mean_reversion_cannot_enter_expansion_regime_even_without_breakout_signal():
    bars = make_bars(ENGINES[1])
    strategy = DualRegimeRTH()
    assert strategy.arbitrate(bars, FIXTURE_PARAMS).active_engine.eq(ENGINES[1]).any()
    expansion = {**FIXTURE_PARAMS, "min_or_ratio": 0.15}
    assert strategy.generate_signals(bars, expansion).eq(0).all()


def test_morning_cutoff_checks_next_open():
    bars = make_bars(ENGINES[0])
    day = bars.index[-1].normalize()
    cols = ["open", "high", "low", "close"]
    first_signal = day + pd.Timedelta(hours=10)
    cutoff = day + pd.Timedelta(hours=12, minutes=30)
    bars.loc[first_signal:cutoff, cols] = [100, 100.25, 99.75, 100]
    bars.loc[cutoff, cols] = [100, 104, 100, 103.5]
    strategy = DualRegimeRTH()
    assert strategy.generate_signals(bars, FIXTURE_PARAMS).loc[cutoff] == 1
    morning = {**FIXTURE_PARAMS, "breakout_entry_end_minute": 12 * 60 + 30}
    assert strategy.generate_signals(bars, morning).eq(0).all()


def test_worst_drawdown_dates_recovered_unrecovered_and_empty():
    dates = pd.date_range("2023-01-02", periods=5)
    returns = pd.Series([0.125, 0.0, -0.25, 0.125, 0.125], index=dates)
    assert _worst_drawdown(returns) == (
        0.25, {"peak": "2023-01-03", "trough": "2023-01-04", "recovery": "2023-01-06"},
    )
    assert _worst_drawdown(returns.iloc[:-1])[1]["recovery"] is None
    initial_loss = pd.Series([-0.125], index=dates[:1])
    assert _worst_drawdown(initial_loss) == (
        0.125, {"peak": "2023-01-01", "trough": "2023-01-02", "recovery": None},
    )
    assert _worst_drawdown(returns.iloc[:0]) == (0.0, {"peak": None, "trough": None, "recovery": None})


def test_trial_ledger_resumes_without_replaying_trials():
    initial = [json.dumps({"trial": number}) for number in range(1, 29)]
    baseline = {**DualRegimeRTH.default_params, "max_risk_pct_b": 0.03, "breakout_buffer_atr": 0.65}
    costs = Costs(0.7, 2)
    initial[24] = json.dumps({"trial": 25, "parameters": baseline, "costs": vars(costs)})
    actual_costs, planned = _remaining_trials(initial)
    assert actual_costs == costs
    assert [number for number, _, _ in planned] == [29, 30]
    assert [params for _, _, params in planned] == [
        {**baseline, "max_risk_pct_b": 0.035}, {**baseline, "max_risk_pct_b": 0.04},
    ]
    records = [json.dumps({"trial": number, "configuration": label, "parameters": params, "costs": vars(costs)})
               for number, label, params in planned]
    assert _remaining_trials(initial + records[:1]) == (costs, planned[1:])
    assert _remaining_trials(initial + records) == (costs, [])
    with pytest.raises(ValueError, match="consecutive"):
        _remaining_trials(initial + records[1:])
    wrong_cost = json.loads(records[0])
    wrong_cost["costs"] = vars(Costs())
    with pytest.raises(ValueError, match="predeclared final trial"):
        _remaining_trials(initial + [json.dumps(wrong_cost)])


@pytest.mark.parametrize("ending", ["", "\n"])
def test_trial_runner_appends_valid_jsonl(tmp_path, monkeypatch, ending):
    initial = [{"trial": number} for number in range(1, 29)]
    initial[24].update(parameters={**DualRegimeRTH.default_params, "max_risk_pct_b": 0.03}, costs=vars(Costs()))
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(map(json.dumps, initial)) + ending)
    monkeypatch.setattr(research, "load_is_bars", lambda _: make_bars(ENGINES[0]))
    monkeypatch.setattr(research, "load_is_blackouts", lambda _: RollBlackoutCalendar())
    monkeypatch.setattr(research, "measure_trial", lambda bars, strategy, params, costs, trials: {"parameters": params})
    research.main(["--bars", "unused", "--rolls", "unused", "--ledger", str(ledger)])
    lines = ledger.read_text().splitlines()
    assert list(map(json.loads, lines[:28])) == initial
    assert [json.loads(line)["trial"] for line in lines[28:]] == [29, 30]
    assert _remaining_trials(lines) == (Costs(), [])


@pytest.mark.parametrize("engine", ENGINES)
def test_price_scale_invariance_and_roll_blackout(engine):
    bars = make_bars(engine)
    strategy = DualRegimeRTH()
    expected = strategy.generate_signals(bars, FIXTURE_PARAMS)
    assert expected.abs().sum() > 0
    scaled = bars.copy()
    scaled[["open", "high", "low", "close"]] *= 3.25
    pd.testing.assert_series_equal(strategy.generate_signals(scaled, FIXTURE_PARAMS), expected)
    blocked = DualRegimeRTH(RollBlackoutCalendar([bars["session"].iloc[-1]]))
    assert blocked.generate_signals(bars, FIXTURE_PARAMS).eq(0).all()
    row = measure_trial(bars, blocked, FIXTURE_PARAMS, Costs())
    assert row["trades"] == 0 and row["daily_sharpe"] is None


def test_prices_after_a_signal_cannot_change_earlier_targets():
    bars = make_bars(ENGINES[0])
    cutoff = bars.index[-1].normalize() + pd.Timedelta(hours=10)
    strategy = DualRegimeRTH()
    expected = strategy.generate_signals(bars, FIXTURE_PARAMS)
    changed = bars.copy()
    changed.loc[changed.index > cutoff, ["open", "high", "low", "close"]] *= 2
    pd.testing.assert_series_equal(strategy.generate_signals(changed, FIXTURE_PARAMS).loc[:cutoff], expected.loc[:cutoff])


def test_loader_filters_rth_across_dst_and_stops_at_is_boundary(tmp_path):
    path = tmp_path / "bars.csv.gz"
    with gzip.open(path, "wt") as f:
        f.write("ts,open,high,low,close,volume,symbol\n")
        for ts in ("2023-03-10 14:25", "2023-03-10 14:30", "2023-03-13 13:30", "2023-03-13 19:55", "2023-03-13 20:00"):
            f.write(f"{ts}:00+00:00,100,101,99,100,10,MNQ\n")
        f.write("2024-01-01 14:30:00+00:00,not-a-price\n")
        f.write("do not read this row\n")
    bars = load_is_bars(path)
    assert bars.index.strftime("%H:%M").tolist() == ["09:30", "09:30", "15:55"]
    assert str(bars.index.tz) == "America/New_York"
    assert bars.attrs["timeframe"] == "5m"
    rolls = tmp_path / "rolls.csv"
    rolls.write_text("ts,symbol\n2023-03-12,MNQH3\n2024-01-02,MNQM4\ndo not read\n")
    calendar = load_is_blackouts(rolls)
    assert calendar.is_blackout(pd.Timestamp("2023-03-12"))
    assert calendar.is_blackout(pd.Timestamp("2023-03-13"))
    assert not calendar.is_blackout(pd.Timestamp("2024-01-02"))


def test_rejects_bad_bars_and_parameters():
    strategy = DualRegimeRTH()
    bars = make_bars(ENGINES[0])
    with pytest.raises(ValueError, match="nonempty bars"):
        strategy.generate_signals(bars.iloc[:0], strategy.default_params)
    with pytest.raises(ValueError, match="finite dual-regime"):
        strategy.generate_signals(bars, {**strategy.default_params, "mr_stretch_atr": np.nan})
    bars.index -= pd.Timedelta(minutes=5)
    with pytest.raises(ValueError, match="RTH"):
        strategy.generate_signals(bars, strategy.default_params)
