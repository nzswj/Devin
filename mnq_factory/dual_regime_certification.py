import argparse
from datetime import date
import json
import math
from pathlib import Path
from statistics import median

import pandas as pd

from .backtest import BacktestResult, Costs, backtest
from .dual_regime_research import (
    TRIAL_CAP, SimulatedTrial, _json, load_blackouts, load_is_bars, load_is_blackouts,
    load_rth_bars, simulate_trial, summarize_trial,
)
from .metrics import daily_returns, deflated_sharpe, elapsed_years, parameter_variants, profit_factor, yearly_capital
from .scorecard import Scorecard, evaluate
from .strategies.dual_regime_rth import ENGINES, DualRegimeRTHStrategy


FROZEN_TRIAL = 29
OOS_START = date(2024, 1, 1)
OOS_FIRST_SESSION = date(2024, 1, 2)
OOS_END = date(2026, 11, 26)
PLATEAU_AXES = ("max_risk_pct_b", "min_or_ratio", "breakout_stop_atr")


def _read_freeze(path: Path) -> tuple[dict, list[dict]]:
    rows = [item for line in path.read_text(encoding="utf-8").splitlines()
            if "trial" in (item := json.loads(line))]
    if [row["trial"] for row in rows] != list(range(1, TRIAL_CAP + 1)):
        raise ValueError("expected the completed 30-trial IS ledger")
    center = rows[FROZEN_TRIAL - 1]
    if center["parameters"] != {**rows[24]["parameters"], "max_risk_pct_b": 0.035}:
        raise ValueError("Trial 29 differs from the specified frozen parameters")
    if center["costs"] != rows[24]["costs"]:
        raise ValueError("Trial 29 differs from the specified frozen costs")
    return center, rows


def _is_plateau(bars, strategy, center, rows, costs, center_pf) -> dict:
    params = center["parameters"]
    variants = parameter_variants(params, PLATEAU_AXES)
    if len(variants) != 26:
        raise ValueError("expected the 26 distinct neighbors of the frozen center")
    known = [row["parameters"] for row in rows]
    if any(variant in known for variant in variants):
        raise ValueError("overlap with prior trials must be reconciled before evaluating the plateau")
    neighbors = []
    for offset, variant in enumerate(variants, 1):
        simulation = backtest(bars, strategy.generate_signals(bars, variant), costs)
        pf = profit_factor(simulation.trades["net_pnl"])
        changed = sum(params[key] != variant[key] for key in PLATEAU_AXES)
        neighbors.append({"trial": len(rows) + offset, "parameters": variant, "pf": pf, "changed": changed})
    return _plateau_summary(center_pf, neighbors)


def _plateau_summary(center_pf: float, neighbors: list[dict]) -> dict:
    pfs = [neighbor["pf"] for neighbor in neighbors]
    adjacent = [neighbor["pf"] for neighbor in neighbors if neighbor["changed"] == 1]
    all_pfs = [center_pf, *pfs]
    return {
        "center_pf": center_pf,
        "neighbor_count": len(pfs),
        "fraction_pf_130": sum(pf >= 1.30 for pf in pfs) / len(pfs),
        "fraction_pf_140": sum(pf >= 1.40 for pf in pfs) / len(pfs),
        "isolated": not any(pf >= 1.30 for pf in adjacent),
        "no_axial_cliff": bool(adjacent) and all(pf >= 1.30 for pf in adjacent),
        "grid_count": len(all_pfs),
        "grid_fraction_pf_130": sum(pf >= 1.30 for pf in all_pfs) / len(all_pfs),
        "grid_fraction_pf_140": sum(pf >= 1.40 for pf in all_pfs) / len(all_pfs),
        "min_pf": min(all_pfs), "median_pf": median(all_pfs), "max_pf": max(all_pfs),
        "neighbors": neighbors,
    }


