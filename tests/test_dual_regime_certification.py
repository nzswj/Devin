import json
from pathlib import Path

import pandas as pd
import pytest

from mnq_factory import dual_regime_certification as certification
from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.dual_regime_research import SimulatedTrial
from mnq_factory.metrics import elapsed_years
from mnq_factory.strategies.dual_regime_rth import ENGINES, DualRegimeRTHStrategy


def test_plateau_reports_center_and_neighbors_separately():
    neighbors = [{"pf": 1.2, "changed": 1}, {"pf": 1.4, "changed": 1}, {"pf": 1.3, "changed": 2}]
    result = certification._plateau_summary(1.8, neighbors)
    assert result["fraction_pf_130"] == pytest.approx(2 / 3)
    assert result["grid_fraction_pf_130"] == 0.75
    assert result["grid_fraction_pf_140"] == 0.5
    assert result["min_pf"] == 1.2 and result["median_pf"] == pytest.approx(1.35)
    assert result["max_pf"] == 1.8
    assert not result["isolated"] and not result["no_axial_cliff"]


@pytest.mark.parametrize("plateau_passes, oos_start, ledger_return_offset", [
    (False, "2024-01-02", 0), (True, "2024-01-02", 1e-11), (True, "2025-01-02", 0),
    (True, None, 0), (True, "2024-01-02", 0.01),
])
def test_certificate_gates_holdout_and_writes_once(tmp_path, monkeypatch, plateau_passes, oos_start, ledger_return_offset):
    is_sessions = pd.to_datetime(["2020-01-02", "2023-12-29"])
    is_return = (20.0 / 40.0 - 5.0 / 40.0) / elapsed_years(is_sessions)
    params = {**DualRegimeRTHStrategy.default_params, "max_risk_pct_b": 0.03}
    records = [{"trial": number} for number in range(1, 31)]
    records[24].update(parameters=params, costs=vars(Costs()))
    records[28].update(parameters={**params, "max_risk_pct_b": 0.035}, costs=vars(Costs()),
                       trades=2, pf=4.0, annual_return=is_return + ledger_return_offset)
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(row) for row in records))
    output = tmp_path / "certificate.json"
    before = pd.DataFrame({"session": is_sessions,
                           "close": 100.0, "symbol": "MNQ"})
    after = pd.DataFrame({"session": pd.to_datetime([oos_start, "2026-11-26"] if oos_start else []),
                          "close": 100.0, "symbol": "MNQ"})
    before.index = pd.DatetimeIndex(before["session"], name="timestamp")
    after.index = pd.DatetimeIndex(after["session"], name="timestamp")
    events = []

    def holdout(*args):
        events.append("open")
        assert json.loads(output.read_text())["phase"] == "oos_started"
        assert args[1:] == (certification.OOS_START, certification.OOS_END)
        return after

    def simulate(bars, strategy, params, costs, *, warmup=None):
        assert bars is before or (bars is after and warmup is before)
        events.append("simulate OOS" if warmup is not None else "simulate IS")
        pnl = pd.Series([20.0, -5.0], index=pd.DatetimeIndex(bars["session"]))
        result = BacktestResult(pd.DataFrame({"net_pnl": [20.0, -5.0]}), pnl)
        return SimulatedTrial(result, result, {engine: {"trades": 1, "net_usd": 7.5} for engine in ENGINES})

    def plateau(*args):
        events.append("plateau")
        return certification._plateau_summary(args[-1], [
            {"pf": 1.8 if plateau_passes else 0.9, "changed": 1} for _ in range(26)
        ])

    monkeypatch.setattr(certification, "load_is_bars", lambda _: before)
    monkeypatch.setattr(certification, "load_is_blackouts", lambda _: RollBlackoutCalendar())
    monkeypatch.setattr(certification, "load_rth_bars", holdout)
    monkeypatch.setattr(certification, "load_blackouts", lambda *_: RollBlackoutCalendar())
    monkeypatch.setattr(certification, "simulate_trial", simulate)
    monkeypatch.setattr(certification, "_is_plateau", plateau)
    if ledger_return_offset == 0.01:
        with pytest.raises(ValueError, match="IS ledger trades, PF and annual return"):
            certification.certify(Path("bars"), Path("rolls"), ledger, output)
        assert events == ["simulate IS"]
        return
    if oos_start != "2024-01-02":
        with pytest.raises(ValueError, match="first expected session"):
            certification.certify(Path("bars"), Path("rolls"), ledger, output)
        assert events == ["simulate IS", "plateau", "open"]
        return
    certification.certify(Path("bars"), Path("rolls"), ledger, output)
    artifact = json.loads(output.read_text())
    assert artifact["registered_trials"] == 56
    if plateau_passes:
        assert events == ["simulate IS", "plateau", "open", "simulate OOS"]
        assert artifact["phase"] == "complete"
        assert artifact["scorecard"]["metrics"]["trade_count"] == 4
        assert artifact["scorecard"]["metrics"]["total_trials"] == 56
        assert artifact["n30_sensitivity"]["N"] == 30
        assert not artifact["n30_sensitivity"]["certification"]
        assert artifact["holdout"]["in_sample"]["annual_return"] == is_return
        assert artifact["holdout"]["return_retention"] == artifact["oos"]["annual_return"] / is_return
    else:
        assert events == ["simulate IS", "plateau"]
        assert artifact["phase"] == "plateau_veto"
        assert "oos" not in artifact
    with pytest.raises(FileExistsError):
        certification.certify(Path("bars"), Path("rolls"), ledger, output)
