"""Run the seven canonical Wave 9 primitives on sealed 2020–2023 IS only."""

import argparse
from pathlib import Path

import pandas as pd

from mnq_factory.backtest import Costs
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import profit_factor, summarize_backtests
from mnq_factory.wave9 import IS, N, load_bars, load_roll_dates, scan_primitives


def _table(headers, rows):
    print("| " + " | ".join(headers) + " |")
    print("| " + " | ".join(["---"] * len(headers)) + " |")
    for row in rows:
        print("| " + " | ".join(row) + " |")


def _number(value):
    return f"{value:.3f}" if value is not None and pd.notna(value) else "—"


def print_results(bars, simulations, costs):
    summary, annual = [], []
    for name, (baseline, stress) in simulations.items():
        metrics = summarize_backtests(bars, baseline, stress, costs, N)
        summary.append((name, str(metrics["trade_count"]), f'{metrics["annual_return"]:.2%}',
                        f'{metrics["max_drawdown"]:.2%}', _number(metrics["return_drawdown"]), _number(metrics["pf"]),
                        _number(metrics["sharpe"]), str(metrics["recovery_days"]), _number(metrics["trade_cost_multiple"])))
        exits = baseline.trades.exit_date.dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
        exit_years = (exits + pd.Timedelta(hours=6)).dt.year
        row = [name]
        for item in metrics["annual"]:
            pnl = baseline.trades.loc[exit_years.eq(item["year"]), "net_pnl"]
            row.append(f'{item["return"]:.2%} / {_number(profit_factor(pnl))} / {len(pnl)}')
        row.append("Yes" if all(item["return"] > 0 for item in metrics["annual"]) else "No")
        annual.append(row)

    print("\n### Full IS")
    _table(("Primitive", "Trades", "Ann", "Max DD", "Return/DD", "PF", "Daily Sharpe", "Recovery d",
            "Avg trade / cost"), summary)
    print("\n### Annual IS (Net / PF / Trades; PF and trades assigned by exit session)")
    years = map(str, sorted(bars.session.dt.year.unique()))
    _table(("Primitive", *years, "Positive every year"), annual)
    pnl = pd.DataFrame({name: baseline.daily_pnl for name, (baseline, _) in simulations.items()})
    correlations = pnl.corr()
    codes = [name.split("_")[0] for name in correlations.columns]
    print("\n### Daily USD P&L Pearson correlation (flat sessions included)")
    _table(("Primitive", *codes), ((code, *map(_number, values)) for code, values in zip(codes, correlations.to_numpy())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="directory containing both Databento release assets")
    args = parser.parse_args()
    bars = load_bars(args.data, *IS)
    rolls = load_roll_dates(args.data, *IS)
    if len(rolls) != bars.attrs.get("roll_jumps"):
        raise ValueError("IS roll ledger count does not match dated-symbol switches")
    print(f"Wave 9 Phase 1 | N = {N} | 1 canonical specification per primitive | OOS sealed")
    print(f"IS sessions: {bars.session.iloc[0].date()} through {bars.session.iloc[-1].date()} | "
          f"{bars.session.nunique():,} sessions | {len(bars):,} bars | {len(rolls)} symbol switches")
    costs = Costs()
    print(f"Costs: ${costs.commission_per_side:.2f} commission + {costs.slippage_ticks_per_side:g} tick slippage "
          f"per side (${2 * costs.per_side:.2f} round trip)")
    print_results(bars, scan_primitives(bars, costs), costs)


if __name__ == "__main__":
    main()
