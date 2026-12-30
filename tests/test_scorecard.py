import json

import pytest

from conftest import FixedSignals
from mnq_factory import cli
from mnq_factory.scorecard import METRIC_LABELS, QCReproduction, evaluate, score
from mnq_factory.strategy import get_strategy, list_strategies, load_strategy


@pytest.fixture
def champion():
    return {
        "annual_return": 0.36, "max_drawdown": 0.12, "return_drawdown": 3,
        "pf": 2, "stress_pf": 1.9, "stress_net_usd": 1, "sharpe": 1.4, "dsr": 0.97,
        "recovery_days": 120, "trade_cost_multiple": 6, "trade_count": 300,
        "years_elapsed": 6, "includes_2020_and_2022": True,
        "worst_year_return": 0, "profitable_year_fraction": 0.85,
        "consecutive_losing_years": 0, "without_best_year": 1, "total_trials": 27,
        "plateau": {"isolated": False, "fraction_pf_130": 0.95,
                    "fraction_pf_140": 0.81, "no_axial_cliff": True},
        "trimmed": {"pf": 1.10, "net_usd": 1},
        "oos": {"out_of_sample": {"pf": 1.6, "annual_return": 0.28},
                "pf_retention": 0.8, "return_retention": 0.8},
    }


def test_all_champion_metrics_and_gates_and_pending_qc(champion):
    statuses, gates, verdict = evaluate(champion, QCReproduction(0.05, 0.15, 0.90))
    assert len(statuses) == len(METRIC_LABELS) == 12
    assert set(statuses.values()) == {"champion"}
    assert len(gates) == 7
    assert set(gates.values()) == {"pass"}
    assert verdict == "王牌"

    _, gates, verdict = evaluate(champion)
    assert gates["4_qc_reproduction"] == "pending"
    assert verdict == "达标"

    _, gates, verdict = evaluate(champion, QCReproduction(0.051, 0.15, 0.9))
    assert gates["4_qc_reproduction"] == "fail"
    assert verdict == "淘汰"
    with pytest.raises(ValueError, match="cannot exceed"):
        QCReproduction(0.05, 0.15, 1.01)


@pytest.mark.parametrize(("changes", "gate"), [
    ({"stress_pf": 1.2999}, "1_cost_doubling"),
    ({"stress_net_usd": -1}, "1_cost_doubling"),
    ({"trimmed": {"pf": 1.09, "net_usd": 1}}, "2_trim_winners"),
    ({"trimmed": {"pf": 1.10, "net_usd": -1}}, "2_trim_winners"),
    ({"plateau": {"isolated": False, "fraction_pf_130": 0.69, "fraction_pf_140": 0.65,
                  "no_axial_cliff": False}}, "6_parameter_plateau"),
    ({"plateau": {"isolated": True, "fraction_pf_130": 0.7, "fraction_pf_140": 0.65,
                  "no_axial_cliff": False}}, "6_parameter_plateau"),
    ({"total_trials": None, "dsr": None}, "7_registered_trials"),
])
def test_hard_gate_failures_are_vetoes(champion, changes, gate):
    _, gates, verdict = evaluate(champion | changes)
    assert gates[gate] == "fail"
    assert verdict == "淘汰"


@pytest.mark.parametrize(("changes", "metric"), [
    ({"annual_return": 0.179}, "annual_return"),
    ({"max_drawdown": 0.221}, "max_drawdown"),
    ({"return_drawdown": 0.99}, "return_drawdown"),
    ({"pf": 1.449}, "profit_factor"),
    ({"sharpe": 0.79}, "sharpe"),
    ({"dsr": 0.499}, "dsr"),
    ({"recovery_days": 301}, "recovery"),
    ({"trade_cost_multiple": 2.999}, "trade_expectancy"),
    ({"trade_count": 199}, "sample"),
    ({"consecutive_losing_years": 2}, "annual_stability"),
    ({"without_best_year": 0}, "annual_stability"),
    ({"oos": {"out_of_sample": None, "pf_retention": None, "return_retention": None}}, "oos"),
])
def test_metric_redlines(champion, changes, metric):
    statuses, _, verdict = evaluate(champion | changes)
    assert statuses[metric] == "redline"
    assert verdict == "淘汰"


