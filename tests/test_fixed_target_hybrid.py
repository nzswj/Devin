import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders, FixedBracket
from mnq_factory.backtest import BacktestResult
from mnq_factory.intraday import aggregate_minutes
from mnq_factory.strategies.fixed_target_hybrid import DRIVE, FADE, FixedTargetHybrid1m
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave23_fixed_target_hybrid as wave


def minutes():
    index = pd.date_range("2023-02-01 09:30", "2023-02-01 16:40", freq="min", tz="America/New_York")
    return pd.DataFrame(dict(open=100., high=100.25, low=99.75, close=100., volume=1,
                             session=pd.Timestamp("2023-02-01")), index=index.tz_convert("UTC"))


def replay(raw, schedules, benchmark=4000.):
    strategy = FixedTargetHybrid1m()
    bars = aggregate_minutes(raw, "5m")
    orders = {}
    for name in (DRIVE, FADE):
        sides = pd.Series(0, index=bars.index)
        stops = pd.Series(np.nan, index=bars.index)
        targets = stops.copy()
        for decision, side, stop, target in schedules.get(name, ()):
            sides.iloc[decision], stops.iloc[decision], targets.iloc[decision] = side, stop, target
        if name == DRIVE:
            orders[name] = EngineOrders(sides, None, 2.25, fixed_bracket=FixedBracket(stops, min_reward_r=2.))
        else:
            orders[name] = EngineOrders(sides, None, None, fixed_bracket=FixedBracket(stops, targets, 1.5, 2.))
    return strategy.replay(raw, bars, orders, (), capital=pd.Series({2023: benchmark}))


def test_fade_keeps_signal_target_and_stop_and_uses_stop_first_on_1m_tie():
    raw = minutes()
    at = raw.index
    raw.loc[at[30], "high"] = 102.75
    raw.loc[at[31], ["high", "low"]] = [104., 98.]
    result = replay(raw, {FADE: [(5, 1, 98., 103.), (6, 1, 98., 103.)]})
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date, trade.exit_price) == (at[30], at[31], 97.75)
    assert result.trade_engines == (FADE,)


@pytest.mark.parametrize("side", [-1, 1])
def test_fixed_target_gap_at_open_fills_before_later_stop_touch(side):
    raw = minutes()
    at = raw.index
    opening, stop, target = 100. + side * 4, 100. - side * 2, 100. + side * 3
    raw.loc[at[31], ["open", "high", "low"]] = [opening, max(opening, stop), min(opening, stop)]
    result = replay(raw, {FADE: [(5, side, stop, target), (6, side, stop, target)]})
    first = result.trades.iloc[0]
    assert (first.entry_date, first.exit_date, first.exit_price) == (at[30], at[31], opening)
    assert first.net_pnl > 0
    assert result.trades["entry_date"].tolist() == [at[30], at[35]]
    assert result.daily_pnl.sum() == pytest.approx(result.trades["net_pnl"].sum())


@pytest.mark.parametrize("side", [-1, 1])
def test_drive_limit_is_based_on_actual_fill_and_stays_fixed(side):
    raw = minutes()
    at = raw.index
    raw.loc[at[10], ["open", "high", "low", "close"]] = [101., 101.25, 100.75, 101.]
    target = 101. + side * 4.5
    raw.loc[at[11], ["high", "low"]] = [max(101.25, target), min(100.75, target)]
    raw.loc[at[11], "open"] = raw.loc[at[11], "close"] = 101.
    result = replay(raw, {DRIVE: [(1, side, 101. - side * 2, np.nan)]})
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date, trade.exit_price) == (at[10], at[11], target)


def test_invalid_higher_priority_bracket_does_not_block_valid_fade():
    raw = minutes()
    raw.loc[raw.index[31], "high"] = 103.
    result = replay(raw, {DRIVE: [(5, 1, 70., np.nan)], FADE: [(5, 1, 98., 103.)]}, benchmark=420.)
    assert result.trade_engines == (FADE,)
    assert result.trades["exit_price"].tolist() == [103.]


def test_fade_skips_out_of_band_open_and_respects_entry_window():
    raw = minutes()
    raw.loc[raw.index[30], ["open", "high", "close"]] = [101., 101.25, 101.]
    result = replay(raw, {FADE: [(4, 1, 98., 103.), (5, 1, 98., 103.), (60, 1, 98., 103.)]})
    assert result.trades.empty


