from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest

from mnq_factory.metrics import deflated_sharpe
from mnq_factory.trial_ledger import TrialLedger


def test_trial_ledger_reopens_and_appends_across_waves(tmp_path):
    path = tmp_path / "state" / "trials.json"
    registry = TrialLedger(path)
    returns = pd.Series([-0.02, -0.01, 0.01, 0.02, 0.03] * 10)
    assert registry.deflated_sharpe(returns) == dict(cumulative_trials=0, effective_trials=0,
                                                     dsr_cumulative=None, dsr_effective=None)
    assert registry.record_wave("wave 1", "trend", 10, "TV") == {
        "wave_id": "wave 1", "strategy": "trend", "trials": 10, "notes": "TV",
    }
    TrialLedger(path).record_wave("wave 2", "reversion", 20)
    same = pd.DataFrame({"a": returns, "b": returns * 2})
    assert registry.deflated_sharpe(returns, same) == {
        "cumulative_trials": 30, "effective_trials": 1.0,
        "dsr_cumulative": deflated_sharpe(returns, 30), "dsr_effective": deflated_sharpe(returns, 1),
    }
    assert registry.effective_trials(pd.DataFrame({"a": returns, "b": -returns})) == 30
    assert registry.effective_trials(pd.DataFrame({"a": returns, "flat": 0.})) == 30


def test_concurrent_waves_do_not_overwrite_trials(tmp_path):
    path = tmp_path / "trials.json"
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda wave: TrialLedger(path).record_wave(str(wave), "trend", 2), range(20)))
    assert TrialLedger(path).total_trials == 40


def test_bootstrap_and_wave_limit_preserve_cumulative_count(tmp_path):
    ledger = TrialLedger(tmp_path / "trials.json")
    prior = [{"wave_id": "PR #15", "trials": 120}, {"wave_id": "PR #17", "trials": 105}]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(ledger.seed_if_empty, (prior,) * 8))
    assert ledger.total_trials == 225
    assert ledger.wave_trials("track") == 0
    ledger.record_wave("track", "strategy", 12, wave_limit=20)
    ledger.seed_if_empty(prior)
    with pytest.raises(ValueError, match="20-trial limit"):
        ledger.record_wave("track", "strategy", 9, wave_limit=20)
    assert ledger.wave_trials("track") == 12
    assert ledger.total_trials == 237


def test_rejects_invalid_trials_and_preserves_bad_file(tmp_path):
    path = tmp_path / "trials.json"
    ledger = TrialLedger(path)
    for value in (0, -1, 1.5, True):
        with pytest.raises(ValueError, match="positive integer"):
            ledger.record_wave("id", "trend", value)
    path.write_text('[{"trials": 0}]')
    with pytest.raises(ValueError, match="invalid trial ledger"):
        ledger.record_wave("other", "trend", 1)
    assert path.read_text() == '[{"trials": 0}]'
