"""Reproduce the registered 2020–2023 IS-only orthogonal RTH search."""

import argparse
from datetime import date
import json
from pathlib import Path

from .backtest import Costs
from .intraday import LocalFileProvider, fetch_intraday, read_roll_dates
from .metrics import summarize_backtests
from .strategies import OrthogonalRthArbiter15m


START, END = date(2020, 1, 1), date(2023, 12, 31)
REFERENCE_PARAMS = {
    "compression_stop_atr": 1.75, "momentum_stop_atr": 0.15, "stage_r": 1.25,
    "lock_r": 0.0, "max_losses": 2, "loss_dollars": 100.0, "vol_cap": 1.6,
    "momentum_first": 0, "long_momentum_only": 0,
}
TRIALS = (
    ("Reference", {}),
    ("Tighter compression", {"compression_stop_atr": 1.25}),
    ("Wider compression", {"compression_stop_atr": 2.25}),
    ("Tighter momentum", {"momentum_stop_atr": 0.12}),
    ("Wider momentum", {"momentum_stop_atr": 0.19}),
    ("Earlier protection", {"stage_r": 0.85}),
    ("Later protection", {"stage_r": 1.65}),
    ("Lock some profit at stage 1", {"lock_r": 0.25}),
    ("Halt after one loss", {"max_losses": 1}),
    ("Tighter group dollar halt", {"loss_dollars": 45.0}),
    ("Avoid elevated volatility", {"vol_cap": 1.25}),
    ("Admit elevated volatility", {"vol_cap": 2.0}),
    ("Momentum priority", {"momentum_first": 1}),
    ("Long-only momentum", {"long_momentum_only": 1}),
    ("Tighter risk and earlier lock", {"compression_stop_atr": 1.25, "momentum_stop_atr": 0.12,
                                      "stage_r": 0.85, "max_losses": 1, "vol_cap": 1.25}),
    ("Wider risk and earlier lock", {"compression_stop_atr": 2.25, "momentum_stop_atr": 0.19,
                                    "stage_r": 0.85, "loss_dollars": 45.0}),
    ("Wider momentum, one loss", {"momentum_stop_atr": 0.19, "max_losses": 1}),
    ("Wider momentum, tighter dollar halt", {"momentum_stop_atr": 0.19, "loss_dollars": 45.0}),
    ("Wider momentum, tighter compression, one loss",
     {"momentum_stop_atr": 0.19, "compression_stop_atr": 1.25, "max_losses": 1}),
    ("Wider momentum, tighter compression, tighter dollar halt",
     {"momentum_stop_atr": 0.19, "compression_stop_atr": 1.25, "loss_dollars": 45.0}),
    ("Wider momentum, tighter compression, both halts",
     {"momentum_stop_atr": 0.19, "compression_stop_atr": 1.25, "max_losses": 1, "loss_dollars": 45.0}),
    ("Wider momentum, tighter compression, one loss, later stage",
     {"momentum_stop_atr": 0.19, "compression_stop_atr": 1.25, "max_losses": 1, "stage_r": 1.65}),
    ("Wider momentum, tighter compression, one loss, profit lock",
     {"momentum_stop_atr": 0.19, "compression_stop_atr": 1.25, "max_losses": 1, "lock_r": 0.25}),
    ("Widest momentum, tighter compression, one loss, later stage",
     {"momentum_stop_atr": 0.22, "compression_stop_atr": 1.25, "max_losses": 1, "stage_r": 1.65}),
    ("Wider momentum, tighter compression, both halts, later stage, profit lock",
     {"momentum_stop_atr": 0.19, "compression_stop_atr": 1.25, "max_losses": 1, "loss_dollars": 45.0,
      "stage_r": 1.65, "lock_r": 0.25}),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-file", type=Path, required=True)
    parser.add_argument("--roll-dates", type=Path, required=True)
    parser.add_argument("--first-trial", type=int, choices=range(1, len(TRIALS) + 1), default=1)
    parser.add_argument("--metrics-out", type=Path)
    args = parser.parse_args()
    bars = fetch_intraday(LocalFileProvider(args.data_file, "15m", "UTC"), START, END, "15m")
    bars.attrs["roll_dates"] = read_roll_dates(args.roll_dates)
    strategy = OrthogonalRthArbiter15m()
    prepared = strategy.prepare(bars)
    costs = Costs()
    records = []
    print(f"IS only: {prepared.sessions[0].date()} through {prepared.sessions[-1].date()}; "
          f"{len(bars):,} input bars, {len(prepared.bars):,} RTH bars, "
          f"{len(prepared.sessions):,} sessions; N = {len(TRIALS)}.")
    print("\n| Trial | Variation (over reference) | Ann. return | Max DD | Ret/DD | PF | 2× PF | Sharpe | Recovery (d) | Trades |")
    print("|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for number, (label, overrides) in enumerate(TRIALS[args.first_trial - 1:], start=args.first_trial):
        params = REFERENCE_PARAMS | overrides
        baseline = strategy.backtest_prepared(prepared, params, costs)
        stress = strategy.backtest_prepared(prepared, params, costs.doubled())
        m = summarize_backtests(bars, baseline, stress, costs, len(TRIALS))
        engines = baseline.trades["engine"].value_counts().to_dict()
        records.append((number, m, params, engines))
        variation = ", ".join(f"{key}={value}" for key, value in overrides.items())
        sharpe = f"{m['sharpe']:.3f}" if m["sharpe"] is not None else "—"
        print(f"| {number} | {label}{': ' + variation if variation else ''} | {m['annual_return']:.2%} | "
              f"{m['max_drawdown']:.2%} | {m['return_drawdown']:.2f} | {m['pf']:.3f} | "
              f"{m['stress_pf']:.3f} | {sharpe} | {m['recovery_days']} | {m['trade_count']} |")
    if args.metrics_out:
        args.metrics_out.write_text(json.dumps([
            {"trial": number, "metrics": m, "params": params, "engine_trades": engines}
            for number, m, params, engines in records
        ], indent=2) + "\n", encoding="utf-8")
    eligible = [
        row for row in records if len(row[3]) == 2 and row[1]["max_drawdown"] <= .18
        and row[1]["recovery_days"] <= 150 and row[1]["sharpe"] is not None
    ]
    if not eligible:
        print("\nNo two-engine trial in this run met both IS risk targets.")
        return
    chosen = max(eligible, key=lambda row: (
        row[1]["pf"], row[1]["sharpe"], row[1]["return_drawdown"],
    ))
    number, m, params, engines = chosen
    print(f"\nTop IS risk-target candidate in this run: trial {number} of {len(TRIALS)}; "
          f"{len(eligible)} met both risk targets and used both engines.")
    print(f"Parameters: {params}")
    print(f"Trades by engine: {engines}; DSR (N={len(TRIALS)}): {m['dsr']:.3f}.")


if __name__ == "__main__":
    main()
