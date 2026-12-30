from dataclasses import replace
import json

import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.session_runner_arbiter import (
    LOCKED_OPEN, MACRO, OPEN, POWER, SLEEVES, SessionRunnerArbiter1m, SessionRunnerSignals,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave11_track2_open_hour_eod_runner as wave11
from scripts import wave21_pure_5m_3window_arbiter as wave


DAY = "2020-02-10"
OHLC = ["open", "high", "low", "close"]


def ts(clock, day=DAY):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def minutes(day=DAY, start="07:00", end="16:45", price=100., spread=.25):
    index = pd.date_range(ts(start, day), ts(end, day), freq="min")
    return pd.DataFrame(dict(open=price, high=price + spread, low=price - spread, close=price,
                             volume=1, session=pd.Timestamp(day), source="synthetic"), index=index)


def breakout(raw, start, end, price=100., side=1, day=DAY):
    op, cl = price, price + side * 3
    raw.loc[ts(start, day):ts(end, day), OHLC] = [op, max(op, cl) + .25, min(op, cl) - .25, cl]


def assert_causal(raw, sleeve, decision, end, side=1):
    config = SessionRunnerArbiter1m()
    original = config.prepare(raw).orders[sleeve]
    future = raw.copy()
    future.loc[ts(end) + pd.Timedelta(minutes=1):, OHLC] += 500
    future.loc[ts(end) + pd.Timedelta(minutes=1):, "volume"] = 1_000_000
    for candidate in (future, raw.loc[:ts(end)]):
        actual = config.prepare(candidate).orders[sleeve]
        for attr in ("entries", "risk_points"):
            pd.testing.assert_series_equal(getattr(original, attr).loc[:ts(decision)],
                                           getattr(actual, attr).loc[:ts(decision)], check_freq=False)
    assert original.entries.loc[ts(decision)] == side
    assert not original.entries.loc[:ts(decision)].iloc[:-1].any()
    assert original.reward_r is None


@pytest.mark.parametrize("side", [1, -1])
def test_macro_use_completed_range_and_no_future_bars(side):
    raw = minutes()
    breakout(raw, "08:45", "08:49", side=side)
    assert_causal(raw, MACRO, "08:45", "08:49", side)
    missing_range = raw.drop(raw.loc[ts("08:35"):ts("08:39")].index)
    assert not SessionRunnerArbiter1m().prepare(missing_range).orders[MACRO].entries.any()


def test_cash_open_matches_exact_trial08_and_has_no_lookahead():
    prior = [minutes(day.date().isoformat(), "09:30", "10:00", 80. + offset, 4.)
             for offset, day in enumerate(pd.bdate_range(end="2020-02-07", periods=21))]
    current = minutes(price=101., spread=.75)
    breakout(current, "09:45", "09:49", price=101.)
    raw = pd.concat([*prior, current])
    raw.attrs["timeframe"] = "1m"
    assert LOCKED_OPEN == wave11.grid()[7]
    config = SessionRunnerArbiter1m()
    signals = config.prepare(raw)
    expected, _ = wave11.grid()[7].orders(signals.bars_5m)
    alternate = replace(config, macro_min_efficiency=.64, power_min_efficiency=.64,
                        new_sleeves_stop_atr_mult=1.25, new_sleeves_trail_atr_mult=4.)
    for order in (signals.orders[OPEN], alternate.prepare(raw).orders[OPEN]):
        pd.testing.assert_series_equal(order.entries, expected.entries)
        pd.testing.assert_series_equal(order.risk_points, expected.risk_points)
    assert_causal(raw, OPEN, "09:45", "09:49")


@pytest.mark.parametrize("side", [1, -1])
def test_power_breaks_midday_range_with_causal_rth_vwap(side):
    raw = minutes()
    breakout(raw, "13:45", "13:49", side=side)
    assert_causal(raw, POWER, "13:45", "13:49", side)
    config = SessionRunnerArbiter1m()
    blocked = raw.copy()
    blocked.loc[ts("09:30"):ts("11:59"), OHLC] += side * 20
    blocked.loc[ts("09:30"):ts("11:59"), "volume"] = 1_000
    assert not config.prepare(blocked).orders[POWER].entries.any()
    pre_rth = raw.copy()
    pre_rth.loc[:ts("09:29"), OHLC] += side * 20
    pre_rth.loc[:ts("09:29"), "volume"] = 1_000
    assert config.prepare(pre_rth).orders[POWER].entries.loc[ts("13:45")] == side
    wider_range = raw.copy()
    wider_range.loc[ts("12:00"), ["low", "high"]] = [95., 105.]
    assert not config.prepare(wider_range).orders[POWER].entries.any()


def replay(raw, requests):
    bars = aggregate_minutes(raw, "5m")
    orders = {}
    for sleeve in SLEEVES:
        entries = pd.Series(0, index=bars.index)
        risk = pd.Series(float("nan"), index=bars.index)
        for stamp, points in requests.get(sleeve, ()):
            entries.loc[stamp], risk.loc[stamp] = 1, points
        orders[sleeve] = EngineOrders(entries, risk, None)
    signals = SessionRunnerSignals(bars, orders, pd.Series(1., index=bars.index))
    return SessionRunnerArbiter1m().replay(raw, signals, ())


def test_only_the_three_named_5m_sleeves_are_registered():
    config = SessionRunnerArbiter1m()
    raw = minutes()
    signals = config.prepare(raw)
    assert signals.bars_5m.attrs["timeframe"] == "5m"
    assert tuple(signals.orders) == ("macro_0830", "open_0930", "power_1400")
    assert config.replay(raw, signals, ()).trades.empty
    extra = dict(signals.orders, pr15=signals.orders[MACRO])
    with pytest.raises(ValueError, match="exactly the registered engine names"):
        config.replay(raw, replace(signals, orders=extra), ())


@pytest.mark.parametrize(("sleeve", "signal", "fill"), [
    (MACRO, "09:10", "09:15"), (OPEN, "10:25", "10:30"), (POWER, "14:55", "15:00"),
])
def test_each_fill_window_uses_same_cap_and_flatten(sleeve, signal, fill):
    raw = minutes(price=1000.)
    # $400 annual B means the four-point stop equals the 2% limit.
    above_cap = replay(raw, {sleeve: [(ts(signal), 4.25)]})
    assert above_cap.trades.empty
    raw.loc[ts("16:40"), OHLC] += 5
    result = replay(raw, {sleeve: [(ts(signal), 4.)]})
    trade, = result.trades.itertuples()
    assert result.trade_engines == (sleeve,)
    assert (trade.entry_date, trade.exit_date, trade.exit_price) == (ts(fill), ts("16:40"), 1005.)
    assert replay(raw, {sleeve: [(ts(fill), 4.)]}).trades.empty


@pytest.mark.parametrize(("loser", "decision", "fill", "later"), [
    (MACRO, "08:45", "08:50", {OPEN: "09:45", POWER: "13:45"}),
    (OPEN, "09:45", "09:50", {POWER: "13:45"}),
])
def test_first_net_loss_halts_later_sleeves_then_resets(loser, decision, fill, later):
    raw = pd.concat([minutes(price=1000.), minutes("2020-02-11", price=1000.)])
    raw.loc[ts(fill), OHLC] = [1100., 1100.25, 1095., 1095.]
    later_requests = {name: [(ts(clock), 4.)] for name, clock in later.items()}
    assert replay(raw, later_requests).trade_engines == (next(iter(later)),)
    result = replay(raw, {loser: [(ts(decision), 4.)], **later_requests,
                          POWER: [(ts(later[POWER]), 4.), (ts("13:45", "2020-02-11"), 4.)]})
    first, second = result.trades.itertuples()
    assert result.trade_engines == (loser, POWER)
    assert (first.entry_date, first.exit_date, first.entry_price, first.exit_price) == (
        ts(fill), ts(fill), 1100., 1095.75,
    )
    assert second.entry_date == ts("13:50", "2020-02-11")


def test_is_failure_seals_oos_and_registers_all_trials_before_first_replay(tmp_path, monkeypatch):
    ledger = TrialLedger(tmp_path / "ledger.json")
    report = tmp_path / wave.REPORT.name
    raw = pd.concat([minutes(day.isoformat(), end="08:10") for day in wave.IS])

    replay_without_check = SessionRunnerArbiter1m.replay

    def checked_replay(self, *args, **kwargs):
        assert ledger.total_trials == wave.LOCKED_M
        assert ledger.wave_trials(wave.WAVE) == 8
        return replay_without_check(self, *args, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("IS failure must not open the holdout or run the plateau")

    monkeypatch.setattr(wave.wave13.wave12, "load", lambda root: (raw, ()))
    monkeypatch.setattr(SessionRunnerArbiter1m, "replay", checked_replay)
    monkeypatch.setattr(wave.wave13, "_holdout_data", forbidden)
    monkeypatch.setattr(wave.wave13, "_plateau", forbidden)
    wave.run(tmp_path, report, ledger)
    assert len(set(wave.grid())) == 8
    entries = json.loads(ledger.path.read_text())
    assert sum(entry["trials"] for entry in entries[:-8]) == 343
    assert [json.loads(entry["notes"])["trial"] for entry in entries[-8:]] == list(range(1, 9))
    assert "0/8 passed IS. No Wave 21 OOS evaluation." in report.read_text()
    assert not list(tmp_path.glob("*-oos-lock.json"))
    with pytest.raises(ValueError, match="must not be replayed"):
        wave.run(tmp_path, report, ledger)


@pytest.mark.parametrize("missing", ["mnq_1m_2020_2026.csv.gz", "mnq_roll_dates.csv"])
def test_missing_is_input_leaves_trial_ledger_unchanged(tmp_path, missing):
    ledger = TrialLedger(tmp_path / "ledger.json")
    report = tmp_path / wave.REPORT.name
    if missing == "mnq_roll_dates.csv":
        raw = pd.concat([minutes(day.isoformat(), "09:30", "09:30") for day in wave.IS])
        raw[OHLC + ["volume"]].to_csv(tmp_path / "mnq_1m_2020_2026.csv.gz", index_label="ts")
        ledger.seed_if_empty(wave.history())
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    with pytest.raises(FileNotFoundError) as error:
        wave.run(tmp_path, report, ledger)

    assert error.value.filename == str(tmp_path / missing)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
    assert ledger.wave_trials(wave.WAVE) == 0


def test_passing_is_locks_holdout_before_loading_and_refuses_repeat(tmp_path, monkeypatch):
    ledger = TrialLedger(tmp_path / "ledger.json")
    report = tmp_path / wave.REPORT.name
    lock = tmp_path / f"ledger.json.{wave.WAVE}-oos-lock.json"
    loads = []

    def sample(span):
        first, last = (day.isoformat() for day in span)
        trading_day = minutes(first, start="07:00", price=1000.)
        breakout(trading_day, "08:45", "08:49", price=1000., day=first)
        trading_day.loc[ts("16:40", first), OHLC] += 5
        return pd.concat([trading_day, minutes(last, end="08:10", price=1000.)])

    raw = sample(wave.IS)

    def holdout(root):
        loads.append(root)
        registered = json.loads(lock.read_text())
        assert 1 <= registered["trial"] <= 8
        assert registered["selection_M"] == 351
        assert registered["cumulative_M"] == 359
        return pd.concat([raw, sample(wave.OOS)]), ()

    monkeypatch.setattr(wave.wave13.wave12, "load", lambda root: (raw, ()))
    monkeypatch.setattr(wave.wave13, "is_failures", lambda metrics: [])
    monkeypatch.setattr(wave.wave13, "_holdout_data", holdout)
    wave.run(tmp_path, report, ledger)
    text = report.read_text()
    assert "one OOS evaluation" in text
    assert "## Hard gates" in text
    assert "## ±20% IS axial plateau" in text
    assert "| Sleeve | macro_0830 | open_0930 | power_1400 |" in text
    assert "## Tradeify 50K" in text
    assert loads == [tmp_path]
    with pytest.raises(ValueError, match="OOS is already locked"):
        wave.run(tmp_path, report, ledger)
    assert loads == [tmp_path]
