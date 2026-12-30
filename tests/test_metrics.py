import math

import pandas as pd
import pytest

from conftest import FixedSignals, make_bars
from mnq_factory import metrics
from mnq_factory.backtest import Costs
from mnq_factory.metrics import (
    b_normalized_correlation, calculate_metrics, deflated_sharpe, drawdown, is_passes_redlines,
    out_of_sample, parameter_variants, profit_factor, trim_winners, yearly_capital,
)
from mnq_factory.strategy import Strategy


def test_annual_b_stitched_equity_and_summary(bars):
    assert yearly_capital(bars).to_dict() == pytest.approx({2020: 40.0, 2021: 41.2})
    m = calculate_metrics(bars, FixedSignals(), trials=1)
    assert m["annual"] == [
        {"year": 2020, "capital_usd": 40.0, "return": pytest.approx(0.044)},
        {"year": 2021, "capital_usd": pytest.approx(41.2), "return": pytest.approx(-2.24 / 41.2)},
    ]
    expected_annual = (0.044 - 2.24 / 41.2) * 365.2425 / 371
    assert m["annual_return"] == pytest.approx(expected_annual)
    assert m["monthly_return"] == pytest.approx(expected_annual / 12)
    assert m["max_drawdown"] == pytest.approx(2.24 / 41.2)
    assert m["return_drawdown"] == pytest.approx(expected_annual / (2.24 / 41.2))
    daily = pd.Series([0, 0.88 / 40, 0.88 / 40, 0, -1.12 / 41.2, -1.12 / 41.2])
    assert m["sharpe"] == pytest.approx(daily.mean() / daily.std() * math.sqrt(252))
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
    assert m["worst_year_return"] == pytest.approx(-2.24 / 41.2)
    assert m["without_best_year"] == pytest.approx(-2.24 / 41.2)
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
    result = out_of_sample(bars, signals, yearly_capital(bars), Costs(), 0.5, enforce_is_gate=False)
    assert result["in_sample"]["end"] == "2020-01-05"
    assert result["out_of_sample"]["start"] == "2020-01-06"
    for sample in [result["in_sample"], result["out_of_sample"]]:
        assert sample["trades"] == 1
        assert sample["annual_return"] == pytest.approx((6 - 2.24) / 40 * 365.2425 / 4)
    assert result["pf_retention"] == 1
    assert result["return_retention"] == pytest.approx(1)
    assert out_of_sample(bars, signals, yearly_capital(bars), Costs(), 0.99)["out_of_sample"] is None
    with pytest.raises(ValueError, match="between 0 and 1"):
        out_of_sample(bars, signals, yearly_capital(bars), Costs(), 1)


def test_failed_is_never_dispatches_oos_and_diagnostic_opt_out_keeps_gate_failed(monkeypatch):
    dates = pd.date_range("2020-01-02", periods=8)
    bars = make_bars(dates, [100] * 8, [101] * 8)
    signals = pd.Series(1, index=dates)
    calls = []
    replay = metrics.backtest

    def capture(segment, *args):
        calls.append(segment.index)
        return replay(segment, *args)

    monkeypatch.setattr(metrics, "backtest", capture)
    result = out_of_sample(bars, signals, yearly_capital(bars), Costs(), .5)
    assert len(calls) == 1 and calls[0].equals(dates[:4])
    assert result["is_gate_passed"] is False
    assert {"annual_return", "pf", "trade_count"}.issubset(result["is_redline_failures"])
    assert result["out_of_sample"] is result["pf_retention"] is result["return_retention"] is None
    diagnostic = out_of_sample(bars, signals, yearly_capital(bars), Costs(), .5, enforce_is_gate=False)
    assert calls[-1].equals(dates[4:])
    assert diagnostic["out_of_sample"] is not None and diagnostic["is_gate_passed"] is False


def test_passing_is_evaluates_oos():
    dates = pd.bdate_range("2020-01-02", "2026-12-31")
    opens = [1020, 1000] * (len(dates) // 2 + 1)
    bars = make_bars(dates, opens[:len(dates)], [max(1010, v) for v in opens[:len(dates)]])
    signals = pd.Series([1, 0] * (len(dates) // 2 + 1), dtype=int).iloc[:len(dates)].set_axis(dates)
    result = out_of_sample(bars, signals, yearly_capital(bars), Costs(), .6)
    assert result["is_gate_passed"] and result["is_redline_failures"] == []
    assert result["out_of_sample"]["annual_return"] > 0


def test_is_redlines_inclusive_and_missing_sharpe_fails():
    core = dict(annual_return=.18, max_drawdown=.22, return_drawdown=1., pf=1.45, sharpe=.8, recovery_days=300)
    assert is_passes_redlines(core) == (True, [])
    assert is_passes_redlines(core | {"sharpe": None, "trade_count": 199}) == (False, ["sharpe", "trade_count"])


def test_active_day_correlations_use_b_and_keep_one_sided_activity():
    dates = pd.to_datetime(["2020-01-02", "2020-01-03", "2021-01-04", "2021-01-05", "2021-01-06"])
    legs = {
        "a": pd.Series([100., 200., 300., 0.], index=dates[:4]),
        "b": pd.Series([100., 0., 200., 0.], index=dates[1:]),
        "flat": pd.Series(0., index=dates),
        "single": pd.Series([1.0], index=dates[2:3]),
    }
    result = b_normalized_correlation(legs, pd.Series({2020: 100, 2021: 200}))
    normalized_a = pd.Series([1., 2., 1.5, 0., 0.])
    normalized_b = pd.Series([0., 1., 0., 1., 0.])
    assert result["full_day"].loc["a", "b"] == pytest.approx(normalized_a.corr(normalized_b))
    assert result["active_day"].loc["a", "b"] == pytest.approx(normalized_a[:4].corr(normalized_b[:4]))
    assert result["active_day_counts"].loc["a", "b"] == result["active_day_counts"].loc["b", "a"] == 4
    assert result["active_day"].loc["flat", "flat"] == 1.
    assert math.isnan(result["active_day"].loc["a", "flat"])
    assert math.isnan(result["active_day"].loc["flat", "single"])


def test_correlation_empty_and_missing_annual_capital():
    assert all(frame.empty for frame in b_normalized_correlation({}, pd.Series(dtype=float)).values())
    with pytest.raises(ValueError, match="annual B"):
        b_normalized_correlation({"a": pd.Series([1.], index=pd.to_datetime(["2020-01-02"]))},
                                 pd.Series({2021: 100}))
    with pytest.raises(ValueError, match="nonmissing dates"):
        b_normalized_correlation({"a": pd.Series([1., 2.])}, pd.Series({2020: 100}))
