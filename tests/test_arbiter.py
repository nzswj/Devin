from datetime import date

import numpy as np
import pandas as pd
import pytest

from conftest import make_bars
from mnq_factory.arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from mnq_factory.backtest import Costs, backtest


def intraday(opens, session_sizes=None):
    sizes = [len(opens)] if session_sizes is None else session_sizes
    days = pd.bdate_range("2024-03-13", periods=len(sizes))
    timestamps = [
        day.tz_localize("UTC") - pd.Timedelta(hours=2) + pd.Timedelta(minutes=30 * bar)
        for day, size in zip(days, sizes) for bar in range(size)
    ]
    bars = make_bars(timestamps, opens, opens)
    bars["session"] = days.repeat(sizes)
    return bars, days


def arbitrate(bars, engines, config=ArbiterConfig(), **targets):
    return SingleSlotArbiter(engines, config).arbitrate(
        bars, {name: pd.Series(values, index=bars.index) for name, values in targets.items()},
    )


def test_priority_ties_and_non_preemption():
    bars, _ = intraday([100] * 6)
    result = arbitrate(
        bars, [EngineSpec("slow", 5), EngineSpec("first", 0), EngineSpec("second", 0)],
        slow=[1, 1, 0, 1, 1, 0], first=[0, -1, -1, -1, 0, 0], second=[0, -1, -1, 1, 1, 1],
    )
    assert result.signals.tolist() == [1, 1, 0, -1, 0, 1]
    assert result.active_engine.tolist() == ["slow", "slow", None, "first", None, "second"]


def test_resting_stop_exits_at_stop_fill_and_blocks_same_bar_reentry():
    bars, _ = intraday([100, 100, 90, 110, 110])
    requests = {"trend": pd.Series([1, 0, 1, 0, 0], index=bars.index)}
    seen = []

    def resting_stop(i, engine, side, entry, entered):
        seen.append((i, engine, side, entry, entered))
        return 90.0 if i == 2 else None

    arbiter = SingleSlotArbiter([EngineSpec("trend", 0)])
    result = arbiter.arbitrate(bars, requests, stop_fill=resting_stop, should_hold=lambda *_: True)
    assert seen == [(1, "trend", 1, 100, True), (2, "trend", 1, 100, False)]
    assert result.signals.tolist() == [1, 1, 0, 0, 0]
    simulation = backtest(bars, result.signals, stop_fills=result.stop_fills)
    assert simulation.trades.exit_date.tolist() == [bars.index[2]]
    assert simulation.trades.exit_price.tolist() == [90]
    assert simulation.daily_pnl.sum() == pytest.approx(-22.24)


def test_caps_count_filled_entries_not_intents_and_reset_by_exchange_session():
    bars, days = intraday([100] * 8, [4, 4])
    result = arbitrate(
        bars, [EngineSpec("a", 0, 1), EngineSpec("b", 1, 1)],
        a=[1, 0, 1, 1, 0, 1, 0, 1], b=[0, 0, -1, 0, 0, -1, 0, -1],
    )
    assert result.signals.tolist() == [1, 0, -1, 0, 0, 1, 0, -1]
    assert result.daily_engine_trades == {(days[0], "a"): 1, (days[0], "b"): 1, (days[1], "a"): 1}
    assert backtest(bars, result.signals).trades.entry_date.tolist() == list(bars.index[[1, 3, 6]])


def test_cap_uses_fill_session_for_order_at_session_boundary():
    bars, days = intraday([100] * 6, [3, 3])
    result = arbitrate(bars, [EngineSpec("a", 0, 1)], a=[1, 0, 1, 0, 1, 0])
    assert result.signals.tolist() == [1, 0, 1, 0, 0, 0]
    assert result.daily_engine_trades == {(days[0], "a"): 1, (days[1], "a"): 1}
    assert backtest(bars, result.signals).trades.entry_date.tolist() == list(bars.index[[1, 3]])


