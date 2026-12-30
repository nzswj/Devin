"""Run the predeclared Wave 10 Track 2 grid on 2020–2023 IS only."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date
from itertools import product
import json
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import Costs
from mnq_factory.data import session_dates, validate_bars
from mnq_factory.intraday import LocalFileProvider, fetch_intraday
from mnq_factory.metrics import is_passes_redlines, summarize_backtests, yearly_capital
from mnq_factory.strategies.opening_drive_ibs_mr import IBS_MR, OPENING_DRIVE, OpeningDriveIbsMr
from mnq_factory.trial_ledger import TrialLedger


IS = (date(2020, 1, 1), date(2023, 12, 31))
DATA = Path("/home/ubuntu/data/mnq_databento")
LEDGER = DATA.parent / "mnq_trial_ledger.json"
WAVE = "wave10-track2"
STRATEGY = "opening_drive_ibs_mr"
COSTS = Costs(commission_per_side=0.62, slippage_ticks_per_side=1)
PRIOR = (
    dict(wave_id="PR #15", strategy="PR #15", trials=120, notes="Prior trials documented in PR #33"),
    dict(wave_id="PR #17", strategy="PR #17", trials=105, notes="Prior trials documented in PR #33"),
)

DRIVES = (
    ("standard", {}),
    ("fast-selective", dict(drive_bars=1, eff_min=.78, drive_min_atr=1.75, trend_ema=30,
                            drive_stop_atr=1.25, drive_reward_r=2.25)),
    ("confirmed", dict(drive_bars=3, eff_min=.68, drive_min_atr=1.9, trend_ema=10,
                       drive_stop_atr=1.75, drive_reward_r=3.0)),
)
REVERSIONS = (
    ("standard", {}),
    ("selective", dict(stretch_atr=1.85, ibs_thresh=.15, max_session_eff=.45,
                       max_session_range_atr=.70, max_gap_atr=.35, mr_reward_r=.8)),
    ("broader", dict(stretch_atr=1.25, ibs_thresh=.24, max_session_eff=.60,
                     max_session_range_atr=1.0, max_gap_atr=.55, mr_stop_atr=1.25, mr_reward_r=1.1)),
    ("quick", dict(stretch_atr=1.5, ibs_thresh=.20, max_session_range_atr=.90,
                   mr_stop_atr=.85, mr_reward_r=.75)),
)


def grid():
    for (drive, od), (reversion, mr) in product(DRIVES, REVERSIONS):
        yield drive, reversion, OpeningDriveIbsMr(**od, **mr)


def load(root: Path):
    raw = fetch_intraday(LocalFileProvider(root / "mnq_1m_2020_2026.csv.gz"), *IS, "1m")
    dates = pd.read_csv(root / "mnq_roll_dates.csv", usecols=["ts"]).iloc[1:]["ts"]
    rolls = tuple((pd.Timestamp(value) + pd.offsets.BDay(0)).date() for value in dates)
    return raw, tuple(day for day in rolls if IS[0] <= day <= IS[1])


def is_gate(metrics: dict) -> tuple[bool, list[str]]:
    redline_pass, redlines = is_passes_redlines(metrics)
    thresholds = {
        "annual_return": metrics["annual_return"] >= .22,
        "max_drawdown": metrics["max_drawdown"] <= .20,
        "return_drawdown": metrics["return_drawdown"] >= 1.3,
        "pf": metrics["pf"] >= 1.60,
        "recovery_days": metrics["recovery_days"] <= 180,
    }
    failures = [f"redline:{name}" for name in redlines]
    failures.extend(f"promotion:{key}" for key, passed in thresholds.items() if not passed)
    return redline_pass and all(thresholds.values()), failures


def _number(value, fmt):
    return "n/a" if value is None else format(value, fmt)


def trial_line(row):
    m, p = row["metrics"], row["parameters"]
    drive = (f"{p['drive_bars'] * 5}/{p['eff_min']:.2f}/{p['drive_min_atr']:.2f}/{p['trend_ema']}/"
             f"{p['drive_stop_atr']:.2f}/{p['drive_reward_r']:.2f}")
    mr = (f"{p['stretch_atr']:.2f}/{p['ibs_thresh']:.2f}/{p['max_session_eff']:.2f}/"
          f"{p['max_session_range_atr']:.2f}/{p['max_gap_atr']:.2f}/"
          f"{p['mr_stop_atr']:.2f}/{p['mr_reward_r']:.2f}")
    return (
        f"| {row['trial']:02d} | {drive} | {mr} | {m['annual_return']:.2%} | {m['max_drawdown']:.2%} | "
        f"{m['return_drawdown']:.3f} | {m['pf']:.3f} | {m['stress_pf']:.3f} | "
        f"{_number(m['sharpe'], '.3f')} | {_number(m['dsr'], '.4f')} | {m['recovery_days']} | "
        f"{m['trade_count']} | {row['e1_trades']} / {row['e2_trades']} | "
        f"{'PASS' if row['is_pass'] else 'FAIL'} |"
    )


def select(minutes, rolls, work: Path, ledger: TrialLedger):
    validate_bars(minutes)
    sessions = session_dates(minutes)
    if sessions[0].date() < IS[0] or sessions[-1].date() > IS[1]:
        raise ValueError("expected nonempty minutes confined to 2020–2023 IS")
    configs = tuple(grid())
    if not 12 <= len(configs) <= 16 or len({config for _, _, config in configs}) != len(configs):
        raise ValueError("expected 12–16 distinct preregistered configurations")
    if ledger.wave_trials(WAVE):
        raise ValueError("this IS wave has already started; do not repeat trials")
    capital = yearly_capital(minutes)
    work.mkdir(parents=True, exist_ok=True)
    results = []
    with (work / "is-trials.jsonl").open("x") as output:
        ledger.seed_if_empty(PRIOR)
        opening_m = ledger.total_trials
        if opening_m < sum(entry["trials"] for entry in PRIOR):
            raise ValueError("the shared ledger is missing the prior cumulative trial baseline")
        for trial, (drive, reversion, strategy) in enumerate(configs, 1):
            row = dict(trial=trial, drive=drive, reversion=reversion, parameters=asdict(strategy))
            ledger.record_wave(WAVE, STRATEGY, 1, json.dumps(row, sort_keys=True), wave_limit=20)
            baseline = strategy.run(minutes, rolls, COSTS, capital=capital)
            stress = strategy.run(minutes, rolls, COSTS.doubled(), capital=capital)
            results.append((row, baseline, stress))

        cumulative = ledger.total_trials
        rows = []
        for row, baseline, stress in results:
            metrics = summarize_backtests(minutes, baseline, stress, COSTS, cumulative, capital=capital)
            engines = Counter(baseline.trade_engines)
            if engines[OPENING_DRIVE] + engines[IBS_MR] != metrics["trade_count"]:
                raise RuntimeError("each actual trade must have an engine owner")
            passed, failures = is_gate(metrics)
            row.update(metrics=metrics, e1_trades=engines[OPENING_DRIVE], e2_trades=engines[IBS_MR],
                       is_pass=passed, is_failures=failures)
            print(json.dumps(row), file=output, flush=True)
            rows.append(row)

    report = "\n".join([
        f"IS sessions: {sessions[0].date()} through {sessions[-1].date()}; OOS not evaluated.",
        f"N_wave = {ledger.wave_trials(WAVE)}; ledger M = {opening_m} → {cumulative}.",
        "",
        "E1: drive minutes / efficiency / min range ATR / daily EMA / stop ATR / target R.",
        "E2: VWAP stretch ATR / IBS / max session efficiency / max range daily ATR / max gap daily ATR / stop ATR / target R.",
        "",
        "| Trial | E1 params | E2 params | Ann% | MaxDD% | R/DD | PF | 2x PF | Daily Sharpe | DSR(M) | Recovery(d) | Trades | E1 / E2 | IS_Pass |",
        "|" + " --- |" * 14,
        *(trial_line(row) for row in rows),
        "",
        f"IS passes: {sum(row['is_pass'] for row in rows)} / {len(rows)}.",
    ])
    (work / "is-table.md").write_text(report + "\n", encoding="utf-8")
    print(report, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    args = parser.parse_args()
    minutes, rolls = load(args.data)
    select(minutes, rolls, args.work, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
