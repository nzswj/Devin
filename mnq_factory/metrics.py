from collections.abc import Mapping
from itertools import product
import math

import numpy as np
import pandas as pd
from scipy.stats import kurtosis, norm, skew

from .backtest import MULTIPLIER, BacktestResult, Costs, backtest
from .data import session_dates
from .strategy import ExecutionStrategy, Strategy


def yearly_capital(bars: pd.DataFrame) -> pd.Series:
    sessions = session_dates(bars)
    closes = bars["close"].groupby(sessions).last() if "session" in bars else bars["close"]
    return (closes.groupby(closes.index.year).first() * (MULTIPLIER * 0.20)).rename("B")


def daily_returns(result: BacktestResult, capital: pd.Series) -> pd.Series:
    return result.daily_pnl / result.daily_pnl.index.year.map(capital)


def elapsed_years(index: pd.DatetimeIndex) -> float:
    return ((index[-1] - index[0]).days + 1) / 365.2425


def profit_factor(pnl: pd.Series) -> float:
    gains = float(pnl[pnl > 0].sum())
    losses = -float(pnl[pnl < 0].sum())
    return gains / losses if losses else (math.inf if gains else 0.0)


def sharpe(returns: pd.Series) -> float | None:
    std = returns.std(ddof=1)
    return float(returns.mean() / std * math.sqrt(252)) if std > 0 else None


def deflated_sharpe(returns: pd.Series, trials: int | None) -> float | None:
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
        hurdle = (
            (1 - euler_gamma) * norm.isf(1 / trials)
            + euler_gamma * norm.isf(1 / (trials * math.e))
        ) / root_n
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


def parameter_plateau(
    bars: pd.DataFrame, strategy: Strategy, costs: Costs, params: dict, variants: list[dict]
) -> dict:
    results = []
    for variant in variants:
        result = (
            strategy.run_backtest(bars, variant, costs) if isinstance(strategy, ExecutionStrategy)
            else backtest(bars, strategy.generate_signals(bars, variant), costs)
        )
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


def out_of_sample(
    bars: pd.DataFrame,
    signals: pd.Series | BacktestResult,
    capital: pd.Series,
    costs: Costs,
    in_sample_fraction: float,
) -> dict:
    if not 0 < in_sample_fraction < 1:
        raise ValueError("in-sample fraction must be between 0 and 1")
    sessions = session_dates(bars)
    unique = sessions.unique()
    boundary = int(len(unique) * in_sample_fraction)
    result = {"in_sample": None, "out_of_sample": None, "pf_retention": None, "return_retention": None}
    if min(boundary, len(unique) - boundary) < 2:
        return result
    boundary = sessions.searchsorted(unique[boundary])
    for key, period in (("in_sample", slice(None, boundary)), ("out_of_sample", slice(boundary, None))):
        segment = bars.iloc[period]
        if isinstance(signals, BacktestResult):
            first, last = segment.index[[0, -1]]
            trades = signals.trades
            closed = trades["exit_date"].between(first, last)
            if (trades.loc[closed, "entry_date"] < first).any():
                raise ValueError("executed split requires positions to be flat at the boundary")
            simulation = BacktestResult(trades.loc[closed], signals.daily_pnl.reindex(session_dates(segment).unique()))
        else:
            simulation = backtest(segment, signals.iloc[period], costs)
        days = simulation.daily_pnl.index
        result[key] = {
            "start": days[0].date().isoformat(),
            "end": days[-1].date().isoformat(),
            "trades": len(simulation.trades),
            "pf": profit_factor(simulation.trades["net_pnl"]),
            "annual_return": float(daily_returns(simulation, capital).sum() / elapsed_years(days)),
        }
    before, after = result["in_sample"], result["out_of_sample"]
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
) -> dict:
    if trials is not None and (type(trials) is not int or trials < 1):
        raise ValueError("registered trials must be a positive integer")
    params = dict(strategy.default_params)
    if isinstance(strategy, ExecutionStrategy):
        baseline = signals = strategy.run_backtest(bars, params, costs)
        stress = strategy.run_backtest(bars, params, costs.doubled())
    else:
        signals = strategy.generate_signals(bars, params)
        baseline = backtest(bars, signals, costs)
        stress = backtest(bars, signals, costs.doubled())
    capital = yearly_capital(bars)
    variants = parameter_variants(params, strategy.primary_params)
    total_trials = trials + len(variants) if trials is not None else None
    return {
        "parameters": params,
        **summarize_backtests(bars, baseline, stress, costs, total_trials),
        "registered_trials": trials,
        "total_trials": total_trials,
        "plateau": parameter_plateau(bars, strategy, costs, params, variants),
        "oos": out_of_sample(bars, signals, capital, costs, in_sample_fraction),
    }


def summarize_backtests(
    bars: pd.DataFrame, baseline: BacktestResult, stress: BacktestResult, costs: Costs, total_trials: int | None,
) -> dict:
    """Score an already executed segment without rerunning signals or parameter trials."""
    capital = yearly_capital(bars)
    returns = daily_returns(baseline, capital)
    annual = returns.groupby(returns.index.year).sum()
    years = elapsed_years(returns.index)
    max_dd, recovery, underwater = drawdown(returns)
    annual_return = float(returns.sum() / years)
    pnl = baseline.trades["net_pnl"]
    trade_count = len(pnl)
    losing_run = max_losing_run = 0
    for value in annual:
        losing_run = losing_run + 1 if value < 0 else 0
        max_losing_run = max(losing_run, max_losing_run)
    return {
        "annual_return": annual_return,
        "monthly_return": annual_return / 12,
        "max_drawdown": max_dd,
        "return_drawdown": annual_return / max_dd if max_dd else (math.inf if annual_return > 0 else 0.0),
        "pf": profit_factor(pnl),
        "stress_pf": profit_factor(stress.trades["net_pnl"]),
        "stress_net_usd": float(stress.daily_pnl.sum()),
        "sharpe": sharpe(returns),
        "dsr": deflated_sharpe(returns, total_trials),
        "recovery_days": recovery,
        "underwater_at_end": underwater,
        "round_trip_usd": 2 * costs.per_side,
        "mean_trade_usd": float(pnl.mean()) if trade_count else None,
        "trade_cost_multiple": float(pnl.mean()) / (2 * costs.per_side) if trade_count else None,
        "net_usd": float(baseline.daily_pnl.sum()),
        "trade_count": trade_count,
        "years_elapsed": years,
        "includes_2020_and_2022": {2020, 2022}.issubset(annual.index),
        "worst_year_return": float(annual.min()),
        "profitable_year_fraction": float((annual > 0).mean()),
        "consecutive_losing_years": max_losing_run,
        "without_best_year": float(annual.drop(annual.idxmax()).sum()),
        "annual": [
            {"year": int(year), "capital_usd": float(capital[year]), "return": float(value)}
            for year, value in annual.items()
        ],
        "trimmed": trim_winners(pnl),
    }