def test_profitable_oos_with_353_percent_retention_cannot_rescue_failed_is(champion):
    before = dict(pf=1.8, annual_return=.0507, max_drawdown=.02, return_drawdown=2.53, sharpe=1.2, recovery_days=50)
    oos = dict(in_sample=before, out_of_sample={"pf": 1.8, "annual_return": .1791},
               pf_retention=1., return_retention=.1791 / .0507)
    assert evaluate(champion | {"oos": oos})[0]["oos"] == "redline"
    oos["in_sample"] = before | {"annual_return": .25}
    assert evaluate(champion | {"oos": oos})[0]["oos"] == "pass"
    assert evaluate(champion | {"oos": oos | {"is_gate_passed": False}})[0]["oos"] == "redline"


def test_borderline_is_single_and_never_return_drawdown(champion):
    m = champion | {"annual_return": 0.209, "return_drawdown": 1.3}
    statuses, _, verdict = evaluate(m)
    assert statuses["annual_return"] == "borderline"
    assert verdict == "达标"
    assert evaluate(m | {"sharpe": 0.95})[2] == "淘汰"
    assert evaluate(m | {"annual_return": 0.2089})[2] == "淘汰"
    assert evaluate(champion | {"return_drawdown": 1.29})[2] == "淘汰"
    assert evaluate(champion | {"includes_2020_and_2022": False})[2] == "淘汰"


def test_cli_external_plugin_and_json_markdown(bars, tmp_path, monkeypatch, capsys):
    module = tmp_path / "user_strategy.py"
    module.write_text(
        "from mnq_factory.strategy import Strategy\n"
        "import pandas as pd\n"
        "class External(Strategy):\n"
        "    name = 'external'\n"
        "    default_params = {'period': 10}\n"
        "    primary_params = ('period',)\n"
        "    def generate_signals(self, bars, params):\n"
        "        return pd.Series(0, index=bars.index)\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(cli, "fetch_bars", lambda *args: bars.assign(source="test"))
    md = tmp_path / "score.md"
    output = tmp_path / "score.json"
    cli.main(["--strategy-spec", "user_strategy:External", "--trials", "1",
              "--json-out", str(output), "--md-out", str(md)])
    document = json.loads(output.read_text())
    assert document["strategy"] == "external"
    assert document["verdict"] == "淘汰"
    assert document["metrics"]["trade_count"] == 0
    assert document["metrics"]["sharpe"] is None
    assert document["metrics"]["total_trials"] == 3
    assert document["gates"]["3_normalization"] == document["gates"]["5_single_contract"] == "pass"
    markdown = md.read_text()
    assert markdown == capsys.readouterr().out
    assert "Independent QuantConnect reproduction not run" in markdown
    assert "test` × 6" in markdown


def test_cli_and_registry_errors():
    assert "baseline_donchian" in list_strategies()
    assert get_strategy("baseline_donchian").default_params == {"breakout": 20, "exit": 10, "ema": 50}
    with pytest.raises(ValueError, match="unknown strategy"):
        get_strategy("not_registered")
    with pytest.raises(ValueError, match="module:ClassName"):
        load_strategy("missing-colon")
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--start", "2020-02-01"])


def test_unregistered_trials_fail_and_holdout_can_be_empty(bars):
    card = score(bars.iloc[:2], load_strategy("mnq_factory.strategies.baseline_donchian:BaselineDonchian"))
    assert card.metrics["dsr"] is None
    assert card.metrics["oos"]["out_of_sample"] is None
    assert card.gates["7_registered_trials"] == "fail"
    assert "Not available" in card.format_markdown()
