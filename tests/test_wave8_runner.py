import gzip
import json

import pytest

from scripts.wave8 import IS, IS_TRIALS, MAX_TRIALS, ReleaseProvider, evaluate_trial, grid, load


def test_is_grid_is_predeclared_and_balanced():
    trials = list(grid())
    assert len(trials) == IS_TRIALS == 16
    assert len({tuple(row.values()) for row in trials}) == 16
    assert MAX_TRIALS - IS_TRIALS == 4
    for shorts in (True, False):
        subset = [trial for trial in trials if trial["allow_short"] is shorts]
        assert len(subset) == 8
        assert {row["trend_sma_days"] for row in subset} == {20, 50}
        assert {row["or_bars"] for row in subset} == {2, 4}
        assert {row["min_or_move_atr"] for row in subset} == {.25, .35}
        assert {row["stop_atr_mult"] for row in subset} == {.35, .50}
        assert {row["max_or_range_atr"] for row in subset} == {1.0}


def test_is_provider_stops_at_globex_boundary(tmp_path):
    path = tmp_path / "mnq_15m_2020_2026.csv.gz"
    with gzip.open(path, "wt") as stream:
        stream.write("ts,open,high,low,close,volume,symbol\n"
                     "2019-12-31 22:45:00+00:00,invalid\n"
                     "2020-01-01 23:00:00+00:00,100,101,99,100,10,MNQH0\n"
                     "2023-12-29 20:45:00+00:00,100,101,99,100,10,MNQH4\n"
                     "2023-12-31 23:00:00+00:00,invalid\n")
    raw = ReleaseProvider(path).load(*IS)
    assert list(raw.symbol) == ["MNQH0", "MNQH4"]
    bars = load(tmp_path, IS)
    assert list(bars.session.dt.strftime("%Y-%m-%d")) == ["2020-01-02", "2023-12-29"]


@pytest.mark.parametrize(("field", "value", "row"), [
    ("max_drawdown", .23, "max_drawdown"),
    ("recovery_days", 301, "recovery"),
    ("pf", 1.44, "profit_factor"),
    ("annual_return", .17, "annual_return"),
    ("sharpe", .79, "sharpe"),
])
def test_evaluate_rejects_is_eliminated_trials_before_loading_data(tmp_path, field, value, row):
    metrics = dict(annual_return=.30, max_drawdown=.18, return_drawdown=1.66,
                   pf=1.80, stress_pf=1.60, sharpe=1.20, dsr=.85, recovery_days=150,
                   trade_cost_multiple=5, trade_count=250, years_elapsed=4,
                   includes_2020_and_2022=True, worst_year_return=.01,
                   consecutive_losing_years=0, without_best_year=.40, profitable_year_fraction=1.0)
    metrics[field] = value
    ledger = tmp_path / "is-trials.jsonl"
    ledger.write_text("".join(json.dumps(dict(trial_id=i, params=params, metrics=metrics)) + "\n"
                              for i, params in enumerate(grid(), 1)))
    with pytest.raises(ValueError, match=f"IS trial 1 breached V1.2 redlines: {row}$"):
        evaluate_trial(tmp_path / "missing-data", tmp_path, 1)
    assert list(tmp_path.iterdir()) == [ledger]
