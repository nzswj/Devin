"""Screen the preregistered Wave 11 Track 2 grid; unlock OOS only on an IS pass."""

import argparse
from dataclasses import asdict, replace
from datetime import date, timedelta
from itertools import product
import json
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.data import session_dates
from mnq_factory.intraday import LocalFileProvider, fetch_intraday
from mnq_factory.metrics import is_passes_redlines, profit_factor, summarize_backtests, yearly_capital
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.opening_hour_eod_runner import OpeningHourEodRunnerStrategy
from mnq_factory.trial_ledger import TrialLedger


IS = (date(2020, 1, 2), date(2023, 12, 29))
OOS = (date(2024, 1, 1), date(2026, 12, 31))
DATA = Path("/home/ubuntu/data/mnq_databento")
LEDGER = DATA.parent / "mnq_trial_ledger.json"
WAVE = "wave11-track2"
STRATEGY = "opening_hour_eod_runner"
COSTS = Costs(commission_per_side=.62, slippage_ticks_per_side=1)
PRIOR = (
    dict(wave_id="PR #15", strategy="PR #15", trials=120, notes="Documented in PR #33"),
    dict(wave_id="PR #17", strategy="PR #17", trials=105, notes="Documented in PR #33"),
    dict(wave_id="wave10-track2", strategy="opening_drive_ibs_mr", trials=12, notes="Documented in PR #35"),
)
ENTRIES = ((15, .48), (15, .64), (20, .55), (30, .52))
RISKS = ((.80, 2.5), (1., 3.5), (1.25, 4.), (1.55, 5.))
AXES = ("or_minutes", "min_efficiency", "stop_atr_mult", "trail_atr_mult")
WAVE_LIMIT = 16


def grid():
    return tuple(
        OpeningHourEodRunnerStrategy(or_minutes=minutes, min_efficiency=efficiency,
                                     stop_atr_mult=stop, trail_atr_mult=trail)
        for (minutes, efficiency), (stop, trail) in product(ENTRIES, RISKS)
    )


def load(root, period):
    start, end = period
    return tuple(
        fetch_intraday(
            LocalFileProvider(root / f"mnq_{interval}_2020_2026.csv.gz", timeframe=interval),
            start, min(end, date.today() - timedelta(days=1)), interval,
        )
        for interval in ("1m", "5m")
    )


def is_gate(metrics):
    passed, failures = is_passes_redlines(metrics)
    checks = (
        ("annual_return", .22, True), ("max_drawdown", .20, False), ("return_drawdown", 1.3, True),
        ("pf", 1.60, True), ("recovery_days", 180, False), ("stress_pf", 1.35, True), ("sharpe", 1., True),
    )
    reasons = [f"redline:{key}" for key in failures]
    for key, limit, minimum in checks:
        value = metrics[key]
        if value is None or not (value >= limit if minimum else value <= limit):
            reasons.append(f"promotion:{key}")
    return passed and not reasons, reasons


def simulations(strategy, minutes, bars, rolls, *, history=None):
    combined = bars
    if history is not None:
        combined = pd.concat([history, bars])
        combined.attrs = dict(bars.attrs)
    orders, atr = strategy.orders(combined)
    if history is not None:
        orders = replace(orders, entries=orders.entries.loc[bars.index], risk_points=orders.risk_points.loc[bars.index])
        atr = atr.loc[bars.index]
    return tuple(strategy.replay(minutes, bars, rolls, costs, orders=orders, atr=atr)
                 for costs in (COSTS, COSTS.doubled()))


def trial_line(row):
    number, config, m, passed, _ = row
    sharpe = "n/a" if m["sharpe"] is None else f"{m['sharpe']:.3f}"
    dsr = "n/a" if m["dsr"] is None else f"{m['dsr']:.4f}"
    return (f"| {number:02d} | {config.or_minutes} | {config.min_efficiency:.2f} | "
            f"{config.stop_atr_mult:.2f} | {config.trail_atr_mult:.2f} | {m['annual_return']:.2%} | "
            f"{m['max_drawdown']:.2%} | {m['return_drawdown']:.3f} | {m['pf']:.3f} | {m['stress_pf']:.3f} | "
            f"{sharpe} | {dsr} | {m['recovery_days']} | {m['trade_count']} | {'PASS' if passed else 'FAIL'} |")


def axial_variants(config):
    for key in AXES:
        center = getattr(config, key)
        for factor in (.8, 1.2):
            value = center * factor
            if key == "or_minutes":
                value = 5 * round(value / 5)
            yield replace(config, **{key: value}), key


def plateau(config, minutes, bars, rolls, ledger, rows):
    tested = {row[1]: row[2]["pf"] for row in rows}
    neighbors = []
    for variant, axis in axial_variants(config):
        if variant not in tested:
            ledger.record_wave(f"{WAVE}-plateau", STRATEGY, 1, json.dumps(asdict(variant), sort_keys=True))
            result = variant.run(minutes, rolls, COSTS, bars_5m=bars)
            tested[variant] = profit_factor(result.trades["net_pnl"])
        neighbors.append(dict(parameters=asdict(variant), axis=axis, pf=tested[variant], changed=1))
    pfs = [neighbor["pf"] for neighbor in neighbors]
    return dict(neighbor_count=len(pfs), fraction_pf_130=sum(pf >= 1.3 for pf in pfs) / len(pfs),
                fraction_pf_140=sum(pf >= 1.4 for pf in pfs) / len(pfs),
                isolated=not any(pf >= 1.3 for pf in pfs), no_axial_cliff=all(pf >= 1.3 for pf in pfs),
                neighbors=neighbors)


