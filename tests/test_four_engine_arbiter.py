from dataclasses import replace
from datetime import time
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.four_engine_arbiter import IBS_MR, FourEngineArbiter1m
from mnq_factory.strategies.three_engine_arbiter import (
    BREAKOUT, MOMENTUM, OPENING, PULLBACK, ThreeEngineArbiter1m, ThreeEngineSignals,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave14_four_engine_arbiter as wave


def _ts(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def _minutes(*days):
    frames = []
    for day in days:
        index = pd.date_range(_ts(day, "09:30"), _ts(day, "16:45"), freq="min")
        frames.append(pd.DataFrame(dict(open=1000., high=1000.25, low=999.75, close=1000.,
                                        volume=1, session=pd.Timestamp(day), symbol="H0"), index=index))
    return pd.concat(frames)


def _signals(raw, requests):
    fifteen, five = (aggregate_minutes(raw, freq) for freq in ("15m", "5m"))
    orders = {}
    for name in (BREAKOUT, PULLBACK, MOMENTUM, OPENING, IBS_MR):
        index = five.index if name in (OPENING, IBS_MR) else fifteen.index
        entries, risk = pd.Series(0, index=index), pd.Series(np.nan, index=index)
        for day, clock in requests.get(name, ()):
            entries.at[_ts(day, clock)], risk.at[_ts(day, clock)] = 1, 2.
        orders[name] = EngineOrders(entries, risk, 1. if name == IBS_MR else None)
    return ThreeEngineSignals(fifteen, five, orders, pd.Series(50., index=fifteen.index),
                              pd.Series(50., index=five.index), pd.DataFrame())


@pytest.mark.parametrize("incumbent", [BREAKOUT, PULLBACK, MOMENTUM, OPENING])
def test_mixed_clocks_fill_priority_and_causal_session_reset(incumbent):
    a, b = ("2020-01-06", "2020-01-07")
    raw = _minutes(a, b)
    raw.loc[_ts(a, "10:01"), "low"] = 997.
    raw.loc[_ts(b, "10:06"), "high"] = 1003.
    close_bucket = "09:55" if incumbent == OPENING else "09:45"
    signals = _signals(raw, {
        incumbent: [(a, close_bucket), (b, "10:10" if incumbent == OPENING else "10:15")],
        IBS_MR: [(a, "09:55"), (a, "10:05"), (b, "10:00")],
    })
    config = FourEngineArbiter1m()
    gated = config.replay(raw, signals, [])
    assert gated.trade_engines == (incumbent, IBS_MR, incumbent)
    assert gated.trades.entry_date.tolist() == [
        _ts(a, "10:00"), _ts(b, "10:05"), _ts(b, "10:15" if incumbent == OPENING else "10:30"),
    ]
    assert gated.trades.exit_date.iloc[1] == _ts(b, "10:06")
    assert gated.trades.exit_price.iloc[1] == 1002.
    ungated = replace(config, mr_skip_if_momentum_traded_today=False).replay(raw, signals, [])
    assert ungated.trade_engines == (incumbent, IBS_MR, IBS_MR, incumbent)
    assert ungated.trades.entry_date.iloc[1] == _ts(a, "10:10")


def test_mr_fill_window_and_daily_trade_cap():
    day = "2020-01-06"
    raw = _minutes(day)
    raw.loc[_ts(day, "10:01"), "high"] = 1003.
    signals = _signals(raw, {IBS_MR: [(day, "09:50"), (day, "09:55"), (day, "10:00"), (day, "10:05")]})
    config = FourEngineArbiter1m(mr_entry_window=(time(10), time(10, 5)))
    assert config.replay(raw, signals, []).trades.entry_date.tolist() == [_ts(day, "10:00")]
    assert replace(config, mr_max_trades_per_day=2).replay(raw, signals, []).trades.entry_date.tolist() == [
        _ts(day, "10:00"), _ts(day, "10:05"),
    ]
    assert config.replay(raw, _signals(raw, {}), []).trades.empty


@pytest.mark.parametrize("kwargs", [
    {"mr_stop_atr_mult": 0}, {"mr_target_r": np.nan}, {"ibs_thresh": .5}, {"mr_max_trades_per_day": 0},
    {"mr_entry_window": (time(11), time(10))}, {"mr_skip_if_momentum_traded_today": "yes"},
])
def test_invalid_mr_params(kwargs):
    with pytest.raises(ValueError):
        FourEngineArbiter1m(**kwargs)


@pytest.mark.parametrize("passes", [False, True])
def test_wave14_preregisters_ten_and_only_certifies_best_passing_trial(tmp_path, monkeypatch, passes):
    raw = _minutes(*map(str, wave.IS))
    ledger = TrialLedger(tmp_path / "ledger.json")
    report = tmp_path / "card.md"
    counts, locked = [], []
    monkeypatch.setattr(wave.wave12, "load", lambda _: (raw, ()))
    monkeypatch.setattr(ThreeEngineArbiter1m, "prepare", lambda *_: None)
    monkeypatch.setattr(FourEngineArbiter1m, "add_mr", lambda *_: None)

    def replay(*args):
        assert ledger.wave_trials(wave.WAVE) == 10
        assert ledger.total_trials == 333
        return SimpleNamespace(trade_engines=(IBS_MR,))

    def metrics(*args, **kwargs):
        counts.append(ledger.total_trials)
        trial = len(counts)
        values = {key: value for key, _, value, _, _ in wave.IS_BARS}
        values.update(total_trials=333, without_best_year=.1, years_elapsed=4, includes_2020_and_2022=True,
                      stress_net_usd=1, trimmed={"pf": 1.1, "net_usd": 1})
        values["return_drawdown"] = 10. if trial == 2 else 2. if trial == 4 else 1.3
        values["trade_count"] = 250 if passes and trial in (3, 4) else 249
        return values

    def certify(root, received, trial, *args):
        assert received.total_trials == 333 and len(counts) == 10
        locked.append(trial)
        return "certification invoked\n"

    monkeypatch.setattr(FourEngineArbiter1m, "replay", replay)
    monkeypatch.setattr(wave, "summarize_backtests", metrics)
    monkeypatch.setattr(wave, "_certification", certify)
    wave.run(tmp_path, report, ledger)
    assert counts == [333] * 10
    assert locked == ([4] if passes else [])
    assert ("OOS not evaluated" in report.read_text()) is not passes
    assert ledger.wave_trials(wave.wave13.WAVE) == 10
    assert ledger.wave_trials(wave.wave13.PLATEAU_WAVE) == 12
    with pytest.raises(ValueError, match="must not be replayed"):
        wave.run(tmp_path, report, ledger)
