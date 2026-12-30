"""Reproduce Wave 4 Track 2 using the two Databento release assets."""

import argparse
from hashlib import sha256
from pathlib import Path

import pandas as pd

from .backtest import BacktestResult, Costs
from .metrics import holdout_retention, ledger_metrics, parameter_variants, summarize_plateau, yearly_capital
from .scorecard import METRIC_LABELS, Scorecard, evaluate
from .strategies.structural_rth_30m import END, PRIMARY, START, resample_rth, roll_blackouts, simulate


OOS_START = "2024-01-01"
CENTER = {"breakout_atr": 0.10, "deviation_atr": 1.25}
COSTS = Costs()


def load_period(path: Path, start: str, end: str) -> pd.DataFrame:
    # Use the release's ISO UTC timestamps to slice before parsing bar data.
    first, last = (
        str(pd.Timestamp(day, tz="America/New_York").tz_convert("UTC")) for day in (start, end)
    )
    blocks = [
        chunk.loc[chunk["ts"].ge(first) & chunk["ts"].lt(last)]
        for chunk in pd.read_csv(path, chunksize=25_000)
    ]
    data = pd.concat(blocks, ignore_index=True)
    data.index = pd.DatetimeIndex(pd.to_datetime(data.pop("ts"), utc=True), name="timestamp")
    return resample_rth(data)


def _slice_summary(bars: pd.DataFrame, metrics: dict) -> dict:
    return {
        "start": str(bars["session"].iloc[0].date()), "end": str(bars["session"].iloc[-1].date()),
        "trades": metrics["trade_count"], "pf": metrics["pf"], "annual_return": metrics["annual_return"],
    }


def _simulate(bars: pd.DataFrame, rolls: pd.DataFrame, params: dict) -> tuple[BacktestResult, BacktestResult]:
    calendar = roll_blackouts(rolls, bars)
    baseline, stress = simulate(bars, calendar, params, COSTS)
    entry, exit = (baseline.trades[column].dt.tz_convert("America/New_York")
                   for column in ("entry_date", "exit_date"))
    if (
        not entry.dt.normalize().equals(exit.dt.normalize())
        or ((exit.dt.hour * 60 + exit.dt.minute) > 955).any()
        or any(calendar.is_blackout(day) for day in entry)
    ):
        raise RuntimeError("a fill violated the RTH flat or roll blackout requirements")
    return baseline, stress


def _score(bars: pd.DataFrame, metrics: dict, metadata: dict) -> Scorecard:
    metrics = {**metrics, **metadata}
    rows, gates, verdict = evaluate(metrics)
    return Scorecard(
        "structural_rth_30m", bars["session"].iloc[0].date(), bars["session"].iloc[-1].date(),
        len(bars), {"Databento MNQ": len(bars)}, COSTS, metrics, rows, gates, verdict, qc=None,
        timeframe="30m RTH", sessions=bars["session"].nunique(),
    )


def run(data_path: Path, roll_path: Path) -> str:
    rolls = pd.read_csv(roll_path)
    is_bars = load_period(data_path, START.isoformat(), OOS_START)
    capital_is = yearly_capital(is_bars)
    # Fix the center before any results; neighbors measure robustness, not selection.
    trials = [CENTER, *parameter_variants(CENTER, PRIMARY)]
    n = len(trials)
    if n > 25:
        raise RuntimeError("IS trial budget exceeded")
    registration = []
    for i, params in enumerate(trials, 1):
        print(f"Register IS trial {i}/{n}: {params}", flush=True)
        ledgers = _simulate(is_bars, rolls, params)
        metric = ledger_metrics(*ledgers, capital_is, COSTS, n)
        registration.append({
            "parameters": params, "pf": metric["pf"], "annual_return": metric["annual_return"],
            "changed": sum(params[key] != CENTER[key] for key in PRIMARY),
        })
        if i == 1:
            is_ledgers, is_metrics = ledgers, metric
    plateau = summarize_plateau(registration[1:])
    print(f"Frozen {CENTER} after {n} IS trials; evaluating OOS once.", flush=True)

    oos_bars = load_period(data_path, OOS_START, str(END + pd.Timedelta(days=1)))
    oos_ledgers = _simulate(oos_bars, rolls, CENTER)
    capital_oos = yearly_capital(oos_bars)
    oos_metrics = ledger_metrics(*oos_ledgers, capital_oos, COSTS, n)
    combined = [BacktestResult(pd.concat([before.trades, after.trades], ignore_index=True),
                               pd.concat([before.daily_pnl, after.daily_pnl]))
                for before, after in zip(is_ledgers, oos_ledgers)]
    all_bars = pd.concat([is_bars, oos_bars])
    full_metrics = ledger_metrics(*combined, pd.concat([capital_is, capital_oos]), COSTS, n)
    holdout = holdout_retention(_slice_summary(is_bars, is_metrics), _slice_summary(oos_bars, oos_metrics))
    metadata = {"parameters": CENTER, "registered_trials": 1, "plateau": plateau, "oos": holdout}
    full = _score(all_bars, full_metrics, metadata)
    before = _score(is_bars, is_metrics, metadata).metric_values()
    after = _score(oos_bars, oos_metrics, metadata).metric_values()
    split = [
        "## IS and OOS diagnostics", "",
        "The sample/coverage thresholds apply to the combined window, not the separate slices. "
        "Plateau is IS-only; retention compares the two slices.", "",
        "| Metric | IS (2020–2023) | OOS (2024–2026) | V1.2 达标 | V1.2 Ace |",
        "|---|---|---|---|---|",
        *(f"| {label} | {before[key]} | {after[key]} | {target} | {ace} |"
          for key, (label, target, ace) in METRIC_LABELS.items()),
        "",
        f"IS net USD {is_metrics['net_usd']:,.2f}; OOS net USD {oos_metrics['net_usd']:,.2f}.",
        "", "## IS trial log (center fixed before IS; no selection)", "",
        "| Trial | Breakout / ATR | VWAP deviation / ATR | PF | Annualized return |",
        "|---:|---:|---:|---:|---:|",
        *(f"| {i} | {r['parameters'][PRIMARY[0]]:.3f} | {r['parameters'][PRIMARY[1]]:.3f} | "
          f"{r['pf']:.4f} | {r['annual_return']:.2%} |" for i, r in enumerate(registration, 1)),
        "", "## Release asset fingerprints (SHA-256)", "",
        *(f"- `{p.name}`: `{sha256(p.read_bytes()).hexdigest()}`" for p in (data_path, roll_path)),
        "",
    ]
    return full.format_markdown() + "\n" + "\n".join(split)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    parser.add_argument("rolls", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(run(args.bars, args.rolls), encoding="utf-8")


if __name__ == "__main__":
    main()
