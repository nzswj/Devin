"""Run only the preregistered IS Trials 10–17, preserving the earlier ledger."""

import argparse
import json
from pathlib import Path

from mnq_factory.backtest import Costs, backtest
from mnq_factory.metrics import profit_factor
from mnq_factory.strategies.daily_ibs_swing_15m import DailyIbsSwing15m

from research_daily_ibs_is import load_is_bars, load_is_roll_dates, roll_crossings, summarize


def structural_trials():
    wide = {"atr_window": 14, "atr_stop": 3.0, "max_hold": 5, "catastrophe_only": 1}
    overnight = {**wide, "atr_stop": 2.5, "overnight": 1}
    return (
        dict(wide, trend_sma=200, ibs_entry=0.25),
        dict(wide, trend_sma=100, ibs_entry=0.35),
        dict(overnight, trend_sma=100, ibs_entry=0.30),
        dict(overnight, trend_sma=200, ibs_entry=0.35),
        dict(wide, trend_sma=150, ibs_entry=0.35, rsi_entry=25, rsi_exit=70),
        dict(wide, trend_sma=50, ibs_entry=0.30, ibs_exit=0.50, atr_stop=2.5, max_hold=2),
        dict(wide, trend_sma=100, ibs_entry=0.30, short_entry=0.75, atr_stop=2.5, max_hold=3),
        dict(wide, trend_sma=100, ibs_entry=0.30, max_atr_pct=0.025),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bars", type=Path)
    parser.add_argument("previous_ledger", type=Path)
    parser.add_argument("--roll-dates", type=Path, help="defaults to mnq_roll_dates.csv beside the bars")
    args = parser.parse_args()
    prior = json.loads(args.previous_ledger.read_text(encoding="utf-8"))
    prior_trials = prior["trials"]
    grid = structural_trials()
    n_is = prior["N_is"] + len(grid)
    if [row["trial"] for row in prior_trials] != list(range(1, 10)) or n_is != 17:
        raise ValueError("expected prior Trials 1–9 and a combined 17-trial budget")
    keys = {frozenset(config.items()) for config in [*(r["parameters"] for r in prior_trials), *grid]}
    if len(keys) != n_is:
        raise ValueError("the combined ledger must contain 17 distinct configurations")

    bars = load_is_bars(args.bars)
    sample = (len(bars), bars["session"].nunique(), str(bars["session"].min().date()),
              str(bars["session"].max().date()))
    if sample != tuple(prior[k] for k in ("bars", "sessions", "first_session", "last_session")):
        raise ValueError("IS sample does not match the prior ledger")
    costs = Costs()
    strategy = DailyIbsSwing15m(load_is_roll_dates(args.roll_dates or args.bars.with_name("mnq_roll_dates.csv")))
    ledger = []
    for number, params in enumerate(grid, start=10):
        signals = strategy.generate_signals(bars, params)
        result = backtest(bars, signals, costs)
        crossings = roll_crossings(bars, result.trades)
        if crossings:
            raise RuntimeError(f"Trial {number} has {crossings} roll crossings")
        stress = backtest(bars, signals, costs.doubled())
        ledger.append({
            "trial": number,
            "parameters": params,
            **summarize(bars, result, n_is),
            "stress_pf": profit_factor(stress.trades["net_pnl"]),
            "stress_net_usd": float(stress.trades["net_pnl"].sum()),
            "roll_crossings": crossings,
            "long_trades": int(result.trades["side"].eq(1).sum()),
            "short_trades": int(result.trades["side"].eq(-1).sum()),
        })
    print(json.dumps({
        **{key: prior[key] for key in ("first_session", "last_session", "bars", "sessions", "roll_switches")},
        "previous_N_is": prior["N_is"],
        "N_is": n_is,
        "trials": ledger,
    }, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
