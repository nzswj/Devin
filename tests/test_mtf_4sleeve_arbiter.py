import json

import pandas as pd
import pytest

from mnq_factory.arbiter import EngineOrders
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.metrics import summarize_backtests
from mnq_factory.strategies.mtf_4sleeve_arbiter import (
    BREAKOUT, MACRO, MOMENTUM, OPENING, TIMEFRAMES, MultiTimeframe4SleeveArbiter1m, MultiTimeframeSignals,
)
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave16_mtf_5m_15m_60m_arbiter as wave16
from scripts import wave17_mtf_4sleeve_arbiter as wave


DAY = "2020-01-06"


def _stamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def _minutes(*days):
    return pd.concat([
        pd.DataFrame(
            dict(open=1000., high=1000.25, low=999.75, close=1000., volume=1, session=pd.Timestamp(day),
                 symbol="MNQH0", source="synthetic"),
            index=pd.date_range(_stamp(day, "08:00"), _stamp(day, "16:45"), freq="min"),
        )
        for day in days
    ])


def _frames(raw):
    return tuple(aggregate_minutes(raw, timeframe) for timeframe in ("5m", "15m", "60m"))


def _signals(raw, requests):
    native = dict(zip(("5m", "15m", "60m"), _frames(raw)))
    bars = {name: native[timeframe] for name, timeframe in TIMEFRAMES.items()}
    orders, atrs = {}, {}
    for name, frame in bars.items():
        entries = pd.Series(0, index=frame.index)
        risks = pd.Series(float("nan"), index=frame.index)
        for day, clock, risk in requests.get(name, ()):
            entries.loc[_stamp(day, clock)] = 1
            risks.loc[_stamp(day, clock)] = risk
        orders[name] = EngineOrders(entries, risks, None)
        atrs[name] = pd.Series(20., index=frame.index)
    return MultiTimeframeSignals(bars, orders, atrs)


def test_four_native_sleeves_share_raw_minute_execution_and_roll_blackout():
    a, b, c, d, roll = ("2020-01-06", "2020-01-07", "2020-01-08", "2020-01-09", "2020-01-10")
    raw = _minutes(a, b, c, d, roll)
    signals = _signals(raw, {
        OPENING: [(a, "09:45", 4.)], BREAKOUT: [(b, "10:00", 4.)],
        MOMENTUM: [(c, "10:15", 4.), (roll, "10:15", 4.)], MACRO: [(d, "10:00", 4.)],
    })
    result = MultiTimeframe4SleeveArbiter1m().replay(raw, signals, [pd.Timestamp(roll)])
    assert result.trade_engines == (OPENING, BREAKOUT, MOMENTUM, MACRO)
    assert result.trades.entry_date.tolist() == [
        _stamp(a, "09:50"), _stamp(b, "10:15"), _stamp(c, "10:30"), _stamp(d, "11:00"),
    ]
    assert result.trades.exit_date.tolist() == [_stamp(day, "16:40") for day in (a, b, c, d)]


def test_prepare_preserves_trial_09_orders_and_shares_the_15m_clock():
    raw = _minutes(DAY)
    frames = _frames(raw)
    config = MultiTimeframe4SleeveArbiter1m(noise_mult=1.5, stop_range_mult=.12)
    signals = config.prepare(*frames)
    locked = wave16.grid()[8].prepare(*frames)
    assert signals.bars.keys() == signals.orders.keys() == signals.atrs.keys() == TIMEFRAMES.keys()
    assert signals.bars[BREAKOUT] is signals.bars[MOMENTUM] is frames[1]
    assert signals.atrs[BREAKOUT] is signals.atrs[MOMENTUM]
    for name, order in locked.orders.items():
        pd.testing.assert_series_equal(signals.orders[name].entries, order.entries)
        pd.testing.assert_series_equal(signals.orders[name].risk_points, order.risk_points)
        pd.testing.assert_series_equal(signals.atrs[name], locked.atrs[name])
    assert config.replay(raw, signals, ()).trades.empty


