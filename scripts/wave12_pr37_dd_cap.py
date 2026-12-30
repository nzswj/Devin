"""Screen a fixed twelve-trial PR #37 drawdown grid on sealed 2020–2023 IS."""

from argparse import ArgumentParser
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time, timezone
from gzip import open as gzip_open
from io import BytesIO
from itertools import takewhile
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from mnq_factory.data import session_dates
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes, fetch_intraday
from mnq_factory.metrics import summarize_backtests, yearly_capital
from mnq_factory.scorecard import _json_value, evaluate
from mnq_factory.strategies import Pr15Pr17LowCorrArbiter1m
from mnq_factory.trial_ledger import TrialLedger

from scripts.wave11_track1_pr15_pr17_arbiter import COSTS, DATA, LEDGER, PRIOR, WAVE as PRIOR_WAVE


IS = (date(2020, 1, 2), date(2023, 12, 29))
WAVE = "wave12-pr37-dd-cap"
OPENING_M = 263
MAX_TRIALS = 12
BASELINE = Pr15Pr17LowCorrArbiter1m(momentum_first=True, vol_max=0.00450, momentum_stage_r=1.50)
HISTORY = (*PRIOR, dict(wave_id=PRIOR_WAVE, strategy=BASELINE.name, trials=8,
                       notes="PR #37: eight Wave 11 Track 1 IS trials; no plateau or OOS evaluated"))


def grid():
    for cap in (0.030, 0.025, 0.020):
        yield replace(BASELINE, max_stop_pct_of_b=cap)
    for pullback in (1.55, 1.25):
        for cap in (None, 0.025, 0.020):
            yield replace(BASELINE, pullback_stop_atr=pullback, max_stop_pct_of_b=cap)
    yield replace(BASELINE, max_stop_pct_of_b=0.025, momentum_stage_r=1.80)
    yield replace(BASELINE, breakout_stop_atr=2.50, pullback_stop_atr=1.55, momentum_stop_atr=0.12)
    yield replace(BASELINE, max_stop_pct_of_b=0.025, vol_max=0.0038)


@dataclass(frozen=True)
class _ISFileProvider:
    path: Path
    timeframe = "1m"
    timezone = "UTC"

    def load(self, start, end):
        if (start, end) != IS:
            raise ValueError("Wave 12 loader accepts only the fixed IS dates")
        # This release is sorted by fixed-width UTC timestamp. Stop before parsing the holdout.
        cutoff = datetime.combine(end, time(17), ZoneInfo(EXCHANGE_TZ)).astimezone(timezone.utc)
        boundary = cutoff.strftime("%Y-%m-%d %H:%M:%S").encode("ascii")
        with gzip_open(self.path, "rb") as source:
            header = next(source)
            if not header.startswith(b"ts,"):
                raise ValueError("expected the Databento release's UTC ts column first")
            payload = header + b"".join(takewhile(lambda row: row[:19] < boundary, source))
        return pd.read_csv(BytesIO(payload)).assign(source="local OHLCV")


def load(root):
    minutes = fetch_intraday(_ISFileProvider(root / "mnq_1m_2020_2026.csv.gz"), *IS, "1m")
    with (root / "mnq_roll_dates.csv").open(encoding="utf-8") as source:
        next(source)
        next(source)  # The first contract is already active; it isn't a roll.
        rolls = tuple((pd.Timestamp(row.split(",", 1)[0]) + pd.offsets.BDay(0)).date()
                      for row in takewhile(lambda row: row[:10] <= IS[1].isoformat(), source))
    return minutes, rolls


def is_screen(metrics):
    states, gates, _ = evaluate(dict(
        metrics,
        plateau=dict(fraction_pf_130=None, fraction_pf_140=None, isolated=False),
        oos=dict(out_of_sample=None, pf_retention=None, return_retention=None),
    ))
    # Full-history sample length, holdout, plateau and QC aren't proven by this four-year screen.
    failures = [name for name, state in states.items() if name not in {"sample", "plateau", "oos"}
                and state not in {"pass", "champion"}]
    if metrics["trade_count"] < 250 or metrics["years_elapsed"] < 3 or not metrics["includes_2020_and_2022"]:
        failures.append("IS sample")
    failures.extend(name for name, state in gates.items() if name not in {
        "4_qc_reproduction", "6_parameter_plateau",
    } and state != "pass")
    return failures


def meets_wave_target(m):
    return (m["max_drawdown"] <= 0.18 and m["recovery_days"] <= 120 and m["pf"] >= 1.80
            and m["sharpe"] is not None and m["sharpe"] >= 1.8 and m["dsr"] is not None and m["dsr"] >= 0.95)


