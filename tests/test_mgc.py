from datetime import date

import numpy as np
import pandas as pd
import pytest

from mnq_factory import cli, data
from mnq_factory.arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from mnq_factory.backtest import Costs, backtest
from mnq_factory.contracts import MGC, MNQ, ContractSpec, get_contract
from mnq_factory.intraday import DatabentoProvider, ProviderOptions, INTRADAY_PROVIDERS
from mnq_factory.metrics import calculate_metrics, yearly_capital
from mnq_factory.scorecard import score
from mnq_factory.strategies import MGCArbiterSleeve, MGCTrendBreakout
from mnq_factory.strategy import get_strategy, list_strategies


def _synthetic_mgc_bars(periods: int = 320, start: str = "2020-01-02") -> pd.DataFrame:
    dates = pd.bdate_range(start, periods=periods)
    rng = np.random.default_rng(42)
    trend = np.linspace(1500.0, 2100.0, periods) + 25.0 * np.sin(np.linspace(0, 14, periods))
    noise = rng.normal(0.0, 4.0, periods)
    close = np.round(trend + noise, 1)
    open_ = np.round(np.roll(close, 1), 1)
    open_[0] = close[0] - 2.0
    high = np.round(np.maximum(open_, close) + rng.uniform(2.0, 10.0, periods), 1)
    low = np.round(np.minimum(open_, close) - rng.uniform(2.0, 10.0, periods), 1)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": 1000.0},
        index=dates,
    ).rename_axis("date")


def test_contract_specs_and_costs():
    assert MNQ.multiplier == 2.0 and MNQ.tick_size == 0.25 and MNQ.tick_value == 0.50
    assert MGC.multiplier == 10.0 and MGC.tick_size == 0.10 and MGC.tick_value == 1.00
    assert get_contract("mgc") == MGC
    assert get_contract("MNQ") == MNQ
    with pytest.raises(ValueError, match="unknown contract"):
        get_contract("MES")
    with pytest.raises(ValueError, match="valid ranges"):
        ContractSpec("BAD", "Bad", multiplier=-10.0, tick_size=0.1, default_commission_per_side=0.85)

    mgc_costs = Costs.for_contract(MGC)
    assert mgc_costs.commission_per_side == 0.85
    assert mgc_costs.slippage_ticks_per_side == 1.0
    assert mgc_costs.per_side == pytest.approx(1.85)
    assert mgc_costs.doubled().per_side == pytest.approx(3.70)
    assert mgc_costs.doubled().contract == MGC


def test_mgc_backtest_and_yearly_capital():
    bars = pd.DataFrame(
        {
            "open": [2000.0, 2005.0, 2015.0, 2020.0],
            "high": [2006.0, 2016.0, 2022.0, 2025.0],
            "low": [1998.0, 2004.0, 2014.0, 2018.0],
            "close": [2004.0, 2014.0, 2019.0, 2022.0],
        },
        index=pd.to_datetime(["2024-01-02", "2024-01-03", "2025-01-02", "2025-01-03"]),
    )
    signals = pd.Series([1, 0, 0, 0], index=bars.index)
    costs = Costs.for_contract(MGC)
    result = backtest(bars, signals, costs)
    # Entry at 2005.0, exit at 2015.0 -> +10 pts * $10/pt = $100 gross, minus $3.70 RT cost
    assert len(result.trades) == 1
    assert result.trades.iloc[0]["gross_pnl"] == pytest.approx(100.0)
    assert result.trades.iloc[0]["cost"] == pytest.approx(3.70)
    assert result.trades.iloc[0]["net_pnl"] == pytest.approx(96.30)
    assert result.daily_pnl.sum() == pytest.approx(96.30)

    capital = yearly_capital(bars, MGC)
    assert capital.to_dict() == pytest.approx({2024: 2004.0 * 10.0 * 0.20, 2025: 2019.0 * 10.0 * 0.20})

    with pytest.raises(ValueError, match="explicit contract must match"):
        backtest(bars, signals, costs, contract=MNQ)


