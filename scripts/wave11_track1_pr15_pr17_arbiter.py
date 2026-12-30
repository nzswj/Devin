"""Wave 11 Track 1: capped IS screening and a single locked holdout evaluation."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from datetime import date
from itertools import product
import json
import math
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.data import contract_switches, session_dates, validate_bars
from mnq_factory.intraday import LocalFileProvider, aggregate_minutes, fetch_intraday
from mnq_factory.metrics import (
    is_passes_redlines, parameter_variants, profit_factor, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, _json_value, evaluate
from mnq_factory.strategies import Pr15Pr17LowCorrArbiter1m
from mnq_factory.trial_ledger import TrialLedger


IS = (date(2020, 1, 1), date(2023, 12, 31))
OOS = (date(2024, 1, 1), date(2026, 11, 26))
DATA = Path("/home/ubuntu/data/mnq_databento")
LEDGER = DATA.parent / "mnq_trial_ledger.json"
WAVE = "wave11-track1"
MAX_TRIALS = 16
COSTS = Costs(commission_per_side=0.62, slippage_ticks_per_side=1)
PRIOR = (
    dict(wave_id="PR #15", strategy="PR #15", trials=120, notes="PR #33 cumulative baseline"),
    dict(wave_id="PR #17", strategy="PR #17", trials=105, notes="PR #33 cumulative baseline"),
    dict(wave_id="wave10-track1", strategy="5m high-SNR arbiter", trials=18, notes="PR #34 IS"),
    dict(wave_id="wave10-track2", strategy="opening_drive_ibs_mr", trials=12, notes="PR #35 IS"),
)
PRIOR_M = sum(entry["trials"] for entry in PRIOR)


def grid():
    # Test conflict priority, a tighter cap around PR #15's volatility cap,
    # and PR #17's frozen versus later stop lock; reserve eight plateau trials.
    for momentum_first, vol_max, momentum_stage_r in product(
        (False, True), (0.00450, 0.00360), (1.50, 1.80),
    ):
        yield Pr15Pr17LowCorrArbiter1m(
            momentum_first=momentum_first, vol_max=vol_max, momentum_stage_r=momentum_stage_r,
        )


def load(root, end):
    provider = LocalFileProvider(root / "mnq_1m_2020_2026.csv.gz", timezone="UTC")
    return fetch_intraday(provider, IS[0], end, "1m")


def load_rolls(root):
    dates = pd.read_csv(root / "mnq_roll_dates.csv", usecols=["ts"]).iloc[1:]["ts"]
    return tuple((pd.Timestamp(value) + pd.offsets.BDay(0)).date() for value in dates)


def _validate_is(minutes):
    validate_bars(minutes)
    sessions = session_dates(minutes)
    if minutes.empty or sessions[0].date() < IS[0] or sessions[-1].date() > IS[1]:
        raise ValueError("expected nonempty execution bars confined to 2020–2023 IS")


def is_gate(metrics):
    _, failures = is_passes_redlines(metrics)
    checks = {
        "annual_return": metrics["annual_return"] >= 0.22,
        "max_drawdown": metrics["max_drawdown"] <= 0.20,
        "return_drawdown": metrics["return_drawdown"] >= 1.3,
        "pf": metrics["pf"] >= 1.60,
        "stress_pf": metrics.get("stress_pf") is not None and metrics["stress_pf"] >= 1.35,
        "sharpe": metrics.get("sharpe") is not None and metrics["sharpe"] >= 1.0,
        "dsr": metrics.get("dsr") is not None and metrics["dsr"] >= 0.80,
        "recovery_days": metrics["recovery_days"] <= 180,
    }
    reasons = [f"redline:{name}" for name in failures]
    reasons.extend(f"promotion:{name}" for name, passed in checks.items() if not passed)
    return not reasons, reasons


def _neighbors(config):
    return parameter_variants(asdict(config), config.primary_params)


def _record(ledger, phase, config):
    ledger.record_wave(
        WAVE, config.name, 1, json.dumps({"phase": phase, "parameters": asdict(config)}, sort_keys=True),
        wave_limit=MAX_TRIALS,
    )


def _run_costs(config, minutes, signal_bars, orders, atr, rolls):
    return tuple(config.replay(minutes, signal_bars, orders, atr, rolls, costs)
                 for costs in (COSTS, COSTS.doubled()))


def _write_json(path, value):
    path.write_text(json.dumps(_json_value(value), indent=2, allow_nan=False, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def select(minutes, rolls, work, ledger):
    _validate_is(minutes)
    configs = tuple(grid())
    if not configs or len(set(configs)) != len(configs) or any(
        len(configs) + len(_neighbors(config)) > MAX_TRIALS for config in configs
    ):
        raise ValueError("expected a distinct grid with room for all plateau neighbors within 16 trials")
    if ledger.wave_trials(WAVE):
        raise ValueError("this IS wave has already started; do not repeat trials")
    ledger.seed_if_empty(PRIOR)
    opening_m = ledger.total_trials
    if opening_m < PRIOR_M:
        raise ValueError("reconcile the shared ledger with all 255 documented prior trials before running")

    trials = []
    signals = aggregate_minutes(minutes, "15m")
    capital = yearly_capital(minutes)
    for config in configs:
        _record(ledger, "IS selection", config)
        orders, atr = config.orders(signals)
        trials.append(_run_costs(config, minutes, signals, orders, atr, rolls))

    total = ledger.total_trials
    rows = []
    for config, (baseline, stress) in zip(configs, trials):
        metrics = summarize_backtests(minutes, baseline, stress, COSTS, total, capital=capital)
        passed, failures = is_gate(metrics)
        rows.append(dict(parameters=asdict(config), metrics=metrics, is_pass=passed, is_failures=failures))
    candidates = [index for index, row in enumerate(rows) if row["is_pass"]]
    winner = max(candidates, key=lambda i: (rows[i]["metrics"]["return_drawdown"], rows[i]["metrics"]["pf"]),
                 default=None)
    _write_json(work / "is-scorecard.json", dict(
        N_wave=ledger.wave_trials(WAVE), opening_M=opening_m, M=total, trials=rows,
        winner_trial=None if winner is None else winner + 1, oos_evaluated=False,
    ))
    print(f"IS passes: {len(candidates)}/{len(configs)}; N_wave={ledger.wave_trials(WAVE)}; M={opening_m}→{total}.")
    if winner is None:
        print("淘汰: IS gate failed. OOS not evaluated.")
        return None
    return configs[winner], trials[winner]


def plateau(config, minutes, rolls, ledger):
    _validate_is(minutes)
    signals = aggregate_minutes(minutes, "15m")
    base = asdict(config)
    results = []
    for params in _neighbors(config):
        variant = replace(config, **params)
        _record(ledger, "IS plateau", variant)
        orders, atr = variant.orders(signals)
        backtest = variant.replay(minutes, signals, orders, atr, rolls, COSTS)
        results.append(dict(parameters=params, pf=profit_factor(backtest.trades["net_pnl"]),
                            changed=sum(params[key] != base[key] for key in config.primary_params)))
    count = len(results)
    adjacent = [row["pf"] for row in results if row["changed"] == 1]
    return dict(
        neighbor_count=count, neighbors=results,
        fraction_pf_130=sum(row["pf"] >= 1.30 for row in results) / count,
        fraction_pf_140=sum(row["pf"] >= 1.40 for row in results) / count,
        isolated=not any(pf >= 1.30 for pf in adjacent),
        no_axial_cliff=bool(adjacent) and all(pf >= 1.30 for pf in adjacent),
    )


def _combine(is_result, oos_result):
    return BacktestResult(
        pd.concat([is_result.trades, oos_result.trades], ignore_index=True),
        pd.concat([is_result.daily_pnl, oos_result.daily_pnl]),
        is_result.trade_engines + oos_result.trade_engines,
    )


def _sample(metrics, result):
    dates = result.daily_pnl.index
    return dict(metrics, start=dates[0].date().isoformat(), end=dates[-1].date().isoformat(),
                trades=metrics["trade_count"])


def _retention(after, before):
    if math.isinf(before):
        return float(math.isinf(after))
    return after / before


def evaluate_holdout(config, is_results, minutes, rolls, work, ledger, root):
    _validate_is(minutes)
    is_capital = yearly_capital(minutes)
    is_metrics = summarize_backtests(minutes, *is_results, COSTS, ledger.total_trials, capital=is_capital)
    if not is_gate(is_metrics)[0]:
        raise ValueError("OOS requires a locked, passing IS candidate")
    registered = ledger.total_trials
    robustness = plateau(config, minutes, rolls, ledger)
    total = ledger.total_trials
    is_metrics = summarize_backtests(minutes, *is_results, COSTS, total, capital=is_capital)
    if not is_gate(is_metrics)[0]:
        print(f"淘汰: IS gate failed at final cumulative M={total}. OOS not evaluated.")
        _write_json(work / "final-is-scorecard.json", dict(
            metrics=is_metrics, plateau=robustness, M=total, N_wave=ledger.wave_trials(WAVE),
            is_failures=is_gate(is_metrics)[1], oos_evaluated=False,
        ))
        return

    with (work / "holdout-lock.json").open("x", encoding="utf-8") as lock:
        json.dump(dict(parameters=asdict(config), N_wave=ledger.wave_trials(WAVE), M=total), lock, indent=2)
    full = load(root, OOS[1])
    boundary = pd.Timestamp(OOS[0])
    holdout = full.loc[session_dates(full) >= boundary]
    signals = aggregate_minutes(full, "15m")
    orders, atr = config.orders(signals)
    holdout_signals = signals.loc[session_dates(signals) >= boundary]
    index = holdout_signals.index
    holdout_orders = {
        name: replace(order, entries=order.entries.loc[index], risk_points=order.risk_points.loc[index],
                      exits=None if order.exits is None else order.exits.loc[index],
                      exit_if_unprofitable=None if order.exit_if_unprofitable is None
                      else order.exit_if_unprofitable.loc[index])
        for name, order in orders.items()
    }
    oos_results = _run_costs(config, holdout, holdout_signals, holdout_orders, atr.loc[index], rolls)
    capital = yearly_capital(full)
    oos_metrics = summarize_backtests(holdout, *oos_results, COSTS, total, capital=capital)
    combined = tuple(_combine(before, after) for before, after in zip(is_results, oos_results))
    metrics = summarize_backtests(full, *combined, COSTS, total, capital=capital)
    metrics.update(parameters=asdict(config), registered_trials=registered, plateau=robustness, oos=dict(
        in_sample=_sample(is_metrics, is_results[0]), out_of_sample=_sample(oos_metrics, oos_results[0]),
        is_gate_passed=True,
        pf_retention=_retention(oos_metrics["pf"], is_metrics["pf"]),
        return_retention=_retention(oos_metrics["annual_return"], is_metrics["annual_return"]),
    ))
    statuses, gates, verdict = evaluate(metrics)
    sessions = session_dates(full)
    switches = contract_switches(full)
    card = Scorecard(config.name, sessions[0].date(), sessions[-1].date(), len(full),
                     full["source"].value_counts().to_dict(), COSTS, metrics, statuses, gates, verdict, None,
                     "1m", sessions.nunique(), full.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    _write_json(work / "scorecard.json", dict(
        card.to_dict(), N_wave=ledger.wave_trials(WAVE), M=total, oos_evaluated=True,
    ))
    (work / "scorecard.md").write_text(card.format_markdown(), encoding="utf-8")
    print(f"V1.2 verdict: {verdict}; scorecard: {work / 'scorecard.md'}")


def run(root, work, ledger):
    work.mkdir(parents=True, exist_ok=True)
    minutes, rolls = load(root, IS[1]), load_rolls(root)
    locked = select(minutes, rolls, work, ledger)
    if locked is not None:
        evaluate_holdout(*locked, minutes, rolls, work, ledger, root)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    args = parser.parse_args()
    run(args.data, args.work, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
