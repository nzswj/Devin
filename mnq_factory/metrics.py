from collections.abc import Mapping
from itertools import product
import math

import numpy as np
import pandas as pd
from scipy.stats import kurtosis, norm, skew

from .backtest import MULTIPLIER, BacktestResult, Costs, backtest, backtest_magnified
from .data import session_dates
from .intraday import back_adjust_bars
from .strategy import Strategy


def yearly_capital(bars: pd.DataFrame) -> pd.Series:
    if bars.empty:
        return pd.Series(dtype=float, name="B")
    sessions = session_dates(bars)
    closes = bars["close"].groupby(sessions.year).last()
    bases = closes.shift(fill_value=bars["open"].iloc[0])
    return (bases * (MULTIPLIER * 0.20)).rename("B")


def daily_returns(result: BacktestResult, capital: pd.Series) -> pd.Series:
    return result.daily_pnl / result.daily_pnl.index.year.map(capital)


def b_normalized_correlation(daily_pnls: Mapping[str, pd.Series], capital: pd.Series) -> dict:
    normalized = {}
    for name, pnl in daily_pnls.items():
        if not isinstance(pnl.index, pd.DatetimeIndex) or not pnl.index.is_unique or pnl.index.hasnans:
            raise ValueError("daily P&L requires unique, nonmissing dates")
        benchmark = pnl.index.year.map(capital).to_numpy(dtype=float)
        if not (np.isfinite(benchmark) & (benchmark > 0)).all():
            raise ValueError("annual B must be finite and positive for every P&L date")
        if not np.isfinite(pnl.to_numpy(dtype=float, na_value=np.nan)).all():
            raise ValueError("daily P&L must be finite")
        normalized[name] = pnl / benchmark
    returns = pd.DataFrame(normalized).sort_index().fillna(0.0)
    names = returns.columns
    active = pd.DataFrame(np.nan, index=names, columns=names)
    counts = pd.DataFrame(0, index=names, columns=names, dtype=int)
    for i, a in enumerate(names):
        for b in names[i:]:
            sample = returns.loc[(returns[a] != 0) | (returns[b] != 0)]
            counts.loc[a, b] = counts.loc[b, a] = len(sample)
            if a == b:
                active.loc[a, b] = 1.0
            elif len(sample) >= 2 and sample[a].nunique() > 1 and sample[b].nunique() > 1:
                active.loc[a, b] = active.loc[b, a] = sample[a].corr(sample[b])
    return {"full_day": returns.corr(), "active_day": active, "active_day_counts": counts}


def elapsed_years(index: pd.DatetimeIndex) -> float:
    return ((index[-1] - index[0]).days + 1) / 365.2425


def profit_factor(pnl: pd.Series) -> float:
    gains = float(pnl[pnl > 0].sum())
    losses = -float(pnl[pnl < 0].sum())
    return gains / losses if losses else (math.inf if gains else 0.0)


def sharpe(returns: pd.Series) -> float | None:
    std = returns.std(ddof=1)
    return float(returns.mean() / std * math.sqrt(252)) if std > 0 else None


def deflated_sharpe(returns: pd.Series, trials: float | None) -> float | None:
    """DSR in daily units, using the iid zero-Sharpe null for trial dispersion."""
    if trials is None or trials < 1 or len(returns) < 4:
        return None
    std = returns.std(ddof=1)
    if not std > 0:
        return None
    sr = float(returns.mean() / std)
    skewness = float(skew(returns, bias=False))
    raw_kurtosis = float(kurtosis(returns, fisher=True, bias=False)) + 3
    variance_term = 1 - skewness * sr + (raw_kurtosis - 1) * sr**2 / 4
    if not math.isfinite(variance_term) or variance_term <= 0:
        return None
    root_n = math.sqrt(len(returns) - 1)
    hurdle = 0.0
    if trials > 1:
        euler_gamma = 0.5772156649015329
        hurdle = max(0.0, (
            (1 - euler_gamma) * norm.isf(1 / trials)
            + euler_gamma * norm.isf(1 / (trials * math.e))
        ) / root_n)
    return float(norm.cdf((sr - hurdle) * root_n / math.sqrt(variance_term)))


def drawdown(returns: pd.Series) -> tuple[float, int, bool]:
    equity = returns.cumsum()
    depth = float((equity.cummax().clip(lower=0) - equity).max())
    peak = 0.0
    peak_date = equity.index[0] - pd.Timedelta(days=1)
    longest = 0
    underwater = False
    for day, value in equity.items():
        if value >= peak:
            if underwater:
                longest = max(longest, (day - peak_date).days)
            peak, peak_date = value, day
            underwater = False
        else:
            underwater = True
    if underwater:
        longest = max(longest, (equity.index[-1] - peak_date).days)
    return depth, longest, underwater