def _audit_rolls(bars, calendar) -> int:
    by_day = bars.groupby("session")["symbol"]
    if by_day.nunique().ne(1).any():
        raise ValueError("intraday symbol switch in RTH; cannot certify roll treatment")
    symbols = by_day.first()
    switches = symbols[symbols.ne(symbols.shift())].index[1:]
    if any(not calendar.is_blackout(day) for day in switches):
        raise ValueError("RTH symbol switch not covered by the blackout calendar")
    return len(switches)


def _combine_runs(before: SimulatedTrial, after: SimulatedTrial) -> SimulatedTrial:
    def combine(first, second):
        return BacktestResult(
            pd.concat([first.trades, second.trades], ignore_index=True),
            pd.concat([first.daily_pnl, second.daily_pnl], verify_integrity=True),
        )
    return SimulatedTrial(
        combine(before.baseline, after.baseline),
        combine(before.stress, after.stress),
        {engine: {field: before.engine_breakdown[engine][field] + after.engine_breakdown[engine][field]
                  for field in ("trades", "net_usd")} for engine in ENGINES},
    )


def _holdout(is_summary: dict, oos_summary: dict, is_bars, oos_bars) -> dict:
    def sample(summary, bars):
        dates = bars["session"]
        return {
            "start": dates.iloc[0].date().isoformat(), "end": dates.iloc[-1].date().isoformat(),
            **{key: summary[key] for key in ("trades", "pf", "annual_return")},
        }
    return {
        "in_sample": sample(is_summary, is_bars),
        "out_of_sample": sample(oos_summary, oos_bars),
        "pf_retention": oos_summary["pf"] / is_summary["pf"],
        "return_retention": oos_summary["annual_return"] / is_summary["annual_return"],
    }


def _scorecard(bars, combined, combined_summary, params, costs, plateau, holdout) -> tuple[Scorecard, dict]:
    capital = yearly_capital(bars)
    returns = daily_returns(combined.baseline, capital)
    annual = returns.groupby(returns.index.year).sum()
    longest_losing_run = run = 0
    for value in annual:
        run = run + 1 if value < 0 else 0
        longest_losing_run = max(longest_losing_run, run)
    s = combined_summary
    metrics = {
        "parameters": params, "annual_return": s["annual_return"], "monthly_return": s["annual_return"] / 12,
        "max_drawdown": s["max_dd"], "return_drawdown": s["return_dd"],
        "pf": s["pf"], "stress_pf": s["stress_pf"], "stress_net_usd": s["stress_net_usd"],
        "sharpe": s["daily_sharpe"], "dsr": s["dsr"], "registered_trials": TRIAL_CAP,
        "total_trials": s["dsr_registered_trials"], "recovery_days": s["recovery_days"],
        "underwater_at_end": s["underwater_at_end"], "round_trip_usd": 2 * costs.per_side,
        "mean_trade_usd": s["mean_trade_net_usd"], "trade_cost_multiple": s["mean_trade_cost_multiple"],
        "net_usd": float(combined.baseline.daily_pnl.sum()), "trade_count": s["trades"],
        "years_elapsed": elapsed_years(returns.index), "includes_2020_and_2022": {2020, 2022}.issubset(annual.index),
        "worst_year_return": s["worst_year_return"], "profitable_year_fraction": s["profitable_year_fraction"],
        "consecutive_losing_years": longest_losing_run, "without_best_year": float(annual.drop(annual.idxmax()).sum()),
        "annual": [{"year": int(year), "capital_usd": float(capital[year]), "return": float(value)}
                   for year, value in annual.items()],
        "trimmed": s["trimmed_winners"], "plateau": plateau, "oos": holdout,
    }
    statuses, gates, verdict = evaluate(metrics)
    dsr30 = deflated_sharpe(returns, TRIAL_CAP)
    counterfactual_statuses, _, counterfactual_verdict = evaluate({**metrics, "total_trials": TRIAL_CAP, "dsr": dsr30})
    counterfactual = {"N": TRIAL_CAP, "dsr": dsr30, "dsr_status": counterfactual_statuses["dsr"],
                      "verdict": counterfactual_verdict, "certification": False}
    card = Scorecard(
        DualRegimeRTHStrategy.name, returns.index[0].date(), returns.index[-1].date(),
        len(bars), {"Databento MNQ": len(bars)}, costs, metrics, statuses, gates, verdict, None, "5m", len(returns),
    )
    return card, counterfactual