def _number(value, fmt):
    return "—" if value is None else format(value, fmt)


def markdown(rows, total):
    table = [
        "# Wave 12 — PR #37 IS drawdown screen",
        "",
        f"IS: {IS[0]}–{IS[1]}. OOS not evaluated. N_wave={len(rows)}; cumulative M={OPENING_M}→{total}.",
        "IS screen requires all measurable V1.2 single-strategy bars and hard vetoes; the ≥5-year sample, "
        "plateau, OOS and QC remain unverified. Wave targets additionally require DD ≤18%, recovery ≤120d, "
        "PF ≥1.80, daily Sharpe ≥1.8 and DSR ≥0.95.",
        "",
        "| Trial | Cap % B | Pullback ATR | Breakout ATR | Momentum ATR | Mom. Stage | Vol. cap | Ann % | "
        "Max DD % | R/DD | PF | 2× PF | Daily Sharpe | DSR(M) | Recovery d | Trades | Worst Year % | "
        "Profitable Years | V1.2 IS screen | Wave target |",
        "|---:" + "|---:" * 17 + "|:---|:---|",
    ]
    for row in rows:
        p, m = row["parameters"], row["metrics"]
        values = [str(row["trial"]), _number(p["max_stop_pct_of_b"], ".1%"),
                  f'{p["pullback_stop_atr"]:.2f}', f'{p["breakout_stop_atr"]:.2f}',
                  f'{p["momentum_stop_atr"]:.2f}', f'{p["momentum_stage_r"]:.2f}', f'{p["vol_max"]:.3%}',
                  f'{m["annual_return"]:.2%}', f'{m["max_drawdown"]:.2%}', f'{m["return_drawdown"]:.2f}',
                  f'{m["pf"]:.3f}', f'{m["stress_pf"]:.3f}', _number(m["sharpe"], ".3f"), _number(m["dsr"], ".4f"),
                  str(m["recovery_days"]), str(m["trade_count"]), f'{m["worst_year_return"]:.2%}',
                  f'{sum(year["return"] > 0 for year in m["annual"])}/{len(m["annual"])}',
                  "Pass" if not row["is_failures"] else f'Fail ({", ".join(row["is_failures"])})',
                  "Pass" if row["wave_target"] else "Fail"]
        table.append("| " + " | ".join(values) + " |")
    return "\n".join(table) + "\n"


def run(root, work, ledger):
    configs = tuple(grid())
    if not 0 < len(set(configs)) == len(configs) <= MAX_TRIALS:
        raise ValueError("expected a distinct grid of at most 12 trials")
    ledger.seed_if_empty(HISTORY)
    if ledger.wave_trials(WAVE) or ledger.total_trials != OPENING_M:
        raise ValueError("Wave 12 requires the original M=263 ledger and must not be repeated")
    minutes, rolls = load(root)
    sessions = session_dates(minutes)
    if len(sessions) == 0 or (sessions.min().date(), sessions.max().date()) != IS:
        raise ValueError("expected execution bars covering only the full fixed IS date range")
    signals = aggregate_minutes(minutes, "15m")
    capital = yearly_capital(minutes)
    for trial, config in enumerate(configs, start=1):
        ledger.record_wave(WAVE, config.name, 1, json.dumps({
            "phase": "IS grid", "trial": trial, "parameters": asdict(config),
        }, sort_keys=True), wave_limit=MAX_TRIALS)
    _evaluate_registered(configs, minutes, signals, capital, rolls, work, ledger.total_trials)


def _evaluate_registered(configs, minutes, signals, capital, rolls, work, total):
    rows = []
    for trial, config in enumerate(configs, start=1):
        orders, atr = config.orders(signals)
        baseline = config.replay(minutes, signals, orders, atr, rolls, COSTS)
        stress = config.replay(minutes, signals, orders, atr, rolls, COSTS.doubled())
        metrics = summarize_backtests(minutes, baseline, stress, COSTS, total, capital=capital)
        rows.append(dict(trial=trial, parameters=asdict(config), metrics=metrics,
                         is_failures=is_screen(metrics), wave_target=meets_wave_target(metrics)))
        print(f"Completed IS trial {trial}/{len(configs)}", flush=True)
    work.mkdir(parents=True, exist_ok=True)
    report = dict(N_wave=len(rows), opening_M=OPENING_M, M=total, oos_evaluated=False, trials=rows)
    (work / "is-scorecard.json").write_text(json.dumps(_json_value(report), indent=2, allow_nan=False) + "\n",
                                            encoding="utf-8")
    table = markdown(rows, total)
    (work / "is-scorecard.md").write_text(table, encoding="utf-8")
    print(table, end="")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    args = parser.parse_args()
    run(args.data, args.work, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