@pytest.mark.parametrize("first", [OPENING, BREAKOUT, MOMENTUM, MACRO])
def test_priority_only_applies_while_flat(first):
    raw = _minutes(DAY)
    priority = (first, *(name for name in TIMEFRAMES if name != first))
    config = MultiTimeframe4SleeveArbiter1m(priority=priority)
    requests = {name: [(DAY, clock, 4.)] for name, clock in
                zip(TIMEFRAMES, ("09:55", "09:45", "09:45", "09:00"))}
    assert config.replay(raw, _signals(raw, requests), ()).trade_engines == (first,)

    incumbent = priority[1]
    earlier = {OPENING: "09:45", BREAKOUT: "09:30", MOMENTUM: "09:30", MACRO: "08:00"}
    requests[incumbent] = [(DAY, earlier[incumbent], 4.)]
    assert config.replay(raw, _signals(raw, requests), ()).trade_engines == (incumbent,)


@pytest.mark.parametrize(("risk", "selected"), [(4., MOMENTUM), (4.001, BREAKOUT)])
def test_shared_2pct_b_stop_cap_filters_momentum_before_arbitration(risk, selected):
    raw = _minutes(DAY)
    config = MultiTimeframe4SleeveArbiter1m(priority=(MOMENTUM, BREAKOUT, OPENING, MACRO))
    signals = _signals(raw, {MOMENTUM: [(DAY, "09:45", risk)], BREAKOUT: [(DAY, "09:45", 4.)]})
    assert config.replay(raw, signals, ()).trade_engines == (selected,)


@pytest.mark.parametrize(("losses", "expected"), [(1, (OPENING, MOMENTUM)), (2, (OPENING, MOMENTUM, MOMENTUM))])
def test_session_loss_limit_is_shared_and_resets(losses, expected):
    following = "2020-01-07"
    raw = _minutes(DAY, following)
    raw.loc[_stamp(DAY, "10:01"), "low"] = 995.
    signals = _signals(raw, {
        OPENING: [(DAY, "09:55", 4.)], MOMENTUM: [(DAY, "10:45", 4.), (following, "10:45", 4.)],
    })
    assert MultiTimeframe4SleeveArbiter1m(max_losses_per_session=losses).replay(raw, signals, ()).trade_engines == expected


def test_tradeify_cutoffs_use_actual_minute_fill_clock():
    a, b = DAY, "2020-01-07"
    raw = _minutes(a, b).drop(pd.date_range(_stamp(a, "16:15"), _stamp(a, "16:23"), freq="min")).drop(
        pd.date_range(_stamp(b, "16:15"), _stamp(b, "16:24"), freq="min")
    )
    signals = _signals(raw, {MOMENTUM: [(a, "16:00", 4.), (b, "16:00", 4.)]})
    result = MultiTimeframe4SleeveArbiter1m().replay(raw, signals, ())
    assert result.trade_engines == (MOMENTUM,)
    assert result.trades.entry_date.tolist() == [_stamp(a, "16:24")]
    assert result.trades.exit_date.tolist() == [_stamp(a, "16:40")]


@pytest.mark.parametrize(("field", "value"), [
    ("priority", (OPENING, BREAKOUT, MACRO)), ("max_stop_pct_of_B", .02001), ("max_stop_pct_of_B", float("nan")),
    ("max_losses_per_session", 0), ("noise_mult", float("inf")), ("stop_range_mult", 0),
])
def test_invalid_strategy_settings(field, value):
    with pytest.raises(ValueError, match=field):
        MultiTimeframe4SleeveArbiter1m(**{field: value})