def trim_winners(pnl: pd.Series) -> dict:
    requested = max(5, math.ceil(len(pnl) * 0.02))
    winners = pnl[pnl > 0].nlargest(requested)
    remainder = pnl.drop(winners.index)
    return {
        "requested": requested,
        "removed": len(winners),
        "net_usd": float(remainder.sum()),
        "pf": profit_factor(remainder),
    }


def parameter_variants(
    params: Mapping[str, int | float], primary: tuple[str, ...]
) -> list[dict[str, int | float]]:
    if len(set(primary)) != len(primary):
        raise ValueError("primary parameters must be unique")
    axes = []
    for key in primary:
        center = params[key]
        if isinstance(center, bool) or not isinstance(center, (int, float)) or not math.isfinite(center):
            raise ValueError(f"primary parameter {key!r} must be finite and numeric")
        values = [center * factor for factor in (0.8, 1.2)]
        if isinstance(center, int):
            values = [round(value) for value in values]
        axes.append(sorted({center, *values}))
    return [
        dict(params, **dict(zip(primary, values)))
        for values in product(*axes)
        if any(params[key] != value for key, value in zip(primary, values))
    ]


def _simulate(bars, signals, costs, bars_1m):
    if bars_1m is not None:
        return backtest_magnified(bars_1m, bars, signals, costs)
    return backtest(bars, signals, costs)


def parameter_plateau(
    bars: pd.DataFrame, strategy: Strategy, costs: Costs, params: dict, variants: list[dict],
    *, bars_1m: pd.DataFrame | None = None,
) -> dict:
    results = []
    indicator_bars = back_adjust_bars(bars)
    for variant in variants:
        result = _simulate(bars, strategy.generate_signals(indicator_bars, variant), costs, bars_1m)
        changes = sum(params[key] != variant[key] for key in strategy.primary_params)
        results.append({"parameters": variant, "pf": profit_factor(result.trades["net_pnl"]), "changed": changes})
    count = len(results)
    adjacent = [entry["pf"] for entry in results if entry["changed"] == 1]
    return {
        "neighbor_count": count,
        "fraction_pf_130": sum(entry["pf"] >= 1.30 for entry in results) / count if count else None,
        "fraction_pf_140": sum(entry["pf"] >= 1.40 for entry in results) / count if count else None,
        "isolated": bool(adjacent) and not any(pf >= 1.30 for pf in adjacent),
        "no_axial_cliff": bool(adjacent) and all(pf >= 1.30 for pf in adjacent),
        "neighbors": results,
    }


def is_passes_redlines(is_metrics: dict) -> tuple[bool, list[str]]:
    minimums = {"annual_return": 0.18, "return_drawdown": 1.0, "pf": 1.45, "sharpe": 0.8}
    maximums = {"max_drawdown": 0.22, "recovery_days": 300}
    for key, limit in {
        "trade_count": 200, "years_elapsed": 3, "trade_cost_multiple": 3, "dsr": 0.50,
    }.items():
        if key in is_metrics:
            minimums[key] = limit
    failures = [
        key for key, limit in minimums.items()
        if (value := is_metrics.get(key)) is None or not value >= limit
    ]
    failures.extend(
        key for key, limit in maximums.items()
        if (value := is_metrics.get(key)) is None or not value <= limit
    )
    if is_metrics.get("consecutive_losing_years", 0) >= 2 or is_metrics.get("without_best_year", 1) <= 0:
        failures.append("annual_stability")
    return not failures, failures


def out_of_sample(
    bars: pd.DataFrame,
    signals: pd.Series,
    capital: pd.Series,
    costs: Costs,
    in_sample_fraction: float,
    *,
    enforce_is_gate: bool = True,
    bars_1m: pd.DataFrame | None = None,
    total_trials: int | None = None,
) -> dict:
    if not 0 < in_sample_fraction < 1:
        raise ValueError("in-sample fraction must be between 0 and 1")
    sessions = session_dates(bars)
    unique = sessions.unique()
    boundary = int(len(unique) * in_sample_fraction)
    result = {
        "in_sample": None, "out_of_sample": None, "pf_retention": None, "return_retention": None,
        "is_gate_passed": False, "is_redline_failures": [],
    }
    if min(boundary, len(unique) - boundary) < 2:
        return result
    split = unique[boundary]
    boundary = sessions.searchsorted(split)
    minute_boundary = session_dates(bars_1m).searchsorted(split) if bars_1m is not None else None

    def simulate_segment(period, minute_period):
        segment = bars.iloc[period]
        minutes = bars_1m.iloc[minute_period] if bars_1m is not None else None
        simulation = _simulate(segment, signals.iloc[period], costs, minutes)
        days = simulation.daily_pnl.index
        returns = daily_returns(simulation, capital)
        pnl = simulation.trades["net_pnl"]
        annual = returns.groupby(returns.index.year).sum()
        return {
            "start": days[0].date().isoformat(),
            "end": days[-1].date().isoformat(),
            "trades": len(pnl),
            "trade_count": len(pnl),
            "trade_cost_multiple": float(pnl.mean()) / (2 * costs.per_side) if len(pnl) else None,
            "years_elapsed": elapsed_years(days),
            "consecutive_losing_years": _longest_losing_run(annual),
            "without_best_year": float(annual.drop(annual.idxmax()).sum()) if len(annual) > 1 else 0.0,
            **_performance(returns, pnl),
            **({"dsr": deflated_sharpe(returns, total_trials)} if total_trials is not None else {}),
        }
    before = result["in_sample"] = simulate_segment(slice(None, boundary), slice(None, minute_boundary))
    result["is_gate_passed"], result["is_redline_failures"] = is_passes_redlines(before)
    if enforce_is_gate and not result["is_gate_passed"]:
        return result
    after = result["out_of_sample"] = simulate_segment(slice(boundary, None), slice(minute_boundary, None))
    if before["pf"] > 0:
        if not math.isinf(before["pf"]):
            result["pf_retention"] = after["pf"] / before["pf"]
        elif math.isinf(after["pf"]):
            result["pf_retention"] = 1.0
        else:
            result["pf_retention"] = 0.0
    if before["annual_return"] > 0:
        result["return_retention"] = after["annual_return"] / before["annual_return"]
    return result


