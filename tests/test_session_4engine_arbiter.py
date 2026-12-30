from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import Costs, backtest
from mnq_factory.strategies.session_4engine_arbiter import (
    Session4EngineArbiter, WINDOWS, _rth_exit_minutes, load_roll_blackouts,
)
from mnq_factory.strategy import get_strategy


def session(day="2023-11-01"):
    index = pd.date_range(f"{day} 09:25", f"{day} 16:00", freq="5min", tz="America/New_York")
    result = pd.DataFrame(
        {"open": 100., "high": 100.25, "low": 99.75, "close": 100., "session": pd.Timestamp(day)},
        index=index,
    )
    result.attrs["timeframe"] = "5m"
    return result


def time(bars, clock):
    return bars.between_time(clock, clock).index[0]


class ProbeStrategy(Session4EngineArbiter):
    def __init__(self, requests, calendar=None):
        super().__init__(calendar)
        self.requests = requests

    def _engine_requests(self, bars, minutes, deadlines):
        return {
            name: pd.Series(np.isin(minutes, self.requests.get(name, ())).astype(int), index=bars.index)
            for name in WINDOWS
        }, np.ones(len(bars))


def test_registered_strategy_needs_five_minute_intraday_input():
    strategy = get_strategy("session_4engine_arbiter")
    assert isinstance(strategy, Session4EngineArbiter)
    bars = session()
    assert not strategy.generate_signals(bars, {}).any()
    assert not strategy.generate_signals(bars.between_time("17:00", "09:29"), {}).any()
    bars.attrs["timeframe"] = "15m"
    with pytest.raises(ValueError, match="5m"):
        strategy.generate_signals(bars, {})
    with pytest.raises(ValueError, match="nonempty"):
        strategy.generate_signals(bars.iloc[0:0], {})


@pytest.mark.parametrize(("name", "window"), WINDOWS.items())
def test_window_applies_to_signal_and_next_open(name, window):
    bars = session()
    first, last = window
    for bar_minute, allowed in [(first - 5, False), (first, True), (last - 5, True), (last, False)]:
        result = ProbeStrategy({name: [bar_minute]}).arbitrate(bars, {})
        assert bool(result.signals.any()) == allowed
        if allowed:
            first_signal = result.signals[result.signals.ne(0)].index[0]
            fill = backtest(bars, result.signals).trades.iloc[0].entry_date
            assert result.active_engine.loc[first_signal] == name
            assert fill == first_signal + pd.Timedelta(minutes=5)


def test_group_halt_and_engine_cap_on_realized_losses():
    bars = session()
    for clock in ("09:35", "09:50"):
        bars.loc[time(bars, clock), ["low", "close"]] = [96, 96]
    for clock in ("09:40", "09:55"):
        bars.loc[time(bars, clock), ["open", "low"]] = [96, 96]
    strategy = ProbeStrategy({"G": [570, 580], "I": [585], "N": [600], "P": [780]})
    result = strategy.arbitrate(bars, {})
    day = pd.Timestamp("2023-11-01")
    assert result.daily_engine_trades == {(day, "G"): 1, (day, "I"): 1}
    assert result.halted_groups == {(day, "MNQ")}
    assert len(backtest(bars, result.signals).trades) == 2


def test_roll_calendar_and_group_state_reset(tmp_path: Path):
    rolls = tmp_path / "rolls.csv"
    rolls.write_text("ts,symbol\n2023-01-01,MNQH3\n2023-09-10,MNQZ3\n", encoding="utf-8")
    calendar = load_roll_blackouts(rolls)
    bars = pd.concat([session("2023-09-11"), session("2023-09-12")])
    strategy = ProbeStrategy({"G": [570]}, calendar)
    result = strategy.arbitrate(bars, {})
    assert result.daily_engine_trades == {(pd.Timestamp("2023-09-12"), "G"): 1}
    fallback = ProbeStrategy({"G": [570]})
    assert not fallback.generate_signals(session("2023-09-14"), {}).any()
    assert calendar.is_blackout(pd.Timestamp("2023-09-11"))


@pytest.mark.parametrize(("day", "exit_clock"), [
    ("2023-11-01", "15:55"), ("2023-11-23", "12:55"), ("2023-11-24", "13:10"),
])
def test_deadline_fills_flat(day, exit_clock):
    bars = session(day)
    strategy = ProbeStrategy({"G": [570]}, RollBlackoutCalendar())
    result = backtest(bars, strategy.generate_signals(bars, {}))
    assert result.trades.iloc[0].exit_date == time(bars, exit_clock)


def test_deadline_still_fills_at_1555_when_1550_bar_is_missing():
    bars = session()
    bars = bars.drop(time(bars, "15:50"))
    strategy = ProbeStrategy({"G": [570]}, RollBlackoutCalendar())
    result = backtest(bars, strategy.generate_signals(bars, {}))
    assert result.trades.iloc[0].exit_date == time(bars, "15:55")


def test_juneteenth_early_close_starts_in_2022():
    sessions = pd.DatetimeIndex(["2021-06-18", "2022-06-20"])
    assert _rth_exit_minutes(sessions).tolist() == [955, 775]


def test_staged_stop_uses_fill_and_applies_locks_and_runner_on_subsequent_bars():
    bars = session()
    for clock, ohlc in {
        "09:35": [110, 111.5, 109, 111],
        "09:40": [111, 113, 110.25, 112],
        "09:45": [112, 115, 111.75, 114],
        "09:50": [114, 114, 112.25, 112.25],
        "09:55": [112, 113, 112, 112],
    }.items():
        bars.loc[time(bars, clock), ["open", "high", "low", "close"]] = ohlc
    strategy = ProbeStrategy({"G": [570]})
    targets = strategy.generate_signals(bars, {})
    assert targets.loc[:time(bars, "09:45")].sum() == 4
    assert targets.loc[time(bars, "09:50")] == 0
    trade = backtest(bars, targets, Costs()).trades.iloc[0]
    assert trade.entry_price == 110
    assert trade.exit_date == time(bars, "09:55")
    assert trade.exit_price == 112


def test_future_prices_cannot_change_past_engine_signals():
    bars = pd.concat([session(day.date()) for day in pd.bdate_range("2023-10-02", periods=22)])
    drift = np.sin(np.arange(len(bars)) / 8)
    bars[["open", "high", "low", "close"]] = bars[["open", "high", "low", "close"]].add(drift, axis=0)
    strategy = Session4EngineArbiter()
    past = bars.iloc[:-19]
    full = strategy.generate_signals(bars, {})
    assert full.any()
    pd.testing.assert_series_equal(full.loc[past.index], strategy.generate_signals(past, {}))
