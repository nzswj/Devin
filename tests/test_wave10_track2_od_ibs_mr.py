import json

import pandas as pd
import pytest

from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.strategies.opening_drive_ibs_mr import OPENING_DRIVE
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave10_track2_od_ibs_mr as runner


@pytest.mark.parametrize(("change", "failed"), [
    ({}, []),
    ({"pf": 1.59}, ["promotion:pf"]),
    ({"sharpe": .79}, ["redline:sharpe"]),
    ({"annual_return": .17}, ["redline:annual_return", "promotion:annual_return"]),
])
def test_is_gate_requires_redlines_and_promotion_thresholds(change, failed):
    metrics = dict(annual_return=.22, max_drawdown=.16, return_drawdown=1.3, pf=1.60,
                   recovery_days=180, sharpe=1., trade_count=200, dsr=.50, years_elapsed=4.)
    assert runner.is_gate(metrics | change) == (not failed, failed)


def test_select_captures_engine_counts_and_uses_final_cumulative_m(monkeypatch, tmp_path, capsys):
    days = pd.DatetimeIndex(["2020-01-02", "2021-01-04", "2022-01-03", "2023-01-03"])
    index = days.tz_localize("UTC") + pd.Timedelta(hours=15)
    minutes = pd.DataFrame(dict(open=100., high=101., low=99., close=100., session=days), index=index)
    ledger = TrialLedger(tmp_path / "trials.json")
    calls = []

    def run(self, bars, rolls, costs, *, capital):
        assert bars is minutes
        assert capital.tolist() == [40.] * 4
        assert ledger.wave_trials(runner.WAVE) > 0
        calls.append(costs)
        return BacktestResult(pd.DataFrame({"net_pnl": [2.]}),
                              pd.Series([0., 2., 0., 0.], index=days), (OPENING_DRIVE,))

    monkeypatch.setattr(runner.OpeningDriveIbsMr, "run", run)
    runner.select(minutes, (), tmp_path, ledger)
    rows = [json.loads(line) for line in (tmp_path / "is-trials.jsonl").read_text().splitlines()]
    assert calls == [Costs(), Costs().doubled()] * 12
    assert ledger.wave_trials(runner.WAVE) == len(rows) == 12
    assert ledger.total_trials == 237
    assert all((row["e1_trades"], row["e2_trades"], row["metrics"]["total_trials"], row["is_pass"])
               == (1, 0, 237, False) for row in rows)
    assert "IS passes: 0 / 12." in capsys.readouterr().out
    with pytest.raises(ValueError, match="already started"):
        runner.select(minutes, (), tmp_path / "repeat", ledger)
    with pytest.raises(ValueError, match="2020–2023 IS"):
        runner.select(minutes.assign(session=days + pd.DateOffset(years=1)), (), tmp_path, ledger)