def calculate_metrics(
    bars: pd.DataFrame,
    strategy: Strategy,
    costs: Costs = Costs(),
    trials: int | None = None,
    in_sample_fraction: float = 0.7,
    *,
    bars_1m: pd.DataFrame | None = None,
) -> dict:
    if trials is not None and (type(trials) is not int or trials < 1):
        raise ValueError("registered trials must be a positive integer")
    params = dict(strategy.default_params)
    signals = strategy.generate_signals(back_adjust_bars(bars), params)
    baseline = _simulate(bars, signals, costs, bars_1m)
    stress = _simulate(bars, signals, costs.doubled(), bars_1m)
    raw = bars if bars_1m is None else bars_1m
    variants = parameter_variants(params, strategy.primary_params)
    total_trials = trials + len(variants) if trials is not None else None
    return {
        "parameters": params,
        **summarize_backtests(raw, baseline, stress, costs, total_trials),
        "registered_trials": trials,
        "plateau": parameter_plateau(bars, strategy, costs, params, variants, bars_1m=bars_1m),
        "oos": out_of_sample(
            bars, signals, yearly_capital(raw), costs, in_sample_fraction,
            bars_1m=bars_1m, total_trials=total_trials,
        ),
    }


def _performance(returns: pd.Series, pnl: pd.Series) -> dict:
    max_dd, recovery, underwater = drawdown(returns)
    annual_return = float(returns.sum() / elapsed_years(returns.index))
    return {
        "annual_return": annual_return,
        "max_drawdown": max_dd,
        "return_drawdown": annual_return / max_dd if max_dd else (math.inf if annual_return > 0 else 0.0),
        "pf": profit_factor(pnl),
        "sharpe": sharpe(returns),
        "recovery_days": recovery,
        "underwater_at_end": underwater,
    }


def _longest_losing_run(annual: pd.Series) -> int:
    losing_run = longest = 0
    for value in annual:
        losing_run = losing_run + 1 if value < 0 else 0
        longest = max(losing_run, longest)
    return longest


def summarize_backtests(
    bars: pd.DataFrame, baseline: BacktestResult, stress: BacktestResult, costs: Costs, total_trials: int | None,
    *, capital: pd.Series | None = None,
) -> dict:
    if capital is None:
        capital = yearly_capital(bars)
    returns = daily_returns(baseline, capital)
    annual = returns.groupby(returns.index.year).sum()
    years = elapsed_years(returns.index)
    pnl = baseline.trades["net_pnl"]
    performance = _performance(returns, pnl)
    trade_count = len(pnl)
    return {
        **performance,
        "monthly_return": performance["annual_return"] / 12,
        "stress_pf": profit_factor(stress.trades["net_pnl"]),
        "stress_net_usd": float(stress.daily_pnl.sum()),
        "dsr": deflated_sharpe(returns, total_trials),
        "total_trials": total_trials,
        "round_trip_usd": 2 * costs.per_side,
        "mean_trade_usd": float(pnl.mean()) if trade_count else None,
        "trade_cost_multiple": float(pnl.mean()) / (2 * costs.per_side) if trade_count else None,
        "net_usd": float(baseline.daily_pnl.sum()),
        "trade_count": trade_count,
        "years_elapsed": years,
        "includes_2020_and_2022": {2020, 2022}.issubset(annual.index),
        "worst_year_return": float(annual.min()),
        "profitable_year_fraction": float((annual > 0).mean()),
        "consecutive_losing_years": _longest_losing_run(annual),
        "without_best_year": float(annual.drop(annual.idxmax()).sum()),
        "annual": [
            {"year": int(year), "capital_usd": float(capital[year]), "return": float(value)}
            for year, value in annual.items()
        ],
        "trimmed": trim_winners(pnl),
    }
