import json

import pandas as pd
import pytest

from mnq_factory.intraday import aggregate_minutes
from mnq_factory.strategies.wave10_high_snr_arbiter import SESSIONS, Wave10HighSnrArbiter
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave10_t1


def timestamp(day, time):
    return pd.Timestamp(f"{day} {time}", tz="America/New_York").tz_convert("UTC")


def rth(days, frequency="5min"):
    frames = []
    for day in days:
        idx = pd.date_range(timestamp(day, "09:30"), timestamp(day, "16:00"), freq=frequency, inclusive="left")
        frames.append(pd.DataFrame(dict(open=100., high=102., low=98., close=100., volume=1,
                                        session=pd.Timestamp(day), symbol="H4", source="fixture"), index=idx))
    bars = pd.concat(frames)
    bars.attrs["timeframe"] = "5m" if frequency == "5min" else "1m"
    return bars


def test_three_engines_are_causal_and_entry_windows_use_the_next_open():
    days = pd.bdate_range("2024-01-02", periods=8).date
    bars = rth(days)
    day = days[-2]
    ohlc = ["open", "high", "low", "close"]
    bars.loc[timestamp(day, "09:30"), ohlc] = [103, 107, 103, 107]
    bars.loc[timestamp(day, "10:15"):timestamp(day, "10:30"), ohlc] = [100, 100.25, 99.75, 100]
    bars.loc[timestamp(day, "10:35"), ohlc] = [104, 111, 104, 111]
    bars.loc[timestamp(day, "11:55"), ohlc] = [100, 107, 99, 106]
    bars.loc[timestamp(day, "13:25"), ohlc] = [109, 116, 109, 116]
    bars.loc[timestamp(day, "15:25"), ohlc] = [109, 118, 109, 118]
    bars.loc[timestamp(days[-1], "09:30"): , ohlc] += 500
    bars.loc[timestamp(days[-1], "09:30"): , "symbol"] = "M4"
    strategy = Wave10HighSnrArbiter()
    intents = strategy.signals(bars)
    assert intents.at[timestamp(day, "09:30"), "opening"] == 1
    assert intents.at[timestamp(day, "10:35"), "midday"] == 1
    assert intents.at[timestamp(day, "13:25"), "afternoon"] == 1
    assert intents.at[timestamp(day, "15:25"), "afternoon"] == 0
    for name, (start, end) in SESSIONS.items():
        fills = (intents.index[intents[name].ne(0)] + pd.Timedelta(minutes=5)).tz_convert("America/New_York")
        assert ((fills.hour * 60 + fills.minute >= start) & (fills.hour * 60 + fills.minute < end)).all()
    cutoff = timestamp(day, "13:25")
    pd.testing.assert_frame_equal(intents.loc[:cutoff], strategy.signals(bars.loc[:cutoff]))
    assert intents.loc[timestamp(days[-1], "09:30"), "opening"] == 0


def test_roll_gap_does_not_manufacture_an_opening_signal():
    days = pd.bdate_range("2024-01-02", periods=7).date
    bars = rth(days)
    t = timestamp(days[-1], "09:30")
    columns = ["open", "high", "low", "close"]
    bars.loc[t:, columns] += 500
    bars.loc[t:, "symbol"] = "M4"
    bars.loc[t, columns] = [600, 604, 600, 604]
    assert Wave10HighSnrArbiter().signals(bars).at[t, "opening"] == 0


@pytest.mark.parametrize("loss_cap, count", [(1, 1), (2, 2)])
def test_magnified_stop_uses_actual_loss_for_group_halt_and_blacks_out_roll(monkeypatch, loss_cap, count):
    live, blocked, reset = "2024-01-02", "2024-01-03", "2024-01-04"
    raw = rth([live, blocked, reset], "min")
    for time in ("09:36", "10:36"):
        raw.at[timestamp(live, time), "low"] = 94
    bars = aggregate_minutes(raw, "5m")

    def intents(self, frame):
        result = pd.DataFrame({**dict.fromkeys(SESSIONS, 0), "atr": 2.}, index=frame.index)
        for day in (live, blocked, reset):
            for name, time in zip(SESSIONS, ("09:30", "10:30", "13:30")):
                result.at[timestamp(day, time), name] = 1
        return result

    monkeypatch.setattr(Wave10HighSnrArbiter, "signals", intents)
    capital = pd.Series({2024: 10_000.})
    result = Wave10HighSnrArbiter(daily_loss_limit=loss_cap).run(
        bars, [pd.Timestamp(blocked).date()], bars_1m=raw, capital=capital,
    )
    trades = result.trades
    assert len(trades) == count + 1
    assert trades.entry_date.tolist() == [timestamp(live, "09:35"), timestamp(live, "10:35")][:count] + [timestamp(reset, "09:35")]
    assert trades.exit_date.tolist() == [timestamp(live, "09:36"), timestamp(live, "10:36")][:count] + [timestamp(reset, "15:55")]
    assert trades.exit_price.tolist() == [95.75] * count + [100.]
    assert result.daily_pnl.sum() == pytest.approx(trades.net_pnl.sum())


