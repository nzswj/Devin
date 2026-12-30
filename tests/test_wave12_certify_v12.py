from dataclasses import asdict
from datetime import time
import json

import pandas as pd
import pytest

from mnq_factory.backtest import BacktestResult
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_certify_v12 as certify


def test_plateau_is_axial_on_the_locked_parameters_only():
    center = asdict(certify.CONFIG)
    cases = list(certify.axial_neighbors())
    assert len(cases) == 10
    assert {(key, factor) for key, factor, _, _ in cases} == {
        (key, factor) for key in certify.AXES for factor in (0.8, 1.2)
    }
    for key, factor, value, variant in cases:
        assert value == pytest.approx(center[key] * factor)
        assert asdict(variant) == dict(center, **{key: value})


def test_tradeify_and_correlation_use_exit_sessions_and_starting_balance(tmp_path):
    days = pd.DatetimeIndex(["2020-12-30", "2020-12-31", "2021-01-04", "2021-01-05"])
    exits = pd.DatetimeIndex([f"{day.date()} {clock}" for day, clock in zip(
        days, (time(16, 40), time(16, 40), time(16, 41), time(16, 40)),
    )], tz="America/New_York")
    pnl = [-500., 700., -1900., -200.]
    trades = pd.DataFrame(dict(entry_date=exits - pd.Timedelta(hours=2), exit_date=exits,
                               side=[1, 1, -1, 1], net_pnl=pnl))
    result = BacktestResult(trades, pd.Series(pnl, index=days),
                            ("vwap_trend_pullback", certify.MOMENTUM, certify.MOMENTUM, "compression_breakout"))
    cap = pd.Series({2020: 5000, 2021: 6500})
    engines = certify._daily_engines(result)
    assert engines["PR15"].tolist() == [-500., 0., 0., -200.]
    correlation = certify._correlations(result, engines, cap, tmp_path / "absent.csv")
    assert correlation["pr15_pr17"]["active_days"] == 4
    assert correlation["tradeify_v13"]["status"] == "not available"
    comparison = tmp_path / "comparison.csv"
    pd.DataFrame(dict(session=days, net_pnl=pnl)).to_csv(comparison, index=False)
    assert certify._correlations(result, engines, cap, comparison)["tradeify_v13"]["active_day_r"] == pytest.approx(1)
    risk = certify._tradeify(result)
    assert risk["late_or_overnight"] == 1
    assert risk["max_eod_dd_usd"] == 2100
    assert risk["worst_day_usd"] == -1900
    assert not risk["passed"]


def test_existing_lock_rejects_rerun_even_in_different_work_directory(tmp_path):
    ledger = TrialLedger(tmp_path / "trials.json")
    lock = tmp_path / "trials.json.wave12-oos-lock.json"
    lock.write_text(json.dumps({"trial": 11}))
    with pytest.raises(ValueError, match="do not repeat"):
        certify.run(tmp_path, tmp_path / "elsewhere", ledger)
