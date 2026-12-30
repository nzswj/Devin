"""Screen four counter-trend stop configurations on sealed IS; certify at most one."""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.metrics import summarize_backtests, yearly_capital
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave13_three_engine_arbiter as wave13


WAVE = "wave22-ct-stop-tightening"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 415, 4, 419
IS_DSR = .90
BASELINE_IS_TRADES = 669
TRIALS = ((20, .65), (20, .75), (50, .65), (50, .75))
AXES = (*wave13.AXES, "daily_ema_period", "ct_stop_scale", "ct_be_r")
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave22_ct_stop_tightening_v12_scorecard.md"


def history():
    strategy = wave13.grid()[0].name
    return (
        *wave13.history(),
        dict(wave_id=wave13.WAVE, strategy=strategy, trials=10, notes="PR #39: sealed IS grid"),
        dict(wave_id=wave13.PLATEAU_WAVE, strategy=strategy, trials=12, notes="PR #39: Trial 01 IS plateau"),
        dict(wave_id="wave14-four-engine-arbiter", strategy="four_engine_arbiter_1m", trials=10,
             notes="Wave 14: sealed IS grid"),
        dict(wave_id="wave14-four-engine-arbiter-plateau", strategy="four_engine_arbiter_1m", trials=14,
             notes="Wave 14: Trial 09 IS plateau"),
        dict(wave_id="wave15-macro-trend-60m", strategy="macro_trend_60m", trials=10,
             notes="Wave 15: sealed IS grid"),
        dict(wave_id="wave16-mtf-5m-15m-60m-arbiter", strategy="mtf_5m_15m_60m_arbiter_1m", trials=10,
             notes="Wave 16: sealed IS grid"),
        dict(wave_id="wave17-mtf-4sleeve-arbiter", strategy="mtf_4sleeve_arbiter_1m", trials=8,
             notes="Wave 17: sealed IS grid"),
        dict(wave_id="wave17-mtf-4sleeve-arbiter-plateau", strategy="mtf_4sleeve_arbiter_1m", trials=4,
             notes="Wave 17: Trial 02 IS plateau"),
        dict(wave_id="wave18-gin-3engine-arbiter", strategy="gin_3engine_arbiter_1m", trials=8,
             notes="Wave 18: sealed IS grid"),
        dict(wave_id="wave19-pr39-audit-vol-gate", strategy=strategy, trials=4, notes="PR #45: sealed IS grid"),
        dict(wave_id="wave19-pr39-audit-vol-gate-plateau", strategy=strategy, trials=12,
             notes="PR #45: Trial 02 IS plateau"),
        dict(wave_id="wave20-symmetric-daily-ema-gate", strategy=strategy, trials=4, notes="PR #46: sealed IS grid"),
        dict(wave_id="wave21-pure-5m-3window-arbiter", strategy="pure_5m_3window_session_runner", trials=8,
             notes="Wave 21: sealed IS grid"),
    )


