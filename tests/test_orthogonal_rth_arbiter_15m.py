from dataclasses import replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import ArbiterConfig, EngineSpec, IntradayExecution, SingleSlotArbiter
from mnq_factory.backtest import Costs
from mnq_factory.data import session_dates
from mnq_factory.metrics import calculate_metrics, summarize_backtests
from mnq_factory.stops import StagedStopConfig
from mnq_factory.strategies import OrthogonalRthArbiter15m
from mnq_factory.strategies.orthogonal_rth_arbiter_15m import COMPRESSION, MOMENTUM
from mnq_factory.strategy import get_strategy


def history(days, clocks=None):
    if clocks is None:
        clocks = ["08:00", *pd.date_range("09:30", "15:45", freq="15min").strftime("%H:%M"), "16:00"]
    index = pd.DatetimeIndex([f"{day.date()} {clock}" for day in days for clock in clocks])
    bars = pd.DataFrame({
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 50.0,
        "session": index.normalize(), "symbol": "MNQH3",
    }, index=index.tz_localize("America/New_York").tz_convert("UTC"))
    bars.attrs.update(timeframe="15m", roll_dates=())
    return bars


def clock(bars):
    return bars.index.tz_convert("America/New_York").strftime("%H:%M")


@pytest.mark.parametrize(("side", "gap", "expected"), [
    (1, False, 98), (1, True, 95), (-1, False, 102), (-1, True, 105),
])
def test_intrabar_fill_realizes_net_loss_before_other_engine_request(side, gap, expected):
    bars = history(pd.to_datetime(["2023-03-15", "2023-03-16"]),
                   ["09:30", "09:45", "10:00", "10:15", "15:45"])
    index = bars.index
    opening = 100 - side * 5 if gap else 100
    bars.loc[index[2], ["open", "high", "low", "close"]] = [opening, max(opening, 103), min(opening, 97), 100]
    signals = {
        "a": pd.Series([side, 0, 0, 0, 0] + [0] * 5, index=index),
        "b": pd.Series([0, 0, 1, 0, 0] * 2, index=index),
    }
    stops = StagedStopConfig()
    distances = dict.fromkeys(signals, pd.Series(2.0, index=index))
    schedule = pd.Series(clock(bars) == "15:45", index=index)
    costs = Costs()
    result = SingleSlotArbiter(
        [EngineSpec("a", 0, 1, "group"), EngineSpec("b", 1, 1, "group")],
        ArbiterConfig(group_loss_halt_dollars={"group": 5}, costs=costs),
    ).arbitrate(bars, signals, execution=IntradayExecution(distances, dict.fromkeys(signals, stops), schedule))
    fills = result.execution.trades
    assert fills.engine.tolist() == ["a", "b"]
    assert fills.entry_date.tolist() == [index[1], index[8]]
    assert fills.exit_date.tolist() == [index[2], index[9]]
    assert fills.exit_reason.tolist() == ["stop", "rth_flatten"]
    assert fills.exit_price.tolist() == [expected, 100]
    assert fills.net_pnl.iloc[0] == pytest.approx((expected - 100) * 2 * side - 2 * costs.per_side)
    assert result.halted_groups == {(pd.Timestamp("2023-03-15"), "group")}
    assert result.execution.daily_pnl.sum() == pytest.approx(fills.net_pnl.sum())


def test_orthogonal_arbitration_skips_holiday_and_roll_and_flattens_in_rth():
    days = pd.to_datetime(["2023-06-09", "2023-06-12", "2023-06-13", "2023-06-19", "2023-06-20"])
    bars = history(days)
    bars.loc[bars.session >= days[1], "symbol"] = "MNQM3"
    bars.attrs["roll_dates"] = (date(2023, 6, 12),)
    strategy = get_strategy("orthogonal_rth_arbiter_15m")
    prepared = strategy.prepare(bars)
    local = clock(prepared.bars)
    comp = prepared.compression.assign(breakout=(local == "10:00"), pullback=False, atr=10.0)
    prepared = replace(
        prepared, compression=comp, momentum=pd.Series(np.where(local == "10:00", -1, 0), index=comp.index),
        momentum_atr=pd.Series(70.0, index=comp.index), regime=pd.Series(1.0, index=comp.index),
    )
    for params, name in (({}, COMPRESSION), ({"momentum_first": 1}, MOMENTUM)):
        result = strategy.run_prepared(prepared, params)
        fills = result.execution.trades
        assert fills.engine.tolist() == [name, name]
        entry = fills.entry_date.dt.tz_convert("America/New_York")
        exit_ = fills.exit_date.dt.tz_convert("America/New_York")
        assert entry.dt.date.tolist() == [days[2].date(), days[4].date()]
        assert exit_.dt.date.tolist() == entry.dt.date.tolist()
        assert entry.dt.strftime("%H:%M").tolist() == ["10:15"] * 2
        assert exit_.dt.strftime("%H:%M").tolist() == ["15:45"] * 2
    assert strategy.run_prepared(prepared, {"vol_cap": .9}).execution.trades.empty