def combine(before, after):
    return BacktestResult(pd.concat([before.trades, after.trades], ignore_index=True),
                          pd.concat([before.daily_pnl, after.daily_pnl]), before.trade_engines + after.trade_engines)


def segment(metrics, minutes):
    sessions = session_dates(minutes)
    return dict(metrics, start=sessions[0].date().isoformat(), end=sessions[-1].date().isoformat(),
                trades=metrics["trade_count"])


def validate_winner(config, before, minutes, bars, rolls, root, work, ledger, rows):
    with (work / "oos-result.json").open("x") as output:
        robustness = plateau(config, minutes, bars, rolls, ledger, rows)
        oos_minutes, oos_bars = load(root, OOS)
        full_minutes = pd.concat([minutes, oos_minutes])
        capital = yearly_capital(full_minutes)
        after = simulations(config, oos_minutes, oos_bars, rolls, history=bars)
        full = tuple(combine(is_result, oos_result) for is_result, oos_result in zip(before, after))
        m = ledger.total_trials
        before_m = summarize_backtests(minutes, *before, COSTS, m, capital=capital)
        after_m = summarize_backtests(oos_minutes, *after, COSTS, m, capital=capital)
        full_m = summarize_backtests(full_minutes, *full, COSTS, m, capital=capital)
        full_m.update(plateau=robustness, parameters=asdict(config), registered_trials=rows[0][2]["total_trials"], oos=dict(
            in_sample=segment(before_m, minutes), out_of_sample=segment(after_m, oos_minutes),
            is_gate_passed=True, is_redline_failures=[],
            pf_retention=after_m["pf"] / before_m["pf"],
            return_retention=after_m["annual_return"] / before_m["annual_return"],
        ))
        statuses, gates, verdict = evaluate(full_m)
        sessions = session_dates(full_minutes)
        card = Scorecard(
            STRATEGY, sessions[0].date(), sessions[-1].date(), len(bars) + len(oos_bars),
            pd.concat([bars["source"], oos_bars["source"]]).value_counts().to_dict(),
            COSTS, full_m, statuses, gates, verdict, None,
            timeframe="5m", sessions=sessions.nunique(),
        )
        json.dump(card.to_dict(), output, indent=2, allow_nan=False)
    markdown = card.format_markdown()
    (work / "scorecard.md").write_text(markdown, encoding="utf-8")
    print(markdown, flush=True)


def screen(root, work, ledger):
    configs = grid()
    if len(configs) != WAVE_LIMIT or len(set(configs)) != WAVE_LIMIT:
        raise ValueError("expected 16 distinct preregistered IS configurations")
    if ledger.wave_trials(WAVE):
        raise ValueError("this IS wave has already started; do not repeat trials")
    minutes, bars = load(root, IS)
    rolls = tuple((pd.Timestamp(value) + pd.offsets.BDay(0)).date()
                  for value in pd.read_csv(root / "mnq_roll_dates.csv", usecols=["ts"])["ts"].iloc[1:])
    sessions = session_dates(minutes)
    if (sessions[0].date(), sessions[-1].date()) != IS:
        raise ValueError("unexpected IS session coverage")
    capital = yearly_capital(minutes)
    work.mkdir(parents=True, exist_ok=True)
    pairs = []
    rows = []
    with (work / "is-trials.jsonl").open("x") as output:
        ledger.seed_if_empty(PRIOR)
        opening_m = ledger.total_trials
        if opening_m < sum(entry["trials"] for entry in PRIOR):
            raise ValueError("the shared ledger is missing prior trials")
        for number, config in enumerate(configs, 1):
            parameters = asdict(config)
            ledger.record_wave(WAVE, STRATEGY, 1, json.dumps(parameters, sort_keys=True), wave_limit=WAVE_LIMIT)
            print(f"IS trial {number:02d}/{WAVE_LIMIT}: {parameters}", flush=True)
            pairs.append(simulations(config, minutes, bars, rolls))
        cumulative = ledger.total_trials
        for number, (config, pair) in enumerate(zip(configs, pairs), 1):
            metrics = summarize_backtests(minutes, *pair, COSTS, cumulative, capital=capital)
            passed, failures = is_gate(metrics)
            rows.append((number, config, metrics, passed, failures))
            print(json.dumps(dict(trial=number, parameters=asdict(config), metrics=metrics,
                                  is_pass=passed, is_failures=failures)), file=output, flush=True)

    passing = [row for row in rows if row[3]]
    report = "\n".join([
        f"IS sessions: {sessions[0].date()} through {sessions[-1].date()}.",
        f"N_wave = {ledger.wave_trials(WAVE)}; cumulative M = {opening_m} → {cumulative}.",
        "",
        "| Trial | OR (m) | Eff min | Stop ATR | Trail ATR | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery (d) | Trades | IS gate |",
        "|" + " --- |" * 15,
        *(trial_line(row) for row in rows),
        "",
        f"IS passes: {len(passing)}/{len(rows)}."
        + (" 淘汰; 2024–2026 OOS and plateau not evaluated." if not passing else ""),
    ])
    (work / "is-table.md").write_text(report + "\n", encoding="utf-8")
    print(report, flush=True)
    if not passing:
        return
    number, winner, _, _, _ = max(passing, key=lambda row: (row[2]["return_drawdown"], row[2]["pf"], -row[0]))
    print(f"Locked IS winner: trial {number:02d}", flush=True)
    validate_winner(winner, pairs[number - 1], minutes, bars, rolls, root, work, ledger, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    args = parser.parse_args()
    screen(args.data, args.work, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