@pytest.mark.parametrize("limits", [
    {"group_max_daily_losses": {"g": 1}},
    {"group_loss_halt_dollars": {"g": 2.4}},
])
def test_group_halts_after_realized_loss_including_cost_and_only_for_exit_session(limits):
    bars, days = intraday([100, 100, 101, 103, 103, 105, 105, 106], [2, 4, 2])
    bars.loc[bars.index[-1], ["close", "high"]] = 109
    config = ArbiterConfig(costs=Costs().doubled(), **limits)
    result = arbitrate(
        bars, [EngineSpec("a", 0, group="g"), EngineSpec("b", 1, group="g"),
               EngineSpec("c", 2, group="other")],
        config, a=[1, 0, 0, 0, 0, 0, 0, 0], b=[0, 0, 1, 1, 0, 0, 1, 1], c=[0, 0, 1, 0, 0, 0, 0, 0],
    )
    assert result.active_engine.tolist() == ["a", None, "c", None, None, None, "b", "b"]
    assert result.halted_groups == {(days[1], "g")}
    trades = backtest(bars, result.signals, config.costs).trades
    assert trades.entry_date.tolist() == list(bars.index[[1, 3, 7]])
    assert trades.exit_date.tolist() == list(bars.index[[2, 4, 7]])
    assert trades.net_pnl.tolist() == pytest.approx([-2.48, -4.48, 1.52])


def test_group_dollar_halt_counts_realized_winners_and_stays_latched():
    bars, days = intraday([100, 100, 104, 100, 95, 100, 100, 100])
    config = ArbiterConfig(group_loss_halt_dollars={"g": 8})
    result = arbitrate(
        bars, [EngineSpec("a", 0, group="g")], config, a=[1, 0, 1, 0, 1, 0, 1, 1],
    )
    assert result.signals.tolist() == [1, 0, 1, 0, 1, 0, 0, 0]
    assert result.halted_groups == {(days[0], "g")}
    assert backtest(bars, result.signals).trades.net_pnl.tolist() == pytest.approx(
        [5.76, -12.24, -2.24],
    )


def test_group_dollar_halt_at_exact_limit_despite_float_rounding():
    bars, days = intraday([100] * 4)
    config = ArbiterConfig(
        costs=Costs(commission_per_side=0.61), group_loss_halt_dollars={"g": 2.22},
    )
    result = arbitrate(
        bars, [EngineSpec("a", 0, group="g")], config, a=[1, 0, 1, 0],
    )
    assert result.signals.tolist() == [1, 0, 0, 0]
    assert result.halted_groups == {(days[0], "g")}


def test_direction_change_waits_for_exit_loss_to_be_known():
    bars, days = intraday([100, 100, 98, 90])
    result = arbitrate(
        bars, [EngineSpec("a", 0, group="g")], ArbiterConfig(group_max_daily_losses={"g": 1}),
        a=[1, -1, -1, -1],
    )
    assert result.signals.tolist() == [1, 0, 0, 0]
    assert result.halted_groups == {(days[0], "g")}
    assert backtest(bars, result.signals).trades.net_pnl.tolist() == pytest.approx([-6.24])


def test_final_liquidation_is_included_in_halt_diagnostics():
    bars, days = intraday([100, 100])
    result = arbitrate(
        bars, [EngineSpec("a", 0, group="g")], ArbiterConfig(group_max_daily_losses={"g": 1}),
        a=[1, 1],
    )
    assert result.halted_groups == {(days[0], "g")}


@pytest.mark.parametrize("flatten", [True, False])
def test_roll_blackout_at_session_open_and_optional_flatten(flatten):
    bars, days = intraday([100] * 7, [2, 3, 2])
    config = ArbiterConfig(
        blackout_calendar=RollBlackoutCalendar([date(2024, 3, 14)]), flatten_on_blackout=flatten,
    )
    result = arbitrate(bars, [EngineSpec("a", 0)], config, a=[1, 1, 1, 0, 1, 1, 1])
    assert result.signals.tolist() == ([1, 0, 0, 0, 0, 1, 1] if flatten else [1, 1, 1, 0, 0, 1, 1])
    assert result.daily_engine_trades == {(days[0], "a"): 1, (days[2], "a"): 1}
    trades = backtest(bars, result.signals).trades
    assert trades.exit_date.iloc[0] == bars.index[2 if flatten else 4]


def test_roll_blackout_blocks_entry_target_before_first_blackout_open():
    bars, days = intraday([100] * 4, [1, 2, 1])
    config = ArbiterConfig(blackout_calendar=RollBlackoutCalendar([days[1]]), flatten_on_blackout=False)
    result = arbitrate(bars, [EngineSpec("a", 0)], config, a=[1, 1, 1, 0])
    assert result.signals.eq(0).all()
    assert result.daily_engine_trades == {}
    assert backtest(bars, result.signals).trades.empty