def _checkpoint(stream, payload: dict) -> None:
    stream.seek(0)
    json.dump(_json(payload), stream, indent=2, ensure_ascii=False, allow_nan=False)
    stream.write("\n")
    stream.truncate()
    stream.flush()


def certify(bars_path: Path, rolls_path: Path, ledger: Path, report_path: Path) -> None:
    center, prior_trials = _read_freeze(ledger)
    params, costs = center["parameters"], Costs(**center["costs"])
    report = {"phase": "frozen", "frozen_trial": FROZEN_TRIAL, "parameters": params, "costs": vars(costs)}
    with report_path.open("x", encoding="utf-8") as stream:
        _checkpoint(stream, report)
        is_bars = load_is_bars(bars_path)
        is_calendar = load_is_blackouts(rolls_path)
        is_strategy = DualRegimeRTHStrategy(is_calendar, costs)
        _audit_rolls(is_bars, is_calendar)
        is_run = simulate_trial(is_bars, is_strategy, params, costs)
        is_summary = summarize_trial(is_bars, is_run, params, costs)
        if (
            is_summary["trades"] != center["trades"]
            or not math.isclose(is_summary["pf"], center["pf"])
            or not math.isclose(is_summary["annual_return"], center["annual_return"])
        ):
            raise ValueError("frozen center did not reproduce IS ledger trades, PF and annual return")
        plateau = _is_plateau(is_bars, is_strategy, center, prior_trials, costs, is_summary["pf"])
        total = len(prior_trials) + plateau["neighbor_count"]
        report.update(phase="plateau_complete", plateau=plateau, registered_trials=total)
        _checkpoint(stream, report)
        if plateau["fraction_pf_130"] < 0.70 or plateau["isolated"]:
            report.update(phase="plateau_veto", verdict="淘汰")
            _checkpoint(stream, report)
            return
        report["phase"] = "oos_started"
        _checkpoint(stream, report)
        oos_bars = load_rth_bars(bars_path, OOS_START, OOS_END)
        if oos_bars.empty or oos_bars["session"].iloc[0].date() != OOS_FIRST_SESSION:
            raise ValueError(f"OOS data must start on the first expected session ({OOS_FIRST_SESSION})")
        if oos_bars["session"].iloc[-1].date() != OOS_END:
            raise ValueError("OOS data do not extend to the specified end date")
        calendar = load_blackouts(rolls_path, OOS_END)
        full_bars = pd.concat([is_bars, oos_bars], verify_integrity=True)
        switches = _audit_rolls(full_bars, calendar)
        oos_run = simulate_trial(oos_bars, DualRegimeRTHStrategy(calendar, costs), params, costs, warmup=is_bars)
        oos_summary = summarize_trial(oos_bars, oos_run, params, costs, total)
        holdout = _holdout(is_summary, oos_summary, is_bars, oos_bars)
        report.update(phase="oos_complete", holdout=holdout, oos=oos_summary, validated_roll_switches=switches)
        _checkpoint(stream, report)
        combined = _combine_runs(is_run, oos_run)
        combined_summary = summarize_trial(full_bars, combined, params, costs, total)
        card, counterfactual = _scorecard(full_bars, combined, combined_summary, params, costs, plateau, holdout)
        report.update(phase="complete", scorecard=card.to_dict(), scorecard_markdown=card.format_markdown(),
                      n30_sensitivity=counterfactual, verdict=card.verdict)
        _checkpoint(stream, report)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Certify frozen Track 3 Trial 29 once.")
    parser.add_argument("--bars", required=True, type=Path)
    parser.add_argument("--rolls", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    certify(args.bars, args.rolls, args.ledger, args.report)


if __name__ == "__main__":
    main()
