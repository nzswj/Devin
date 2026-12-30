"""Select the Wave 10 Track 1 IS center or run its gated single holdout."""

import argparse
from dataclasses import asdict, replace
from datetime import date
from fcntl import LOCK_EX, flock
import json
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.intraday import LocalFileProvider, aggregate_minutes, fetch_intraday
from mnq_factory.metrics import (
    daily_returns, deflated_sharpe, is_passes_redlines, parameter_variants, summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, evaluate
from mnq_factory.strategies.wave10_high_snr_arbiter import Wave10HighSnrArbiter
from mnq_factory.trial_ledger import TrialLedger


WAVE = "wave10_t1"
STRATEGY = "wave10_high_snr_arbiter"
IS = (date(2020, 1, 1), date(2023, 12, 31))
OOS = (date(2024, 1, 1), date(2026, 12, 31))
RELEASE_END = date(2026, 11, 26)
COSTS = Costs()
AXES = ("quality", "stop_atr")
CENTERS = (Wave10HighSnrArbiter(), Wave10HighSnrArbiter(quality=1.10, stop_atr=3., daily_loss_limit=2))
MAX_TRIALS = 20


def grid():
    for center_id, center in enumerate(CENTERS, 1):
        yield center_id, True, center
        axes = {key: getattr(center, key) for key in AXES}
        for variant in parameter_variants(axes, AXES):
            yield center_id, False, replace(center, **variant)


def load(root, period):
    provider = LocalFileProvider(root / "mnq_1m_2020_2026.csv.gz")
    return fetch_intraday(provider, period[0], min(period[1], RELEASE_END), "1m")


def simulate(strategy, bars, minutes, rolls, capital, history=None):
    return tuple(strategy.run(bars, rolls, costs, bars_1m=minutes, capital=capital, history=history)
                 for costs in (COSTS, COSTS.doubled()))


def is_gate(metrics):
    _, redlines = is_passes_redlines(metrics)
    targets = {"annual_return": metrics["annual_return"] >= .22,
               "max_drawdown": metrics["max_drawdown"] <= .20,
               "return_drawdown": metrics["return_drawdown"] >= 1.3,
               "pf": metrics["pf"] >= 1.60,
               "recovery_days": metrics["recovery_days"] <= 180}
    return {"passed": not redlines and all(targets.values()), "redline_failures": redlines,
            "target_failures": [key for key, passed in targets.items() if not passed]}


def ranking(row):
    gate, m = row["gate"], row["metrics"]
    return (gate["passed"], -len(gate["redline_failures"]), -len(gate["target_failures"]),
            m["return_drawdown"], m["pf"])


def trial_line(row):
    p, m = row["config"], row["metrics"]
    sharpe = "n/a" if m["sharpe"] is None else f"{m['sharpe']:.4f}"
    dsr = "n/a" if m["dsr"] is None else f"{m['dsr']:.6f}"
    return (f"| {row['trial']} | {row['center_id']}{'*' if row['center'] else ''} | {p['quality']:.3g} | "
            f"{p['stop_atr']:.3g} | {p['daily_loss_limit']} | {m['trade_count']} | {m['annual_return']:.4%} | "
            f"{m['max_drawdown']:.4%} | {m['return_drawdown']:.4f} | {m['pf']:.4f} | {m['stress_pf']:.4f} | "
            f"{sharpe} | {dsr} | {m['recovery_days']} |")


def select(minutes, rolls, work, ledger):
    configs = tuple(grid())
    if not 0 < len(configs) <= MAX_TRIALS or ledger.wave_trials(WAVE):
        raise ValueError("IS grid exceeds the cap or was already attempted on this ledger")
    bars = aggregate_minutes(minutes, "5m")
    capital = yearly_capital(minutes)
    trials = []
    with (work / "is-trials.jsonl").open("x") as log:
        for number, (center_id, center, strategy) in enumerate(configs, 1):
            config = asdict(strategy)
            ledger.record_wave(WAVE, STRATEGY, 1, json.dumps(config, sort_keys=True))
            baseline, stress = simulate(strategy, bars, minutes, rolls, capital)
            metrics = summarize_backtests(minutes, baseline, stress, COSTS, None, capital=capital)
            row = dict(trial=number, config=config, center_id=center_id, center=center, metrics=metrics)
            trials.append((row, daily_returns(baseline, capital)))

        cumulative = ledger.total_trials
        lines = ["| Trial | Center (* selectable) | Quality | ATR stop | Loss cap | Trades | Ann | DD | R/DD | "
                 "PF | 2× PF | Sharpe | DSR | Recovery d |",
                 "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for row, returns in trials:
            row["metrics"].update(total_trials=cumulative, dsr=deflated_sharpe(returns, cumulative))
            row["gate"] = is_gate(row["metrics"])
            print(json.dumps(row), file=log, flush=True)
            lines.append(trial_line(row))
        winner = max((row for row, _ in trials if row["center"]), key=ranking)
        decision = dict(winner=winner, n=len(trials), cumulative=cumulative)
        with (work / "locked-winner.json").open("x") as lock:
            json.dump(decision, lock, indent=2)
        lines.append(f"\nBest IS center: trial {winner['trial']}; N_wave={len(trials)}; cumulative M={cumulative}")
        lines.append(f"V1.2 IS gate: {json.dumps(winner['gate'])}")
        lines.append("Holdout authorized." if winner["gate"]["passed"] else "STOP — 2024–2026 OOS not evaluated.")
        report = "\n".join(lines) + "\n"
        (work / "is-report.md").write_text(report)
        print(report, end="")


def plateau(trials, winner):
    neighbors = []
    for row in trials:
        if not row["center"] and row["center_id"] == winner["center_id"]:
            p = row["config"]
            neighbors.append(dict(parameters=p, pf=row["metrics"]["pf"],
                                  changed=sum(p[key] != winner["config"][key] for key in AXES)))
    axial = [row["pf"] for row in neighbors if row["changed"] == 1]
    return dict(neighbor_count=len(neighbors), neighbors=neighbors,
                fraction_pf_130=sum(row["pf"] >= 1.30 for row in neighbors) / len(neighbors),
                fraction_pf_140=sum(row["pf"] >= 1.40 for row in neighbors) / len(neighbors),
                isolated=not any(pf >= 1.30 for pf in axial), no_axial_cliff=all(pf >= 1.30 for pf in axial))


def combine(before, after):
    return BacktestResult(pd.concat([before.trades, after.trades], ignore_index=True),
                          pd.concat([before.daily_pnl, after.daily_pnl]))


def segment(bars, metrics):
    return dict(metrics, start=bars.session.iloc[0].date().isoformat(),
                end=bars.session.iloc[-1].date().isoformat(), trades=metrics["trade_count"])


def holdout(root, rolls, work, ledger):
    locked = json.loads((work / "locked-winner.json").read_text())
    trials = [json.loads(line) for line in (work / "is-trials.jsonl").read_text().splitlines()]
    winner = locked["winner"]
    cumulative = ledger.total_trials
    if (len(trials) != locked["n"] or not 0 < locked["n"] <= MAX_TRIALS
            or ledger.wave_trials(WAVE) != locked["n"] or cumulative < locked["cumulative"]
            or winner != max((row for row in trials if row["center"]), key=ranking)):
        raise ValueError("cumulative ledger or IS trials do not match the freeze")
    if not is_gate(winner["metrics"])["passed"]:
        raise ValueError(f"OOS blocked by V1.2 IS gate: {is_gate(winner['metrics'])}")
    if (work / "oos-result.json").exists():
        raise ValueError("OOS was already attempted")

    before_minutes = load(root, IS)
    before_bars = aggregate_minutes(before_minutes, "5m")
    strategy = Wave10HighSnrArbiter(**winner["config"])
    before_capital = yearly_capital(before_minutes)
    before, before_stress = simulate(strategy, before_bars, before_minutes, rolls, before_capital)
    before_m = summarize_backtests(before_minutes, before, before_stress, COSTS, cumulative, capital=before_capital)
    if not is_gate(before_m)["passed"]:
        raise ValueError(f"OOS blocked after verifying the frozen IS results: {is_gate(before_m)}")

    with (work / "oos-result.json").open("x") as output:
        after_minutes = load(root, OOS)
        after_bars = aggregate_minutes(after_minutes, "5m")
        full_minutes = pd.concat([before_minutes, after_minutes])
        capital = yearly_capital(full_minutes)
        warmup = before_bars.loc[before_bars.session >= before_bars.session.iloc[-1] - pd.Timedelta(days=45)]
        after, after_stress = simulate(strategy, after_bars, after_minutes, rolls, capital, history=warmup)
        after_m = summarize_backtests(after_minutes, after, after_stress, COSTS, cumulative, capital=capital)
        full_m = summarize_backtests(full_minutes, combine(before, after), combine(before_stress, after_stress),
                                     COSTS, cumulative, capital=capital)
        full_m.update(parameters=winner["config"], registered_trials=cumulative, plateau=plateau(trials, winner),
                      oos=dict(in_sample=segment(before_bars, before_m), out_of_sample=segment(after_bars, after_m),
                               is_gate_passed=True, is_redline_failures=[],
                               pf_retention=after_m["pf"] / before_m["pf"],
                               return_retention=after_m["annual_return"] / before_m["annual_return"]))
        statuses, gates, verdict = evaluate(full_m)
        full_bars = pd.concat([before_bars, after_bars])
        card = Scorecard(STRATEGY, full_bars.session.iloc[0].date(), full_bars.session.iloc[-1].date(),
                         len(full_bars), full_bars.source.value_counts().to_dict(), COSTS, full_m, statuses, gates,
                         verdict, None, "5m", full_bars.session.nunique(),
                         sum(b.attrs["filtered_out_of_session"] for b in (before_bars, after_bars)),
                         sum(b.attrs["roll_jumps"] for b in (before_bars, after_bars)))
        json.dump(card.to_dict(), output, indent=2)
    report = card.format_markdown()
    (work / "scorecard.md").write_text(report)
    print(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("select", "holdout"))
    parser.add_argument("data", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--trial-ledger", type=Path, required=True, help="path to the shared cumulative trial ledger")
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    rolls = pd.read_csv(args.data / "mnq_roll_dates.csv", usecols=["ts"]).iloc[1:].ts
    rolls = tuple((pd.Timestamp(day) + pd.offsets.BDay(0)).date() for day in rolls)
    ledger = TrialLedger(args.trial_ledger)
    if args.phase == "select":
        ledger.seed_if_empty("through-wave9", "prior research", 225, "pre-Wave-10 cumulative baseline")
        with ledger.path.with_name(ledger.path.name + f".{WAVE}.lock").open("a+b") as lock:
            flock(lock, LOCK_EX)
            select(load(args.data, IS), tuple(day for day in rolls if day <= IS[1]), args.work, ledger)
    else:
        holdout(args.data, rolls, args.work, ledger)


if __name__ == "__main__":
    main()
