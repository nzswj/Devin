import argparse
from datetime import date
from itertools import product
import json
import math
from pathlib import Path

import pandas as pd

from .backtest import Costs, backtest
from .databento_loader import load_databento_rth
from .metrics import (
    daily_returns, deflated_sharpe, drawdown, elapsed_years, parameter_variants, profit_factor,
    sharpe, trim_winners, yearly_capital,
)
from .strategies.pure_gi_opening import PureGIOpeningStrategy


IS_START = date(2020, 1, 1)
IS_END = date(2023, 12, 31)
MINIMUMS = {
    "annual_return": 0.22, "calmar": 1.30, "pf": 1.60, "stress_pf": 1.35,
    "sharpe": 1.0, "trades": 140, "trimmed_pf": 1.10,
}
MAXIMUMS = {"max_dd": 0.18, "recovery_days": 150}


def discovery_grid() -> list[dict]:
    return [
        {
            **PureGIOpeningStrategy.default_params,
            "gap_short": gap_short, "gap_min": gap_min,
            "ibs_short": ibs_short, "ibs_threshold": ibs_limit,
            "stop_atr": stop_atr, "breakeven_r": breakeven_r, "trail_r": trail_r,
        }
        for (gap_short, gap_min), (ibs_short, ibs_limit), (stop_atr, breakeven_r, trail_r) in product(
            ((0, 0.20), (1, 0.30)), ((0, 0.22), (1, 0.15)), ((0.10, 1.0, 1.0), (0.15, 0.8, 0.75)),
        )
    ]


def wide_stop_grid() -> list[dict]:
    return [
        {
            **PureGIOpeningStrategy.default_params,
            "gap_min": 0.25, "gap_max": 1.00, "ibs_threshold": 0.25,
            "gap_short": gap_short, "gap_continuation": continuation,
            "stop_atr": stop_atr, "breakeven_r": 1.0, "trail_r": 0.75, "trail_activate_r": 1.5,
        }
        for gap_short, continuation, stop_atr in ((0, 0, 0.50), (0, 0, 0.80), (1, 0, 0.60), (0, 1, 0.60))
    ]


def _trial(
    bars: pd.DataFrame, strategy: PureGIOpeningStrategy, capital: pd.Series, costs: Costs,
    params: dict, number: int, phase: str,
) -> tuple[dict, pd.Series]:
    signals = strategy.generate_signals(bars, params)
    base = backtest(bars, signals, costs)
    stress = backtest(bars, signals, costs.doubled())
    returns = daily_returns(base, capital)
    annual_return = float(returns.sum() / elapsed_years(returns.index))
    dd, recovery, _ = drawdown(returns)
    trimmed = trim_winners(base.trades["net_pnl"])
    metrics = {
        "annual_return": annual_return, "max_dd": dd, "recovery_days": recovery,
        "calmar": annual_return / dd if dd else (math.inf if annual_return > 0 else 0.0),
        "pf": profit_factor(base.trades["net_pnl"]), "stress_pf": profit_factor(stress.trades["net_pnl"]),
        "stress_net_usd": float(stress.daily_pnl.sum()), "sharpe": sharpe(returns),
        "trades": len(base.trades), "trimmed_pf": trimmed["pf"], "trimmed_net_usd": trimmed["net_usd"],
    }
    failed = [
        name for name, limit in MINIMUMS.items()
        if metrics[name] is None or metrics[name] < limit
    ] + [name for name, limit in MAXIMUMS.items() if metrics[name] > limit]
    if metrics["stress_net_usd"] <= 0:
        failed.append("stress_net_usd")
    if metrics["trimmed_net_usd"] <= 0:
        failed.append("trimmed_net_usd")
    return {
        "trial": number, "phase": phase, "parameters": params,
        "metrics": metrics, "failed_is_checks": failed,
    }, returns