def test_initial_stop_gap_and_tightening_use_raw_minute_prices(monkeypatch):
    day = "2024-01-02"
    raw = rth([day], "min")
    raw.loc[timestamp(day, "09:35"), ["high", "close"]] = [105, 104]
    raw.loc[timestamp(day, "09:36"), ["open", "high", "low", "close"]] = [104, 104, 99, 100]
    raw.loc[timestamp(day, "10:35"), ["open", "high", "low", "close"]] = [95, 99, 94, 98]

    def intents(self, frame):
        result = pd.DataFrame({**dict.fromkeys(SESSIONS, 0), "atr": 2.}, index=frame.index)
        result.at[timestamp(day, "09:30"), "opening"] = 1
        result.at[timestamp(day, "10:30"), "midday"] = 1
        return result

    monkeypatch.setattr(Wave10HighSnrArbiter, "signals", intents)
    result = Wave10HighSnrArbiter(daily_loss_limit=2).run(
        aggregate_minutes(raw, "5m"), [], bars_1m=raw, capital=pd.Series({2024: 10_000.}),
    )
    assert result.trades.exit_date.tolist() == [timestamp(day, "09:36"), timestamp(day, "10:35")]
    assert result.trades.entry_price.tolist() == [100., 95.]
    assert result.trades.exit_price.tolist() == [100.75, 94.75]


def test_no_signal_is_flat_and_bad_configuration_is_rejected():
    raw = rth(["2024-01-02"], "min")
    result = Wave10HighSnrArbiter().run(aggregate_minutes(raw, "5m"), [], bars_1m=raw)
    assert result.trades.empty and result.daily_pnl.tolist() == [0.]
    with pytest.raises(ValueError, match="5m session bars"):
        Wave10HighSnrArbiter().signals(raw)
    with pytest.raises(ValueError, match="daily_loss_limit"):
        Wave10HighSnrArbiter(daily_loss_limit=3)


def test_is_target_failure_stops_before_loading_oos_and_keeps_cumulative_count(tmp_path, monkeypatch):
    metrics = {"annual_return": .21, "max_drawdown": .15, "return_drawdown": 1.4, "pf": 1.65,
               "sharpe": 1.1, "recovery_days": 150}
    gate = wave10_t1.is_gate(metrics)
    assert gate == dict(passed=False, redline_failures=[], target_failures=["annual_return"])
    assert wave10_t1.is_gate(dict(metrics, annual_return=.22))["passed"]
    row = dict(trial=1, center=True, gate=gate, metrics=metrics)
    ledger = TrialLedger(tmp_path / "trials.json")
    ledger.seed_if_empty("prior", "research", 225)
    ledger.seed_if_empty("prior", "research", 225)
    ledger.record_wave(wave10_t1.WAVE, wave10_t1.STRATEGY, 1)
    assert ledger.total_trials == 226
    (tmp_path / "is-trials.jsonl").write_text(json.dumps(row))
    (tmp_path / "locked-winner.json").write_text(json.dumps(dict(winner=row, n=1, cumulative=226)))

    def unexpected_load(*args):
        pytest.fail("IS rejection must not load market data for holdout")

    monkeypatch.setattr(wave10_t1, "load", unexpected_load)
    with pytest.raises(ValueError, match="OOS blocked.*annual_return"):
        wave10_t1.holdout(tmp_path, [], tmp_path, ledger)
    assert not (tmp_path / "oos-result.json").exists()
    assert len(tuple(wave10_t1.grid())) == 18