def test_fetch_mgc_bars_caches_gc_proxy(tmp_path, monkeypatch):
    sample = _synthetic_mgc_bars(5, start="2024-01-02")
    calls = []

    def fake_download(symbol, start, end):
        calls.append(symbol)
        return sample

    monkeypatch.setattr(data, "_download", fake_download)
    first = data.fetch_mgc_bars(date(2024, 1, 2), date(2024, 1, 8), tmp_path)
    assert calls == ["GC=F"]
    assert (first["source"] == "GC=F (MGC proxy)").all()
    second = data.fetch_mgc_bars(date(2024, 1, 2), date(2024, 1, 8), tmp_path)
    assert calls == ["GC=F"]
    pd.testing.assert_frame_equal(first, second, check_freq=False)


def test_comex_gold_rolls_and_arbiter_mgc_multiplier():
    cal = RollBlackoutCalendar.comex_gold_rolls(2024, 2024, days_before=1, days_after=0)
    # Feb 2024 delivery -> last business day of Jan 2024 is Wed Jan 31 -> blackout Jan 30-31
    assert cal.is_blackout(date(2024, 1, 31))
    assert cal.is_blackout(date(2024, 1, 30))
    assert not cal.is_blackout(date(2024, 2, 1))
    # Jun 2024 delivery -> last business day of May 2024 is Fri May 31
    assert cal.is_blackout(date(2024, 5, 31))

    # Holiday boundary: May 31, 2021 was Memorial Day (Mon) -> actual FND is Fri May 28
    cal_2021 = RollBlackoutCalendar.comex_gold_rolls(2021, 2021, days_before=0, days_after=0)
    assert cal_2021.is_blackout(date(2021, 5, 28))
    assert not cal_2021.is_blackout(date(2021, 5, 31))

    # Holiday boundary: Mar 31, 2018 was Sat and Mar 30 was Good Friday -> actual FND is Thu Mar 29
    cal_2018 = RollBlackoutCalendar.comex_gold_rolls(2018, 2018, days_before=0, days_after=0)
    assert cal_2018.is_blackout(date(2018, 3, 29))
    assert not cal_2018.is_blackout(date(2018, 3, 30))

    # Verify arbiter uses MGC $10/pt multiplier for group_loss_halt_dollars
    ts = pd.to_datetime([
        "2024-01-02 09:00", "2024-01-02 10:00", "2024-01-02 11:00",
        "2024-01-02 12:00", "2024-01-02 13:00",
    ]).tz_localize("America/New_York").tz_convert("UTC")
    bars = pd.DataFrame(
        {
            "open": [2000.0, 2000.0, 1995.0, 1995.0, 1995.0],
            "high": [2001.0, 2001.0, 1996.0, 1996.0, 1996.0],
            "low": [1999.0, 1994.0, 1994.0, 1994.0, 1994.0],
            "close": [2000.0, 1995.0, 1995.0, 1995.0, 1995.0],
            "session": pd.Timestamp("2024-01-02"),
        },
        index=ts,
    )
    # Trade 1: enters at bar 1 open (2000.0), exits at bar 2 open (1995.0)
    # Loss = -5 pts * $10/pt - $3.70 = -$53.70 -> halts group with $50 limit (would not halt at $2/pt MNQ)
    arbiter = SingleSlotArbiter(
        [EngineSpec("e1", priority=1, group="g")],
        ArbiterConfig(group_loss_halt_dollars={"g": 50.0}, costs=Costs.for_contract(MGC)),
    )
    result = arbiter.arbitrate(bars, {"e1": pd.Series([1, 0, 1, 1, 0], index=ts)})
    assert (pd.Timestamp("2024-01-02"), "g") in result.halted_groups
    assert result.signals.iloc[2] == 0


def test_databento_provider_mgc_routing():
    provider = INTRADAY_PROVIDERS["databento"](ProviderOptions(contract="MGC"))
    assert isinstance(provider, DatabentoProvider)
    assert provider.contract == "MGC"