def _ledger_scope(bars: pd.DataFrame, costs: Costs) -> dict:
    return {
        "is_start": IS_START.isoformat(), "is_end": IS_END.isoformat(),
        "sessions": bars["session"].nunique(), "bars": len(bars),
        "costs": {
            "commission_per_side": costs.commission_per_side,
            "slippage_ticks_per_side": costs.slippage_ticks_per_side,
        },
    }


def calibrate(data_dir: Path, costs: Costs = Costs()) -> dict:
    bars, calendar = load_databento_rth(data_dir, IS_START, IS_END)
    strategy = PureGIOpeningStrategy(calendar, costs)
    capital = yearly_capital(bars)
    discovery = [
        _trial(bars, strategy, capital, costs, params, number, "discovery")
        for number, params in enumerate(discovery_grid(), 1)
    ]
    anchor, anchor_returns = max(discovery, key=lambda item: (
        -len(item[0]["failed_is_checks"]), item[0]["metrics"]["calmar"], item[0]["metrics"]["pf"],
    ))
    center = anchor["parameters"]
    neighbors = [
        _trial(bars, strategy, capital, costs, params, number, "plateau")[0]
        for number, params in enumerate(parameter_variants(center, strategy.primary_params), len(discovery) + 1)
    ]
    registry = [row for row, _ in discovery] + neighbors
    axial = [
        row for row in neighbors
        if sum(row["parameters"][key] != center[key] for key in strategy.primary_params) == 1
    ]
    passing = sum(row["metrics"]["pf"] >= 1.30 for row in neighbors)
    isolated = not any(row["metrics"]["pf"] >= 1.30 for row in axial)
    plateau = {
        "neighbors": len(neighbors), "passing_pf_130": passing,
        "fraction_pf_130": passing / len(neighbors), "isolated": isolated,
        "no_axial_cliff": all(row["metrics"]["pf"] >= 1.30 for row in axial),
        "pass": passing / len(neighbors) >= 0.70 and not isolated,
    }
    return {
        **_ledger_scope(bars, costs), "N": len(registry), "anchor_dsr_n": len(registry),
        "anchor_trial": anchor["trial"], "anchor_dsr": deflated_sharpe(anchor_returns, len(registry)),
        "yearly_capital_usd": capital.to_dict(), "plateau": plateau, "trials": registry,
    }


def append_wide_stops(data_dir: Path, report: dict, costs: Costs = Costs()) -> dict:
    registry = report["trials"]
    if report["N"] != 16 or [row["trial"] for row in registry] != list(range(1, 17)):
        raise ValueError("wide-stop append requires the original trials 1–16")
    bars, calendar = load_databento_rth(data_dir, IS_START, IS_END)
    scope = _ledger_scope(bars, costs)
    capital = yearly_capital(bars)
    registered_capital = {str(year): amount for year, amount in report.get("yearly_capital_usd", {}).items()}
    if (
        any(report.get(key) != value for key, value in scope.items())
        or registered_capital != {str(year): amount for year, amount in capital.items()}
    ):
        raise ValueError("wide-stop append requires the original IS sample and costs")
    strategy = PureGIOpeningStrategy(calendar, costs)
    added = [
        _trial(bars, strategy, capital, costs, params, number, "wide_stop")[0]
        for number, params in enumerate(wide_stop_grid(), 17)
    ]
    return {**report, "anchor_dsr_n": 16, "N": len(registry) + len(added), "trials": registry + added}


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate pure opening G+I on 2020–2023 only.")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commission", type=float, default=Costs.commission_per_side)
    parser.add_argument("--append-wide-stops", action="store_true", help="append trials 17–20 to the output ledger")
    args = parser.parse_args()
    costs = Costs(commission_per_side=args.commission)
    if args.append_wide_stops:
        report = append_wide_stops(args.data_dir, json.loads(args.output.read_text(encoding="utf-8")), costs)
    else:
        report = calibrate(args.data_dir, costs)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