def test_volatility_regime_uses_prior_days_and_current_bar_signal_is_causal():
    bars = history(pd.bdate_range("2023-02-01", periods=75))
    strategy = OrthogonalRthArbiter15m()
    bars.loc[(bars.session == bars.session.iloc[-1]) & (clock(bars) == "09:45"), ["close", "high"]] = [110, 111]
    morning = (bars.session == bars.session.iloc[-1]) & (clock(bars) == "09:45")
    assessment = bars.index[morning][0]
    base = strategy.prepare(bars)
    modified = bars.copy()
    modified.loc[(modified.session == bars.session.iloc[-1]) & (clock(modified) == "14:00"), "high"] = 200
    after = strategy.prepare(modified)
    pd.testing.assert_series_equal(base.regime, after.regime)
    pd.testing.assert_series_equal(base.momentum.loc[:assessment], after.momentum.loc[:assessment])
    pd.testing.assert_frame_equal(base.compression.loc[:assessment], after.compression.loc[:assessment])
    assert base.regime.loc[assessment] == pytest.approx(1)
    assert base.momentum.loc[assessment] == 1
    partial = strategy.prepare(bars.loc[:assessment + pd.Timedelta(minutes=15)])
    assert partial.regime.loc[assessment] == base.regime.loc[assessment]
    assert partial.momentum.loc[assessment] == base.momentum.loc[assessment]

    costs = Costs()
    fills = strategy.run_backtest(bars, strategy.default_params, costs)
    stress = strategy.run_backtest(bars, strategy.default_params, costs.doubled())
    assert fills.trades["entry_date"].tolist() == [assessment + pd.Timedelta(minutes=15)]
    assert fills.daily_pnl.index.equals(session_dates(bars).unique())
    metrics = calculate_metrics(bars, strategy, costs, trials=1)
    expected = summarize_backtests(bars, fills, stress, costs, 9)
    for key in ("net_usd", "stress_net_usd", "trade_count", "annual_return", "dsr"):
        assert metrics[key] == expected[key]
    assert metrics["oos"]["out_of_sample"]["trades"] == 1


@pytest.mark.parametrize("during_switch", [True, False])
def test_roll_blackout_range_does_not_inflate_momentum_atr_or_regime(during_switch):
    days = pd.bdate_range("2023-02-01", periods=75)
    roll_day = days[-4]
    bars = history(days)
    switch = (bars.session == roll_day) & (clock(bars) >= "12:00")
    bars.loc[switch | (bars.session > roll_day), "symbol"] = "MNQM3"
    bars.attrs["roll_dates"] = (roll_day.date(),)
    shocked = switch if during_switch else bars.session == days[-5]
    bars.loc[shocked, "high"] = 200.0
    prepared = OrthogonalRthArbiter15m().prepare(bars)
    after_roll = prepared.bars.session == days[-3]
    assert prepared.momentum_atr[after_roll].tolist() == pytest.approx([2.0] * after_roll.sum())
    assert prepared.regime[after_roll].tolist() == pytest.approx([1.0] * after_roll.sum())


def test_missing_roll_calendar_and_misaligned_switch_fail_closed():
    strategy = OrthogonalRthArbiter15m()
    bars = history(pd.to_datetime(["2023-03-13", "2023-03-14"]))
    del bars.attrs["roll_dates"]
    with pytest.raises(ValueError, match="requires explicit roll dates"):
        strategy.prepare(bars)
    bars.attrs["roll_dates"] = ()
    assert strategy.run_backtest(bars, {}, Costs()).trades.empty
    with pytest.raises(ValueError, match="vol_cap"):
        strategy.run_backtest(bars, {"vol_cap": 0}, Costs())
    bars.loc[bars.session == pd.Timestamp("2023-03-14"), "symbol"] = "MNQM3"
    with pytest.raises(ValueError, match="switch outside"):
        strategy.prepare(bars)


def test_missing_scheduled_flatten_cannot_carry_into_next_day():
    bars = history(pd.to_datetime(["2023-03-15", "2023-03-16"]), ["09:30", "09:45", "15:30"])
    index = bars.index
    arbiter = SingleSlotArbiter([EngineSpec("a", 0)])
    execution = IntradayExecution(
        {"a": pd.Series(10.0, index=index)}, {"a": StagedStopConfig()}, pd.Series(False, index=index),
    )
    with pytest.raises(ValueError, match="missing scheduled intraday flatten"):
        arbiter.arbitrate(bars, {"a": pd.Series([1, 0, 0, 0, 0, 0], index=index)}, execution=execution)


def test_late_opens_do_not_count_as_rth_session_opens():
    bars = history(pd.to_datetime(["2023-03-15"]), ["09:45", "10:00", "15:45"])
    prepared = OrthogonalRthArbiter15m().prepare(bars)
    assert not prepared.entry_allowed.any()


def test_arbiter_cannot_reopen_after_scheduled_flatten():
    bars = history(pd.to_datetime(["2023-03-15"]), ["15:45", "16:00", "16:15"])
    index = bars.index
    execution = IntradayExecution(
        {"a": pd.Series(10.0, index=index)}, {"a": StagedStopConfig()},
        pd.Series([True, False, False], index=index),
    )
    result = SingleSlotArbiter([EngineSpec("a", 0)]).arbitrate(
        bars, {"a": pd.Series(1, index=index)}, execution=execution,
    )
    assert result.execution.trades.empty
