"""Screen four symmetric daily EMA configurations on sealed IS; certify at most one."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.metrics import summarize_backtests, yearly_capital
from mnq_factory.strategies.three_engine_arbiter import ThreeEngineArbiter1m
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave13_three_engine_arbiter as wave13
from scripts import wave19_pr39_audit_vol_gate as wave19


WAVE = "wave20-symmetric-daily-ema-gate"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 339, 4, 343
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave20_symmetric_daily_ema_gate_scorecard.md"
TRIALS = ((20, None), (50, None), (20, .0175), (50, .0175))


def history():
    strategy = ThreeEngineArbiter1m.name
    return (
        *wave19.history(),
        dict(wave_id=wave19.WAVE, strategy=strategy, trials=4, notes="PR #45: four sealed Wave 19 IS trials"),
        dict(wave_id=wave19.PLATEAU_WAVE, strategy=strategy, trials=12, notes="PR #45: twelve Trial 02 IS neighbors"),
    )


def is_report(rows):
    text = [
        "# Wave 20 — Symmetric causal daily EMA alignment, V1.2",
        "",
        f"Sealed IS sessions: {wave13.IS[0]}–{wave13.IS[1]}; release holdout: {wave13.OOS[0]}–{wave13.OOS[1]}. "
        "Cumulative M: 339 → 343 before selection.",
        "",
        "The PR #39 arbiter fills one MNQ on raw 1m Bar Magnifier prices; PR #15/17 signal on 15m "
        "and PR #36 on 5m, both derived from 1m. Costs: $0.62 commission and one tick per side. "
        "Annual B and daily-equity Sharpe follow V1.2.",
        "",
        "The previous session's back-adjusted RTH close minus its EMA determines the eligible side. "
        "The calculation removes observed contract gaps on a fixed basis and lags the spread one session. "
        "Strictly positive allows longs; strictly negative allows shorts. Equality, missing prior RTH and "
        "EMA warm-up block both sides. Only new entries are gated. A stop cap skips entries exceeding 1.75% of B.",
        "",
        "The 12 sealed screen bars match PR #39 and PR #45. The full V1.2 ≥250-trade/≥5-year sample bar, "
        "plateau and OOS retention belong to certification; the four-year IS screen is not certification.",
        "",
        "| Trial | EMA | Stop cap | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | "
        "Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |",
        "|---:|---:|---:|" + "---:|" * len(wave13.IS_BARS) + ":---|",
        "| Gate | — | — | " + " | ".join(limit for _, limit, _, _, _ in wave13.IS_BARS) + " | — |",
    ]
    for trial, metrics, failures in rows:
        period, cap = TRIALS[trial - 1]
        values = [wave13._number(metrics[key], fmt) for key, _, _, _, fmt in wave13.IS_BARS]
        verdict = "Fail: " + ", ".join(failures) if failures else "Pass"
        text.append("| " + " | ".join([f"{trial:02d}", str(period), wave13._number(cap, ".2%"), *values, verdict]) + " |")
    return "\n".join(text) + "\n"


def run(root, report, ledger):
    ledger.seed_if_empty(history())
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(wave19.WAVE) != 4
            or ledger.wave_trials(wave19.PLATEAU_WAVE) != 12 or ledger.wave_trials(WAVE)
            or ledger.wave_trials(PLATEAU_WAVE)):
        raise ValueError("expected the intact M=339 ledger; Wave 20 must not be replayed")
    configs = tuple(ThreeEngineArbiter1m(long_require_uptrend=True, short_require_downtrend=True,
                                       daily_ema_period=period, max_stop_pct_of_b=cap) for period, cap in TRIALS)
    if len(set(configs)) != N_WAVE or len(configs) != N_WAVE:
        raise ValueError("expected four distinct Wave 20 trials")
    for trial, config in enumerate(configs, 1):
        notes = dict(phase="sealed IS grid", trial=trial, parameters=asdict(config))
        ledger.record_wave(WAVE, config.name, 1, json.dumps(notes, sort_keys=True), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 20 IS trial registrations do not reconcile")

    minutes, rolls = wave13.wave12.load(root)
    wave13._check_dates(minutes, wave13.IS)
    capital = yearly_capital(minutes)
    signals_by_period = {}
    rows, locked = [], None
    for trial, config in enumerate(configs, 1):
        period = config.daily_ema_period
        if period not in signals_by_period:
            signals_by_period[period] = config.prepare(minutes)
        costs = wave13.COSTS
        results = tuple(config.replay(minutes, signals_by_period[period], rolls, rate)
                        for rate in (costs, costs.doubled()))
        metrics = summarize_backtests(minutes, *results, costs, LOCKED_M, capital=capital)
        failures = wave13.is_failures(metrics)
        rows.append((trial, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)

    text = is_report(rows)
    report.write_text(text, encoding="utf-8")
    if locked is None:
        text += ("\n**淘汰 — 0/4 passed IS. No Wave 20 OOS evaluation.** Plateau, combined Python hard gates, "
                 "family correlations, Tradeify 50K and QuantConnect were not evaluated. M remains 343.\n")
    else:
        axes = (*wave13.AXES, "daily_ema_period")
        if locked[1].max_stop_pct_of_b is not None:
            axes = (*axes, "max_stop_pct_of_b")
        text += wave13._certification(root, ledger, *locked, minutes, rolls, selection_m=LOCKED_M,
                                      wave_id=WAVE, axes=axes, plateau_wave=PLATEAU_WAVE)
    report.write_text(text, encoding="utf-8")
    print(text, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=wave13.DATA)
    parser.add_argument("--trial-ledger", type=Path, default=wave13.LEDGER)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