def register(ledger, configs):
    entries = history()
    expected = Counter()
    for entry in entries:
        expected[entry["wave_id"]] += entry["trials"]
    ledger.seed_if_empty(entries)
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE)
            or any(ledger.wave_trials(name) != count for name, count in expected.items())):
        raise ValueError(f"expected the intact M={PRIOR_M} ledger; Wave 22 must not be replayed")
    for trial, config in enumerate(configs, 1):
        notes = dict(phase="sealed IS grid", trial=trial, parameters=asdict(config))
        ledger.record_wave(WAVE, config.name, 1, json.dumps(notes, sort_keys=True), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 22 IS trial registrations do not reconcile")


def is_failures(metrics):
    failures = wave13.is_failures(metrics)
    if "dsr" not in failures and not metrics["dsr"] >= IS_DSR:
        failures.append("dsr")
    if metrics["total_trials"] is None or metrics["total_trials"] < LOCKED_M:
        if "trial_ledger" not in failures:
            failures.append("trial_ledger")
    return failures


def is_report(rows):
    limits = ["≥0.90" if key == "dsr" else limit for key, limit, _, _, _ in wave13.IS_BARS]
    lines = [
        "# Wave 22 — Counter-trend risk tightening, V1.2",
        "",
        f"Sealed IS sessions: {wave13.IS[0]}–{wave13.IS[1]}; release holdout: {wave13.OOS[0]}–{wave13.OOS[1]}. "
        f"Cumulative M: {PRIOR_M} → {LOCKED_M}, including four Wave 22 selection trials.",
        "History counts the 64 Wave 14–18 trials and the 28 Wave 19–21 trials after PR #39's audited M=323.",
        "",
        "PR #39 Trial 01, fixed 1 MNQ on the unified raw 1m Bar Magnifier, with 15m PR #15/17 and 5m "
        "PR #36 signals derived from 1m. Costs: $0.62 commission and one tick of slippage per side. "
        "Annual B and daily-equity Sharpe follow V1.2.",
        "",
        "Long below the prior session's roll-adjusted RTH EMA, or short above it: scale the initial stop and "
        "arm breakeven at +0.75 times tightened risk. Any update takes effect on the next minute. "
        "Equal or unavailable EMA leaves the stop unchanged. The policy blocks zero entries and preserves "
        "profit targets. Realized fill counts can change because exit timing and realized outcomes feed the "
        "unchanged single-slot and group loss-halt rules.",
        "",
        f"IS trade counts are shown against PR #39 Trial 01 ({BASELINE_IS_TRADES}). The twelve sealed screen "
        "bars follow PR #39 with the requested stricter IS DSR minimum. The ≥250-trade/≥5-year sample, "
        "plateau and OOS retention bars belong to full V1.2 certification.",
        "",
        "| Trial | EMA | Stop scale | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | "
        "Mean trade / cost | Trades | Profitable years | Consecutive losing years | Δ trades | IS verdict |",
        "|---:|---:|---:|" + "---:|" * len(wave13.IS_BARS) + "---:|:---|",
        "| Gate | — | — | " + " | ".join(limits) + " | — | — |",
    ]
    for trial, config, metrics, failures in rows:
        values = [wave13._number(metrics[key], fmt) for key, _, _, _, fmt in wave13.IS_BARS]
        verdict = "Fail: " + ", ".join(failures) if failures else "Pass"
        lines.append("| " + " | ".join([
            f"{trial:02d}", str(config.daily_ema_period), f"{config.ct_stop_scale:.2f}", *values,
            f"{metrics['trade_count'] - BASELINE_IS_TRADES:+d}", verdict,
        ]) + " |")
    return "\n".join(lines) + "\n"


def run(root, report, ledger):
    baseline = wave13.grid()[0]
    configs = tuple(replace(baseline, daily_ema_period=period, ct_stop_scale=scale, ct_be_r=.75)
                    for period, scale in TRIALS)
    if not len(set(configs)) == len(configs) == N_WAVE:
        raise ValueError("expected four distinct Wave 22 trials")
    minutes, rolls = wave13.wave12.load(root)
    wave13._check_dates(minutes, wave13.IS)
    register(ledger, configs)
    signals = baseline.prepare(minutes)
    capital = yearly_capital(minutes)
    costs = wave13.COSTS
    rows, locked = [], None
    for trial, config in enumerate(configs, 1):
        results = tuple(config.replay(minutes, signals, rolls, rate) for rate in (costs, costs.doubled()))
        metrics = summarize_backtests(minutes, *results, costs, LOCKED_M, capital=capital)
        failures = is_failures(metrics)
        rows.append((trial, config, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)

    text = is_report(rows)
    report.write_text(text, encoding="utf-8")
    if locked is None:
        text += (
            "\n**淘汰 — 0/4 passed IS. No Wave 22 OOS evaluation.** Plateau, combined Python hard gates, "
            f"family correlations, Tradeify 50K and QuantConnect were not evaluated. M remains {LOCKED_M}.\n"
        )
    else:
        text += wave13._certification(root, ledger, *locked, minutes, rolls, selection_m=LOCKED_M,
                                      wave_id=WAVE, plateau_wave=PLATEAU_WAVE, axes=AXES, check_is=is_failures)
    report.write_text(text, encoding="utf-8")
    print(text, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=wave13.DATA)
    parser.add_argument("--trial-ledger", type=Path, default=wave13.LEDGER.with_name("mnq_wave22_trial_ledger.json"))
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
