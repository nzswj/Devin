from datetime import date
from gzip import open as gzip_open
import json

import pandas as pd
import pytest

from mnq_factory.trial_ledger import TrialLedger
from scripts import wave12_certify_v12 as certify
from scripts import wave12_pr37_dd_cap as runner


@pytest.fixture
def release(tmp_path):
    with gzip_open(tmp_path / "mnq_1m_2020_2026.csv.gz", "wt") as stream:
        stream.write("ts,open,high,low,close,volume,symbol\n"
                     "2020-01-02 14:30:00+00:00,100,101,99,100,1,MNQH0\n"
                     "2023-12-29 21:59:00+00:00,100,101,99,100,1,MNQH4\n"
                     "2024-01-02 14:30:00+00:00,BAD,BAD,BAD,BAD,BAD,MNQH4\n")
    (tmp_path / "mnq_roll_dates.csv").write_text("ts,symbol\n2020-01-01,MNQH0\n2023-12-15,MNQH4\n2024-01-02,BAD\n")
    return tmp_path


def test_load_never_parses_holdout(release):
    bars, rolls = runner.load(release)
    assert tuple(bars.session.dt.date) == runner.IS
    assert rolls == (date(2023, 12, 15),)
    provider = runner._ISFileProvider(release / "mnq_1m_2020_2026.csv.gz")
    with pytest.raises(ValueError, match="only the fixed IS dates"):
        provider.load(runner.IS[0], date(2024, 1, 2))


@pytest.mark.parametrize("dates", [
    ["2023-12-29", "2024-01-02", "2026-01-05"],
    ["2023-12-29", "2024-01-03", "2026-11-27"],
    ["2023-12-29"],
])
def test_certification_rejects_incomplete_oos_dates(dates):
    full = pd.DataFrame({"session": pd.to_datetime(dates)})
    with pytest.raises(ValueError, match="starting 2024-01-02 and ending on or after 2026-11-27"):
        certify._holdout_results(full, ())


@pytest.mark.parametrize("end", ["2026-11-27", "2026-11-30"])
def test_certification_accepts_oos_through_the_required_end(end):
    sessions = pd.to_datetime(["2023-12-29", "2024-01-02", end])
    index = sessions.tz_localize("UTC") + pd.Timedelta(hours=15)
    full = pd.DataFrame(dict(session=sessions, open=100., high=101., low=99., close=100., volume=1),
                        index=index)
    full.attrs["timeframe"] = "1m"
    holdout, results = certify._holdout_results(full, ())
    assert holdout.index.equals(index[1:])
    assert all(result.daily_pnl.index.equals(sessions[1:]) for result in results)


def test_run_registers_fixed_grid_and_emits_is_only_empty_trade_scorecard(release):
    ledger = TrialLedger(release / "ledger.json")
    configs = tuple(runner.grid())
    assert len(set(configs)) == len(configs) == runner.MAX_TRIALS == 12
    assert {config.max_stop_pct_of_b for config in configs[:3]} == {0.030, 0.025, 0.020}
    assert all(config.momentum_first for config in configs)
    runner.run(release, release, ledger)
    history = json.loads(ledger.path.read_text())
    assert sum(entry["trials"] for entry in history[:-12]) == 263
    assert [json.loads(entry["notes"])["trial"] for entry in history[-12:]] == list(range(1, 13))
    assert ledger.total_trials == 275
    report = json.loads((release / "is-scorecard.json").read_text())
    assert report["oos_evaluated"] is False
    assert len(report["trials"]) == 12
    assert all(row["metrics"]["total_trials"] == 275 and row["metrics"]["trade_count"] == 0
               and "IS sample" in row["is_failures"] and not row["wave_target"] for row in report["trials"])
    with pytest.raises(ValueError, match="must not be repeated"):
        runner.run(release, release, ledger)


@pytest.mark.parametrize("seeded", [False, True])
def test_run_rejects_work_file_before_mutating_ledger(release, seeded):
    ledger = TrialLedger(release / "ledger.json")
    if seeded:
        ledger.seed_if_empty(runner.HISTORY)
        original = ledger.path.read_bytes()
    work = release / "not-a-directory"
    work.write_text("keep me", encoding="utf-8")

    with pytest.raises(FileExistsError):
        runner.run(release, work, ledger)

    if seeded:
        assert ledger.path.read_bytes() == original
    else:
        assert not ledger.path.exists()
    assert work.read_text(encoding="utf-8") == "keep me"


def test_is_screen_requires_measurable_v1_2_bars_and_hard_gates():
    passing = dict(annual_return=0.36, max_drawdown=0.18, return_drawdown=2, pf=1.8, stress_pf=1.5,
                   sharpe=1.9, dsr=0.96, recovery_days=120, trade_cost_multiple=6, trade_count=400,
                   years_elapsed=4, includes_2020_and_2022=True, worst_year_return=0.2,
                   consecutive_losing_years=0, without_best_year=0.95, profitable_year_fraction=1,
                   stress_net_usd=500, total_trials=275, trimmed=dict(pf=1.3, net_usd=200))
    assert runner.is_screen(passing) == []
    assert runner.meets_wave_target(passing)
    assert not runner.meets_wave_target(dict(passing, max_drawdown=0.19))
    failed = dict(passing, max_drawdown=0.201, stress_pf=1.29, trimmed=dict(pf=1.09, net_usd=0))
    assert set(runner.is_screen(failed)) == {"max_drawdown", "profit_factor", "1_cost_doubling", "2_trim_winners"}