def test_exact_registered_grid():
    configs = wave.grid()
    assert [(c.noise_mult, c.stop_range_mult, c.max_stop_pct_of_B, c.max_losses_per_session) for c in configs] == [
        (1.30, .15, .020, 1), (1.30, .15, .020, 2), (1.30, .15, .020, 1), (1.30, .15, .0175, 1),
        (1.50, .15, .020, 1), (1.50, .15, .020, 2), (1.30, .12, .020, 1), (1.45, .12, .020, 2),
    ]
    assert [c.priority for c in configs] == [
        (OPENING, MOMENTUM, BREAKOUT, MACRO) if trial == 3 else (OPENING, BREAKOUT, MOMENTUM, MACRO)
        for trial in range(1, 9)
    ]


@pytest.mark.parametrize("scenario", ["no IS pass", "plateau failure", "DSR fails after plateau", "certify"])
def test_runner_preregisters_eight_and_only_loads_holdout_after_audited_gate(tmp_path, monkeypatch, scenario):
    raw = _minutes("2020-01-02", "2022-01-03", "2023-12-29")
    full = pd.concat([raw, _minutes("2024-01-02", "2026-11-27")])
    report, ledger = tmp_path / "report.md", TrialLedger(tmp_path / "ledger.json")
    lock = tmp_path / "ledger.json.wave17-oos-lock.json"
    monkeypatch.setattr(wave16, "_load_is", lambda _: (raw, _frames(raw), ()))
    selected, loaded = [], []

    def load_holdout(_):
        assert scenario == "certify", "OOS data accessed despite IS failure"
        assert ledger.total_trials == 379
        assert json.loads(lock.read_text())["trial"] == 4
        loaded.append(True)
        return full, _frames(full), ()

    def replay(config, minutes, frames, rolls):
        if minutes is raw:
            assert ledger.total_trials == 375
            assert ledger.wave_trials(wave.WAVE) == 8
            selected.append(config)
        signals = config.prepare(*frames)
        result = config.replay(minutes, signals, rolls)
        return result, result

    def metrics(*args, **kwargs):
        output = summarize_backtests(*args, **kwargs)
        is_selection = args[0] is raw
        pass_selection = scenario != "no IS pass" and len(selected) in (3, 4)
        output.update(annual_return=.24 if not is_selection or pass_selection else .21,
                      max_drawdown=.15, return_drawdown=1.3 + len(selected) / 100, pf=1.7, stress_pf=1.4,
                      stress_net_usd=4., sharpe=1.2, dsr=.81, recovery_days=180, trade_cost_multiple=4.,
                      trade_count=250, profitable_year_fraction=1., without_best_year=.1,
                      trimmed=dict(output["trimmed"], pf=1.10, net_usd=1.),
                      includes_2020_and_2022=True)
        return output

    monkeypatch.setattr(wave16, "_load_holdout", load_holdout)
    monkeypatch.setattr(wave, "_replay", replay)
    monkeypatch.setattr(wave, "summarize_backtests", metrics)
    monkeypatch.setattr(wave, "profit_factor", lambda _: 1.29 if scenario == "plateau failure" else 1.30)
    monkeypatch.setattr(wave, "deflated_sharpe", lambda _, m: .79 if scenario == "DSR fails after plateau" else .80)

    wave.run(tmp_path, report, ledger)
    assert tuple(selected) == wave.grid()
    assert ledger.wave_trials(wave16.WAVE) == 10
    assert ledger.wave_trials(wave.PLATEAU_WAVE) == (0 if scenario == "no IS pass" else 4)
    assert len(loaded) == int(scenario == "certify")
    assert lock.exists() == (scenario == "certify")
    text = report.read_text()
    assert "| Pearson r | 5m Opening | 15m Breakout | 15m Momentum | 60m Macro |" in text
    assert ("0/8 passed" in text) == (scenario == "no IS pass")
    assert ("OOS sealed" in text) == (scenario != "certify")
    assert ("Python hard gates: 6/6" in text) == (scenario == "certify")
    with pytest.raises(ValueError, match="must not be replayed"):
        wave.run(tmp_path, report, ledger)