def test_quarterly_calendar_includes_third_fridays_and_calendar_day_buffers():
    calendar = RollBlackoutCalendar.quarterly_cme_equity_rolls(2023, 2024, days_after=1)
    for friday in ("2023-12-15", "2024-03-15", "2024-06-21", "2024-09-20", "2024-12-20"):
        friday = pd.Timestamp(friday, tz="America/New_York")
        assert calendar.is_blackout(friday - pd.Timedelta(days=1))
        assert calendar.is_blackout(friday)
        assert calendar.is_blackout(friday + pd.Timedelta(days=1))
        assert not calendar.is_blackout(friday + pd.Timedelta(days=2))
    assert not calendar.is_blackout(date(2022, 12, 16))
    assert not RollBlackoutCalendar().is_blackout(date(2024, 3, 15))
    with pytest.raises(ValueError, match="start_year"):
        RollBlackoutCalendar.quarterly_cme_equity_rolls(2024, 2023)
    with pytest.raises(ValueError, match="nonnegative"):
        RollBlackoutCalendar.quarterly_cme_equity_rolls(2024, 2024, days_before=-1)


def test_quarterly_calendar_accepts_unsigned_numpy_window_lengths():
    calendar = RollBlackoutCalendar.quarterly_cme_equity_rolls(
        2024, 2024, days_before=np.uint64(1), days_after=np.uint64(1),
    )
    assert not calendar.is_blackout(date(2024, 3, 13))
    assert calendar.is_blackout(date(2024, 3, 14))
    assert calendar.is_blackout(date(2024, 3, 15))
    assert calendar.is_blackout(date(2024, 3, 16))
    assert not calendar.is_blackout(date(2024, 3, 17))


def test_future_prices_and_targets_do_not_change_past_decisions():
    bars, _ = intraday([100, 110, 105, 110])
    revised, _ = intraday([100, 110, 200, 110])
    engines = [EngineSpec("a", 0, group="g"), EngineSpec("b", 1)]
    config = ArbiterConfig(group_max_daily_losses={"g": 1})
    base = arbitrate(bars, engines, config, a=[1, 0, 1, 1], b=[0, 0, -1, -1])
    later = arbitrate(revised, engines, config, a=[1, 0, 1, -1], b=[0, 0, -1, 1])
    pd.testing.assert_series_equal(base.signals.iloc[:2], later.signals.iloc[:2])
    assert base.active_engine.iloc[2] == "b"
    assert later.active_engine.iloc[2] == "a"


def test_no_requests_leaves_outputs_flat():
    bars, _ = intraday([100, 100])
    result = arbitrate(bars, [EngineSpec("a", 0)], a=[0, 0])
    assert result.signals.eq(0).all() and result.active_engine.isna().all()
    assert result.daily_engine_trades == {} and result.halted_groups == set()


def test_validation_rejects_invalid_configuration_and_inputs():
    with pytest.raises(ValueError, match="positive integer"):
        EngineSpec("a", 0, 0)
    with pytest.raises(ValueError, match="loss counts"):
        ArbiterConfig(group_max_daily_losses={"g": 0})
    with pytest.raises(ValueError, match="dollar limits"):
        ArbiterConfig(group_loss_halt_dollars={"g": float("inf")})
    with pytest.raises(ValueError, match="at least one engine"):
        SingleSlotArbiter([])
    with pytest.raises(ValueError, match="unique"):
        SingleSlotArbiter([EngineSpec("a", 0), EngineSpec("a", 1)])
    bars, _ = intraday([100, 100])
    arbiter = SingleSlotArbiter([EngineSpec("a", 0)])
    with pytest.raises(ValueError, match="nonempty"):
        arbiter.arbitrate(bars.iloc[:0], {})
    with pytest.raises(ValueError, match="registered"):
        arbiter.arbitrate(bars, {})
    with pytest.raises(ValueError, match="aligned"):
        arbiter.arbitrate(bars, {"a": pd.Series([0, 1])})
    with pytest.raises(ValueError, match="must be -1"):
        arbiter.arbitrate(bars, {"a": pd.Series([0, 2], index=bars.index)})
