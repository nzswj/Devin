from dataclasses import replace

import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.strategies.mtf_5m_15m_60m_arbiter import (
    BREAKOUT, MACRO, OPENING, TIMEFRAMES, MultiTimeframeArbiter1m, MultiTimeframeSignals,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave16_mtf_5m_15m_60m_arbiter as wave


def _stamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def _minutes(*days):
    return pd.concat([
        pd.DataFrame(dict(open=1000., high=1000.25, low=999.75, close=1000., volume=1,
                          session=pd.Timestamp(day), symbol="MNQH0"),
                     index=pd.date_range(_stamp(day, "08:00"), _stamp(day, "16:45"), freq="min"))
        for day in days
    ])


def _signals(raw, requests):
    bars = {engine: aggregate_minutes(raw, interval) for engine, interval in TIMEFRAMES.items()}
    orders, atrs = {}, {}
    for engine, frame in bars.items():
        entries = pd.Series(0, index=frame.index)
        risk = pd.Series(float("nan"), index=frame.index)
        for day, clock, distance in requests.get(engine, ()):
            entries.loc[_stamp(day, clock)] = 1
            risk.loc[_stamp(day, clock)] = distance
        orders[engine] = EngineOrders(entries, risk, None)
        atrs[engine] = pd.Series(20., index=frame.index)
    return MultiTimeframeSignals(bars, orders, atrs)


def test_native_clocks_and_roll_blackout():
    a, b, c, d = ("2020-01-06", "2020-01-07", "2020-01-08", "2020-01-09")
    raw = _minutes(a, b, c, d)
    signals = _signals(raw, {
        OPENING: [(a, "09:45", 4.)], BREAKOUT: [(b, "10:00", 4.)],
        MACRO: [(c, "10:00", 4.), (d, "10:00", 4.)],
    })
    result = MultiTimeframeArbiter1m().replay(raw, signals, [pd.Timestamp(d)])
    assert result.trade_engines == (OPENING, BREAKOUT, MACRO)
    assert result.trades.entry_date.tolist() == [_stamp(a, "09:50"), _stamp(b, "10:15"), _stamp(c, "11:00")]
    assert result.trades.exit_date.tolist() == [_stamp(a, "16:40"), _stamp(b, "16:40"), _stamp(c, "16:40")]


@pytest.mark.parametrize("first", [OPENING, BREAKOUT, MACRO])
def test_priority_applies_only_while_flat(first):
    day = "2020-01-06"
    raw = _minutes(day)
    priority = (first, *(engine for engine in TIMEFRAMES if engine != first))
    config = MultiTimeframeArbiter1m(priority=priority)
    requests = {OPENING: [(day, "09:55", 4.)], BREAKOUT: [(day, "09:45", 4.)], MACRO: [(day, "09:00", 4.)]}
    assert config.replay(raw, _signals(raw, requests), ()).trade_engines == (first,)
    incumbent = priority[1]
    earlier = {OPENING: "09:45", BREAKOUT: "09:30", MACRO: "08:00"}
    requests[incumbent] = [(day, earlier[incumbent], 4.)]
    assert config.replay(raw, _signals(raw, requests), ()).trade_engines == (incumbent,)


@pytest.mark.parametrize("cap", [.020, .0175, .015])
def test_stop_cap_rejects_oversized_engine_before_priority_selection(cap):
    day = "2020-01-06"
    raw = _minutes(day)
    config = MultiTimeframeArbiter1m(max_stop_pct_of_B=cap)
    risk = cap * 400. / 2.
    signals = _signals(raw, {OPENING: [(day, "09:55", risk + .001)], BREAKOUT: [(day, "09:45", risk)]})
    assert config.replay(raw, signals, ()).trade_engines == (BREAKOUT,)


@pytest.mark.parametrize("cap", [.020001, 0., float("nan")])
def test_invalid_stop_cap(cap):
    with pytest.raises(ValueError, match="max_stop_pct_of_B"):
        MultiTimeframeArbiter1m(max_stop_pct_of_B=cap)


def test_cutoffs_use_actual_1m_fill_not_signal_time():
    a, b = ("2020-01-06", "2020-01-07")
    raw = _minutes(a, b)
    raw = raw.drop(pd.date_range(_stamp(a, "16:15"), _stamp(a, "16:23"), freq="min")).drop(
        pd.date_range(_stamp(b, "16:15"), _stamp(b, "16:24"), freq="min")
    )
    signals = _signals(raw, {BREAKOUT: [(a, "16:00", 4.), (b, "16:00", 4.)]})
    result = MultiTimeframeArbiter1m().replay(raw, signals, ())
    assert result.trade_engines == (BREAKOUT,)
    assert result.trades.entry_date.tolist() == [_stamp(a, "16:24")]
    assert result.trades.exit_date.tolist() == [_stamp(a, "16:40")]


def test_prepare_registers_only_the_three_requested_sleeves():
    raw = _minutes("2020-01-06")
    config = MultiTimeframeArbiter1m()
    signals = config.prepare(*(aggregate_minutes(raw, interval) for interval in TIMEFRAMES.values()))
    assert signals.bars.keys() == signals.orders.keys() == signals.atrs.keys() == TIMEFRAMES.keys()
    assert all(signals.orders[name].entries.index.equals(signals.bars[name].index) for name in TIMEFRAMES)
    assert config.replay(raw, signals, ()).trades.empty


@pytest.mark.parametrize("passing", [False, True])
def test_run_preregisters_all_trials_and_only_certifies_an_is_pass(tmp_path, monkeypatch, passing):
    raw = _minutes("2020-01-06")
    signals = _signals(raw, {})
    frames = tuple(signals.bars.values())
    result = MultiTimeframeArbiter1m().replay(raw, signals, ())
    report, ledger = tmp_path / "report.md", TrialLedger(tmp_path / "ledger.json")
    monkeypatch.setattr(wave, "IS", (raw["session"].iloc[0].date(),) * 2)
    monkeypatch.setattr(wave, "_load_is", lambda _: (raw, frames, ()))
    monkeypatch.setattr(wave, "_load_holdout", lambda _: pytest.fail("Unexpected holdout access"))
    evaluated, certified = [], []

    def replay(config, *_):
        assert ledger.total_trials == 367
        assert ledger.wave_trials(wave.WAVE) == 10
        evaluated.append(config)
        return result, result

    def summarize(*_, **__):
        metrics = {key: (int(limit) if fmt == "d" else limit) for key, _, limit, _, fmt in wave.IS_BARS}
        metrics.update(net_usd=0., mean_trade_usd=None, total_trials=367, annual=[],
                       return_drawdown=1.30 + len(evaluated) / 100., years_elapsed=3.99,
                       without_best_year=.1, includes_2020_and_2022=True, stress_net_usd=10.,
                       trimmed={"pf": 1.10, "net_usd": 1.})
        if not passing or len(evaluated) not in (3, 4):
            metrics["annual_return"] = .219
        return metrics

    def certify(_, supplied_ledger, trial, *__):
        assert len(evaluated) == 10 and supplied_ledger.total_trials == 367
        certified.append(trial)
        return ["Certification invoked."]

    monkeypatch.setattr(wave, "_replay", replay)
    monkeypatch.setattr(wave, "summarize_backtests", summarize)
    monkeypatch.setattr(wave, "_certification", certify)
    wave.run(tmp_path, report, ledger)
    assert tuple(evaluated) == wave.grid()
    assert certified == ([4] if passing else [])
    assert ("0/10 passed" in report.read_text()) is not passing
    assert ledger.wave_trials(wave.wave15.WAVE) == 10
    assert ledger.wave_trials(wave.PLATEAU_WAVE) == 0
    assert not list(tmp_path.glob("*oos-lock*"))
    with pytest.raises(ValueError, match="must not be replayed"):
        wave.run(tmp_path, report, ledger)
