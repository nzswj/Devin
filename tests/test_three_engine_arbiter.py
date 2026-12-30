from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.three_engine_arbiter import (
    BREAKOUT, MOMENTUM, OPENING, PULLBACK, ThreeEngineArbiter1m, ThreeEngineSignals, prior_day_regimes,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave13_three_engine_arbiter as wave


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
    regimes = pd.DataFrame({"ann_vol20": vol, "er20": er}, index=pd.DatetimeIndex(raw["session"].unique()),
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


@pytest.mark.parametrize("kwargs", [{"max_losses_per_day": 0}, {"max_stop_pct_of_b": -1},
                                    {"chop_min_er20": 1.1}, {"vol_regime_max_ann_vol": np.nan},
                                    {"dd_throttle_pct": 0}])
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
