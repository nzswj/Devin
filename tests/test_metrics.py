import math

import pandas as pd
import pytest

from conftest import FixedSignals, make_bars
from mnq_factory.backtest import Costs
from mnq_factory.metrics import (
    calculate_metrics, deflated_sharpe, drawdown, out_of_sample, parameter_variants,
    profit_factor, trim_winners, yearly_capital,
)
from mnq_factory.strategy import Strategy


def test_annual_b_stitched_equity_and_summary(bars):
    assert yearly_capital(bars).to_dict() == {2020: 40.0, 2021: 80.0}
    m = calculate_metrics(bars, FixedSignals(), trials=1)
    assert m["annual"] == [
        {"year": 2020, "capital_usd": 40.0, "return": pytest.approx(0.044)},
        {"year": 2021, "capital_usd": 80.0, "return": pytest.approx(-0.028)},
    ]
    expected_annual = 0.016 * 365.2425 / 371
    assert m["annual_return"] == pytest.approx(expected_annual)
    assert m["monthly_return"] == pytest.approx(expected_annual / 12)
    assert m["max_drawdown"] == pytest.approx(0.028)
    assert m["return_drawdown"] == pytest.approx(expected_annual / 0.028)
    assert m["sharpe"] == pytest.approx(0.002666666666666667 / math.sqrt(0.0002634666666666667) * math.sqrt(252))
    assert m["pf"] == pytest.approx(1.76 / 2.24)
    assert m["stress_pf"] == 0
    assert m["stress_net_usd"] == pytest.approx(-4.96)
    assert m["underwater_at_end"]
    assert m["recovery_days"] == 2
    assert m["mean_trade_usd"] == pytest.approx(-0.24)
    assert m["trade_cost_multiple"] == pytest.approx(-0.24 / 2.24)
    assert m["trade_count"] == 2
    assert m["years_elapsed"] == pytest.approx(371 / 365.2425)
    assert not m["includes_2020_and_2022"]
    assert m["worst_year_return"] == pytest.approx(-0.028)
    assert m["without_best_year"] == pytest.approx(-0.028)
    assert m["profitable_year_fraction"] == 0.5
    assert m["consecutive_losing_years"] == 1


def test_drawdown_from_start_and_recovery_from_peak():
    days = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-10", "2020-04-01", "2020-04-02"])
    depth, duration, open_at_end = drawdown(pd.Series([-0.25, 0.5, -0.125, -0.125, 0.25], index=days))
    assert depth == pytest.approx(0.25)
    assert duration == 90
    assert not open_at_end


def test_dsr_reference_and_trial_penalty():
    values = pd.Series([-0.01, 0.0, 0.01, 0.02, 0.03] * 10)
    assert deflated_sharpe(values, 1) == pytest.approx(0.9999987313)
    assert deflated_sharpe(values, 20) == pytest.approx(0.9980115953)
    assert deflated_sharpe(values, None) is None
    assert deflated_sharpe(pd.Series([0.0] * 20), 2) is None
    assert deflated_sharpe(pd.Series([0.0, 0.01]), 1) is None


def test_pf_and_trim_fraction_and_minimum_winners():
    pnl = pd.Series([10] * 10 + [1] * 290 + [-2] * 10)
    assert profit_factor(pnl) == 19.5
    assert trim_winners(pnl) == {"requested": 7, "removed": 7, "net_usd": 300.0, "pf": 16.0}
    assert trim_winners(pd.Series([3, -5])) == {
        "requested": 5, "removed": 1, "net_usd": -5.0, "pf": 0.0
    }
    assert profit_factor(pd.Series([], dtype=float)) == 0
    assert profit_factor(pd.Series([1])) == math.inf


class WindowStrategy(Strategy):
    name = "window"
    default_params = {"window": 10, "scalar": 10.0}
    primary_params = ("window", "scalar")

    def generate_signals(self, bars, params):
        return pd.Series(1 if params["window"] >= 10 else -1, index=bars.index)


def test_parameter_grid_rounding_and_trial_count():
    variants = parameter_variants(WindowStrategy.default_params, WindowStrategy.primary_params)
    assert len(variants) == 8
    assert {"window": 8, "scalar": 12.0} in variants
    assert WindowStrategy.default_params not in variants
    assert parameter_variants({"window": 1}, ("window",)) == []
    dates = pd.date_range("2020-01-02", periods=20)
    bars = make_bars(dates, range(100, 120), range(101, 121))
    m = calculate_metrics(bars, WindowStrategy(), trials=3)
    assert m["registered_trials"] == 3
    assert m["total_trials"] == 11
    plateau = m["plateau"]
    assert plateau["neighbor_count"] == 8
    assert plateau["fraction_pf_130"] == plateau["fraction_pf_140"] == 5 / 8
    assert not plateau["isolated"]
    assert not plateau["no_axial_cliff"]
    with pytest.raises(ValueError, match="positive integer"):
        calculate_metrics(bars, WindowStrategy(), trials=0)


def test_holdout_is_chronological_starts_flat_and_uses_full_year_b():
    dates = pd.date_range("2020-01-02", periods=8)
    bars = make_bars(dates, range(100, 108), range(101, 109))
    signals = pd.Series(1, index=bars.index)
    result = out_of_sample(bars, signals, yearly_capital(bars), Costs(), 0.5)
    assert result["in_sample"]["end"] == "2020-01-05"
    assert result["out_of_sample"]["start"] == "2020-01-06"
    for sample in [result["in_sample"], result["out_of_sample"]]:
        assert sample["trades"] == 1
        assert sample["annual_return"] == pytest.approx((6 - 2.24) / 40.4 * 365.2425 / 4)
    assert result["pf_retention"] == 1
    assert result["return_retention"] == pytest.approx(1)
    assert out_of_sample(bars, signals, yearly_capital(bars), Costs(), 0.99)["out_of_sample"] is None
    with pytest.raises(ValueError, match="between 0 and 1"):
        out_of_sample(bars, signals, yearly_capital(bars), Costs(), 1)
