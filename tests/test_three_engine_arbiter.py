from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.three_engine_arbiter import (
    BREAKOUT, MOMENTUM, OPENING, PULLBACK, ThreeEngineArbiter1m, ThreeEngineSignals, expanding_vol_pause,
    prior_day_regimes,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave13_three_engine_arbiter as wave
from scripts import wave19_pr39_audit_vol_gate as wave19


OHLC = ["open", "high", "low", "close"]


def timestamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def minutes(day, start="09:30", end="16:45", price=1000.):
    index = pd.date_range(timestamp(day, start), timestamp(day, end), freq="min")
    return pd.DataFrame(dict(open=price, high=price + .25, low=price - .25, close=price,
                             volume=1, session=pd.Timestamp(day), symbol="H0"), index=index)


def _raw(*days):
    return pd.concat([minutes(day, price=1000.) for day in days])


def _signals(raw, requests, *, vol=None, er=None):
    fifteen, five = (aggregate_minutes(raw, freq) for freq in ("15m", "5m"))
    orders = {}
    for name in (BREAKOUT, PULLBACK, MOMENTUM, OPENING):
        index = five.index if name == OPENING else fifteen.index
        entries, risk = pd.Series(0, index=index), pd.Series(np.nan, index=index)
        for day, clock, stop in requests.get(name, ()):
            indexer = timestamp(day, clock)
            entries.at[indexer], risk.at[indexer] = 1, stop
        orders[name] = EngineOrders(entries, risk, None)
    regimes = pd.DataFrame({"ann_vol20": vol, "ann_vol20_observation": vol, "er20": er},
                           index=pd.DatetimeIndex(raw["session"].unique()),
                           dtype=float)
    return ThreeEngineSignals(fifteen, five, orders, pd.Series(50., index=fifteen.index),
                              pd.Series(50., index=five.index), regimes)


def test_native_clocks_fill_window_and_roll_blackout():
    a, b, c = ("2020-01-06", "2020-01-07", "2020-01-08")
    raw = _raw(a, b, c).drop(timestamp(b, "10:30"))
    signals = _signals(raw, {OPENING: [(a, "10:25", 10), (b, "10:25", 10), (c, "10:25", 10)],
                             MOMENTUM: [(b, "10:30", 10)]})
    result = ThreeEngineArbiter1m().replay(raw, signals, [pd.Timestamp(c).date()])
    assert result.trade_engines == (OPENING, MOMENTUM)
    assert result.trades.entry_date.tolist() == [timestamp(a, "10:30"), timestamp(b, "10:45")]
    assert result.trades.exit_date.tolist() == [timestamp(a, "16:40"), timestamp(b, "16:40")]


def test_simultaneous_engines_use_one_slot_and_incumbent_priority():
    day = "2020-01-06"
    raw = _raw(day)
    signals = _signals(raw, {OPENING: [(day, "09:55", 10)], BREAKOUT: [(day, "09:45", 10)],
                             MOMENTUM: [(day, "09:45", 10)]})
    assert ThreeEngineArbiter1m().replay(raw, signals, []).trade_engines == (MOMENTUM,)


def test_global_daily_loss_halt_resets_and_does_not_count_unrealized_losses():
    a, b = "2020-01-06", "2020-01-07"
    raw = _raw(a, b)
    raw.loc[timestamp(a, "09:50"), "low"] = 997.
    signals = _signals(raw, {OPENING: [(a, "09:45", 2)], MOMENTUM: [(a, "09:45", 2), (b, "09:45", 2)]})
    base = ThreeEngineArbiter1m()
    assert base.replay(raw, signals, []).trade_engines == (OPENING, MOMENTUM, MOMENTUM)
    assert replace(base, max_losses_per_day=1).replay(raw, signals, []).trade_engines == (OPENING, MOMENTUM)
    before_loss = raw.copy()
    before_loss.loc[timestamp(a, "09:50"), "low"] = 999.
    result = replace(base, max_losses_per_day=1).replay(before_loss, signals, [])
    assert result.trades.exit_date.iloc[0] == timestamp(a, "16:40")
    assert result.trades.entry_date.iloc[-1] == timestamp(b, "10:00")


def test_drawdown_activates_only_next_day_and_recovers():
    a, b, c = ("2020-01-06", "2020-01-07", "2020-01-08")
    raw = _raw(a, b, c)
    raw.loc[timestamp(a, "09:50"), "low"] = 969.
    raw.loc[timestamp(b, "10:05"):timestamp(b, "16:45"), OHLC] += 40.
    signals = _signals(raw, {OPENING: [(a, "09:45", 30), (b, "09:45", 8), (c, "09:45", 8)],
                             MOMENTUM: [(a, "09:45", 8), (b, "09:45", 2)]})
    result = ThreeEngineArbiter1m(dd_throttle_pct=.06).replay(raw, signals, [])
    assert result.trade_engines == (OPENING, MOMENTUM, MOMENTUM, OPENING)
    assert result.trades.entry_date.tolist() == [
        timestamp(a, "09:50"), timestamp(a, "10:00"), timestamp(b, "10:00"), timestamp(c, "09:50"),
    ]


def test_vol_sets_stop_cap_and_loss_halt_while_chop_only_skips_named_sleeves():
    a, b = "2020-01-06", "2020-01-07"
    raw = _raw(a, b)
    raw.loc[timestamp(a, "09:55"), "low"] = 997.
    requests = {OPENING: [(a, "09:45", 8), (a, "09:50", 2), (b, "09:45", 8)],
                BREAKOUT: [(a, "09:45", 2), (b, "09:45", 2)], PULLBACK: [(a, "09:45", 2)]}
    signals = _signals(raw, requests, vol=[.26, .25], er=[.1, .9])
    vol = ThreeEngineArbiter1m(vol_regime_max_ann_vol=.25).replay(raw, signals, [])
    assert vol.trade_engines == (OPENING, OPENING)
    assert vol.trades.entry_date.tolist() == [timestamp(a, "09:55"), timestamp(b, "09:50")]
    chop = ThreeEngineArbiter1m(chop_min_er20=.2, max_stop_pct_of_b=.02).replay(raw, signals, [])
    assert chop.trade_engines == (OPENING, PULLBACK, BREAKOUT)


def test_prior_day_rth_indicators_match_formula_ignore_current_day_and_future_roll():
    days = pd.bdate_range("2020-02-24", periods=25)
    closes = pd.Series(1000 + np.cumsum(np.where(np.arange(25) % 2, 4, -2)), index=days)
    frames = [minutes(str(day.date()), start="15:55", end="16:05", price=float(close))
              for day, close in closes.items()]
    raw = pd.concat(frames)
    altered = raw.copy()
    altered.loc[timestamp(str(days[22].date()), "16:00"):, OHLC] += 400.
    rolled = altered["session"].gt(days[22])
    altered.loc[rolled, "symbol"] = "M0"
    original = prior_day_regimes(aggregate_minutes(raw, "5m"))
    changed = prior_day_regimes(aggregate_minutes(altered, "5m"))
    pd.testing.assert_frame_equal(original.iloc[:23], changed.iloc[:23])
    assert original["er20"].iloc[:21].isna().all()
    window = closes.iloc[:21]
    assert original["er20"].iloc[21] == pytest.approx(abs(window.iloc[-1] - window.iloc[0])
                                                     / window.diff().abs().sum())
    assert original["ann_vol20"].iloc[21] == pytest.approx(window.pct_change().std() * np.sqrt(252))
    assert original["trend_return"].iloc[:21].isna().all()
    assert original["trend_return"].iloc[21] == pytest.approx(window.iloc[-1] / window.iloc[0] - 1)
    shorter = prior_day_regimes(aggregate_minutes(raw, "5m"), trend_lookback_sessions=2)
    assert shorter["trend_return"].iloc[3] == pytest.approx(closes.iloc[2] / closes.iloc[0] - 1)


def test_expanding_percentile_excludes_current_and_future_and_counts_only_valid_prior():
    vol = pd.Series([.1, np.nan, .9, .83, np.nan, .92, .2])
    result = expanding_vol_pause(vol, .90, 2)
    assert result.tolist() == [False, False, False, True, False, True, False]
    changed = vol.copy()
    changed.iloc[4:] = 99.
    pd.testing.assert_series_equal(result.iloc[:4], expanding_vol_pause(changed, .90, 2).iloc[:4])
    assert not expanding_vol_pause(pd.Series([.3, .3]), .9, 1).any()
    assert expanding_vol_pause(pd.Series([], dtype=float), .9, 2).empty


def test_no_rth_session_does_not_add_a_carried_vol_observation():
    days = pd.bdate_range("2020-02-24", periods=25)
    prices = 1000 + np.cumsum(np.where(np.arange(len(days)) % 2, 4, -2))
    frames = [
        minutes(str(day.date()), start="08:30" if i == 21 else "15:55",
                end="08:35" if i == 21 else "16:00", price=float(price))
        for i, (day, price) in enumerate(zip(days, prices))
    ]
    regimes = prior_day_regimes(aggregate_minutes(pd.concat(frames), "5m"))
    assert regimes.ann_vol20.iloc[22] == regimes.ann_vol20.iloc[21]
    observations = regimes.ann_vol20_observation
    assert observations.iloc[:21].isna().all()
    assert observations.iloc[21] == regimes.ann_vol20.iloc[21]
    assert pd.isna(observations.iloc[22])
    assert observations.iloc[23] == regimes.ann_vol20.iloc[23]
    assert not expanding_vol_pause(observations.iloc[:24], 0., 2).any()


@pytest.mark.parametrize("engine", [BREAKOUT, PULLBACK, MOMENTUM, OPENING])
def test_vol_pause_prevents_new_entries_for_each_engine(engine):
    days = ("2020-01-06", "2020-01-07", "2020-01-08", "2020-01-09")
    raw = _raw(*days)
    signals = _signals(raw, {engine: [(day, "09:45", 10) for day in days]}, vol=[.1, .9, .83, .2])
    gated = ThreeEngineArbiter1m(vol_pause_expanding_pct=.90, vol_pause_min_obs=2)
    entry_clock = "09:50" if engine == OPENING else "10:00"
    assert gated.replay(raw, signals, []).trades.entry_date.tolist() == [
        timestamp(day, entry_clock) for day in (days[0], days[1], days[3])
    ]


@pytest.mark.parametrize("engine", [MOMENTUM, OPENING])
def test_short_gate_blocks_nonnegative_trend_only_for_shorts(engine):
    days = ("2020-01-06", "2020-01-07", "2020-01-08", "2020-01-09", "2020-01-10")
    raw = _raw(*days)
    signals = _signals(raw, {engine: [(day, "09:45", 10) for day in days]})
    order = signals.orders[engine]
    signed = order.entries.copy()
    signed.loc[[timestamp(day, "09:45") for day in days[:4]]] = -1
    signals = replace(signals, orders={**signals.orders, engine: replace(order, entries=signed)},
                      regimes=signals.regimes.assign(trend_return=[.1, 0., -.1, np.nan, .1]))
    entry_clock = "09:50" if engine == OPENING else "10:00"
    gated = ThreeEngineArbiter1m(short_require_downtrend=True).replay(raw, signals, [])
    assert gated.trades.entry_date.tolist() == [timestamp(day, entry_clock) for day in days[2:]]
    assert gated.trades.side.tolist() == [-1, -1, 1]

    baseline = wave.grid()[0]
    assert baseline.vol_pause_expanding_pct is None and not baseline.short_require_downtrend
    off = baseline.replay(raw, signals, [])
    assert off.trades.entry_date.tolist() == [timestamp(day, entry_clock) for day in days]
    assert off.trades.side.tolist() == [-1, -1, -1, -1, 1]


@pytest.mark.parametrize("kwargs", [{"max_losses_per_day": 0}, {"max_stop_pct_of_b": -1},
                                    {"chop_min_er20": 1.1}, {"vol_regime_max_ann_vol": np.nan},
                                    {"dd_throttle_pct": 0}, {"vol_pause_expanding_pct": np.nan},
                                    {"vol_pause_expanding_pct": 1.1}, {"vol_pause_min_obs": 0},
                                    {"short_require_downtrend": 1}, {"trend_lookback_sessions": -1}])
def test_invalid_throttles(kwargs):
    with pytest.raises(ValueError, match=next(iter(kwargs))):
        ThreeEngineArbiter1m(**kwargs)


@pytest.mark.parametrize("passes", [False, True])
def test_wave13_seals_ten_trials_and_only_certifies_the_best_passing_trial(tmp_path, monkeypatch, passes):
    raw = _raw(*map(str, wave.IS))
    ledger = TrialLedger(tmp_path / "state.json")
    report = tmp_path / "scorecard.md"
    chosen = []
    counts = []
    monkeypatch.setattr(wave.wave12, "load", lambda _: (raw, ()))
    monkeypatch.setattr(ThreeEngineArbiter1m, "prepare", lambda *_: None)
    monkeypatch.setattr(ThreeEngineArbiter1m, "replay", lambda *args: None)

    def metrics(*args, **kwargs):
        counts.append(ledger.total_trials)
        m = {key: value for key, _, value, _, _ in wave.IS_BARS}
        m.update(total_trials=311, without_best_year=.1, years_elapsed=4, stress_net_usd=1,
                 trimmed={"pf": 1.1, "net_usd": 0})
        m["return_drawdown"] = 2. if len(counts) == 4 else 1.3
        m["dsr"] = .8 if passes and len(counts) in (3, 4) else .79
        return m

    def certify(root, received, trial, *args):
        assert received.total_trials == 311 and len(counts) == 10
        chosen.append(trial)
        return "OOS hook called\n"

    monkeypatch.setattr(wave, "summarize_backtests", metrics)
    monkeypatch.setattr(wave, "_certification", certify)
    wave.run(tmp_path, report, ledger)
    assert counts == [311] * 10
    assert ledger.wave_trials(wave.WAVE) == 10
    assert chosen == ([4] if passes else [])
    assert ("OOS not evaluated" in report.read_text()) is not passes
    with pytest.raises(ValueError, match="must not be replayed"):
        wave.run(tmp_path, report, ledger)


@pytest.mark.parametrize("passes", [False, True])
def test_wave19_seals_four_registered_trials_and_only_certifies_the_best_pass(tmp_path, monkeypatch, passes):
    raw = _raw(*map(str, wave19.IS))
    ledger = TrialLedger(tmp_path / "trials.json")
    report = tmp_path / "scorecard.md"
    evaluated, certified = [], []
    monkeypatch.setattr(wave.wave12, "load", lambda _: (raw.iloc[:1], ()))
    with pytest.raises(ValueError, match="expected complete execution sessions"):
        wave19.run(tmp_path, report, ledger)
    assert ledger.total_trials == 323
    assert ledger.wave_trials(wave19.WAVE) == 0
    monkeypatch.setattr(wave.wave12, "load", lambda _: (raw, ()))
    monkeypatch.setattr(ThreeEngineArbiter1m, "prepare", lambda *_: None)
    monkeypatch.setattr(ThreeEngineArbiter1m, "replay", lambda self, *args: self)

    def metrics(minutes, normal, doubled, costs, total, **kwargs):
        assert total == ledger.total_trials == 327
        assert ledger.wave_trials(wave19.WAVE) == 4
        assert normal == doubled and minutes is raw
        evaluated.append(normal)
        m = {key: value for key, _, value, _, _ in wave.IS_BARS}
        m.update(total_trials=total, without_best_year=.1, years_elapsed=4, stress_net_usd=1,
                 trimmed={"pf": 1.1, "net_usd": 0})
        trial = len(evaluated)
        m["return_drawdown"] = float(trial)
        m["dsr"] = .8 if passes and trial in (1, 3) else .79
        return m

    def certify(root, received, trial, config, *args, selection_m, wave_id, axes, plateau_wave):
        assert len(evaluated) == 4 and received is ledger and selection_m == 327
        assert wave_id == wave19.WAVE and plateau_wave == wave19.PLATEAU_WAVE and len(axes) == 6
        assert config.max_stop_pct_of_b == .015
        certified.append(trial)
        return "\nOOS hook called\n"

    monkeypatch.setattr(wave19, "summarize_backtests", metrics)
    monkeypatch.setattr(wave, "_certification", certify)
    wave19.run(tmp_path, report, ledger)
    assert [config.vol_pause_expanding_pct for config in evaluated] == [.90, None, None, .90]
    assert [config.short_require_downtrend for config in evaluated] == [False, True, False, True]
    assert [config.max_stop_pct_of_b for config in evaluated] == [None, None, .015, None]
    assert certified == ([3] if passes else [])
    assert ("No Wave 19 OOS evaluation" in report.read_text()) is not passes
    with pytest.raises(ValueError, match="must not be replayed"):
        wave19.run(tmp_path, report, ledger)


def test_wave19_cli_keeps_generated_report_separate_from_published_scorecard(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    published = tmp_path / "published.md"
    published.write_text("baseline audit and reproduction instructions")
    monkeypatch.setattr(wave19, "PUBLISHED_REPORT", published)
    monkeypatch.setattr(wave19, "run", lambda root, report, ledger: report.write_text("certification"))
    argv = ["wave19", "--data", str(data)]
    monkeypatch.setattr(wave19.sys, "argv", argv)
    wave19.main()
    assert (tmp_path / "wave19_certification.md").read_text() == "certification"

    monkeypatch.setattr(wave19.sys, "argv", [*argv, "--report", str(published)])
    with pytest.raises(SystemExit, match="2"):
        wave19.main()
    assert "cannot overwrite the published scorecard" in capsys.readouterr().err
    assert published.read_text() == "baseline audit and reproduction instructions"