def test_mgc_strategies_registered_causal_and_scoreable(tmp_path, monkeypatch):
    assert "mgc_trend_breakout" in list_strategies()
    assert "mgc_arbiter_sleeve" in list_strategies()
    bars = _synthetic_mgc_bars(320, start="2020-01-02")

    for name in ("mgc_trend_breakout", "mgc_arbiter_sleeve"):
        strat = get_strategy(name)
        params = dict(strat.default_params)
        sig_full = strat.generate_signals(bars, params)
        assert sig_full.index.equals(bars.index)
        assert sig_full.isin((-1, 0, 1)).all()
        # Causal check: truncating future bars does not alter earlier signals
        cutoff = 260
        sig_prefix = strat.generate_signals(bars.iloc[:cutoff], params)
        pd.testing.assert_series_equal(sig_prefix, sig_full.iloc[:cutoff])

        card = score(bars, strat, Costs.for_contract(MGC), trials=1)
        assert card.to_dict()["contract"] == "MGC"
        assert card.format_markdown().startswith(f"# MGC scorecard: `{name}`")

    # End-to-end CLI with --contract MGC
    monkeypatch.setattr(cli, "fetch_mgc_bars", lambda *args: bars.assign(source="GC=F (MGC proxy)"))
    out_json = tmp_path / "mgc.json"
    cli.main([
        "--contract", "MGC",
        "--strategy", "mgc_trend_breakout",
        "--trials", "1",
        "--json-out", str(out_json),
    ])
    payload = pd.read_json(out_json, typ="series")
    assert payload["contract"] == "MGC"
    assert payload["costs"]["commission_per_side"] == 0.85


def test_stateful_arbitration_drops_blocked_entries_and_anchors_actual_fills():
    from mnq_factory.strategies.mgc_arbiter_sleeve import _BreakoutEngine

    idx = pd.date_range("2024-01-02", periods=6, freq="B")
    bars = pd.DataFrame(
        {
            "open": [2000.0, 2005.0, 2010.0, 2015.0, 2020.0, 2025.0],
            "high": [2006.0, 2011.0, 2016.0, 2021.0, 2026.0, 2030.0],
            "low": [1999.0, 2004.0, 2009.0, 2014.0, 2019.0, 2024.0],
            "close": [2005.0, 2010.0, 2015.0, 2020.0, 2025.0, 2029.0],
        },
        index=idx,
    )
    atr = pd.Series([10.0] * 6, index=idx)
    # Setup ONLY on bar 1 (which is blocked by blackout on bar 2 fill day)
    enter_long = pd.Series([False, True, False, False, False, False], index=idx)
    enter_short = pd.Series([False] * 6, index=idx)
    params = {
        "stop_atr_mult": 1.5,
        "trail_atr_mult": 2.5,
        "stage1_trigger_r": 1.0,
        "stage1_lock_r": 0.0,
        "stage2_trigger_r": 2.0,
        "stage2_lock_r": 1.0,
    }
    engine = _BreakoutEngine(bars, atr, enter_long, enter_short, 1.5, params)
    arbiter = SingleSlotArbiter(
        [EngineSpec("breakout", priority=1)],
        ArbiterConfig(
            blackout_calendar=RollBlackoutCalendar([idx[2]]),
            flatten_on_blackout=True,
            costs=Costs.for_contract(MGC),
        ),
    )
    result = arbiter.arbitrate_stateful(bars, {"breakout": engine})
    # Blocked bar-1 setup must NOT turn into a stale entry on bar 3+
    assert (result.signals == 0).all()

    # Now allow a fresh setup on bar 3 (fills at bar 4 open = 2020.0) with a stop
    # anchored at 2020.0 - 1.5 * 10.0 = 2005.0 (not bar 2 open 2010.0 - 15.0 = 1995.0).
    bars2 = bars.copy()
    bars2.loc[idx[4], "low"] = 2004.0  # breaches 2005.0 stop (would NOT breach 1995.0)
    enter_long2 = pd.Series([False, True, False, True, False, False], index=idx)
    engine2 = _BreakoutEngine(bars2, atr, enter_long2, enter_short, 1.5, params)
    result2 = arbiter.arbitrate_stateful(bars2, {"breakout": engine2})
    assert list(result2.signals) == [0, 0, 0, 1, 0, 0]

    # When a position survives the final bar, on_close is still called to reset state
    engine3 = _BreakoutEngine(bars, atr, enter_long2, enter_short, 1.5, params)
    result3 = arbiter.arbitrate_stateful(bars, {"breakout": engine3})
    assert list(result3.signals) == [0, 0, 0, 1, 1, 1]
    assert not engine3._manager.is_active