def test_drive_loss_halts_fade_and_unhit_bracket_flattens_at_cutoff():
    raw = minutes()
    schedule = {DRIVE: [(1, 1, 98., np.nan)], FADE: [(5, 1, 98., 103.)]}
    flat = replay(raw, schedule)
    assert flat.trade_engines == (DRIVE,)
    assert flat.trades["exit_date"].tolist() == [raw.index[-1]]
    raw.loc[raw.index[12], "low"] = 98.
    stopped = replay(raw, schedule)
    assert stopped.trade_engines == (DRIVE,)
    assert stopped.trades["exit_date"].tolist() == [raw.index[12]]


def test_causal_signals_use_opening_range_and_reject_future_vwap_changes():
    raw = minutes()
    bars = aggregate_minutes(raw, "5m")
    bars.iloc[1, :4] = [100., 101.75, 99.75, 101.5]
    bars.iloc[6, :4] = [97., 99., 94., 98.75]
    strategy = FixedTargetHybrid1m()
    orders = strategy.prepare(bars)
    assert orders[DRIVE].entries.iloc[0] == 0
    assert orders[DRIVE].entries.iloc[1] == 1
    assert orders[FADE].entries.iloc[6] == 1
    assert orders[FADE].fixed_bracket.stop.iloc[6] < bars["low"].iloc[6]
    assert orders[FADE].fixed_bracket.target.iloc[6] == 99.75
    future = bars.copy()
    future.iloc[7:, :4] += 50.
    altered = strategy.prepare(future)
    for name in orders:
        pd.testing.assert_series_equal(orders[name].entries.iloc[:7], altered[name].entries.iloc[:7])
        pd.testing.assert_series_equal(orders[name].fixed_bracket.stop.iloc[:7],
                                       altered[name].fixed_bracket.stop.iloc[:7])
    pd.testing.assert_series_equal(orders[FADE].fixed_bracket.target.iloc[:7],
                                   altered[FADE].fixed_bracket.target.iloc[:7])


def test_v12_sample_bar_never_relaxes_to_four_years():
    _, _, checks = next(row for row in wave.IS_BARS if row[0].startswith("Sample"))
    metrics = dict(trade_count=300, years_elapsed=4., includes_2020_and_2022=True)
    assert not wave._meets(metrics, checks)
    assert wave._meets(dict(metrics, years_elapsed=5.), checks)


def test_ledger_preserves_prior_trial_counts_and_blocks_rerun(tmp_path):
    ledger = TrialLedger(tmp_path / "ledger.json")
    assert wave.register(ledger) == 441
    assert ledger.wave_trials(wave.WAVE) == 4
    with pytest.raises(ValueError, match="cannot be replayed"):
        wave.register(ledger)
    assert ledger.total_trials == 441


def test_failed_is_leaves_holdout_sealed(tmp_path, monkeypatch):
    raw = minutes()
    result = replay(raw, {})
    daily = pd.Series(0., index=pd.bdate_range("2020-01-02", "2023-12-29"))
    flat = BacktestResult(result.trades, daily)
    monkeypatch.setattr(wave.shared.wave12, "load", lambda root: (raw, ()))
    monkeypatch.setattr(wave.shared, "_check_dates", lambda *args: None)
    monkeypatch.setattr(wave, "_results", lambda *args: (flat, flat))
    monkeypatch.setattr(wave, "yearly_capital", lambda raw: pd.Series(4000., index=range(2020, 2024)))
    monkeypatch.setattr(wave.shared, "_holdout_data", lambda root: pytest.fail("OOS loader called"))
    monkeypatch.setattr(wave.shared, "_plateau", lambda *args, **kwargs: pytest.fail("plateau called"))
    report = tmp_path / "report.md"
    ledger = TrialLedger(tmp_path / "ledger.json")
    wave.run(tmp_path, report, ledger)
    assert "0/4 passed sealed IS" in report.read_text()
    assert not list(tmp_path.glob("*oos-lock*"))
    original_ledger = ledger.path.read_bytes()
    wave.run(tmp_path, report, ledger, replay_registered=True)
    assert "No new trials were registered; cumulative M remains 441." in report.read_text()
    assert ledger.path.read_bytes() == original_ledger
    assert not list(tmp_path.glob("*oos-lock*"))
