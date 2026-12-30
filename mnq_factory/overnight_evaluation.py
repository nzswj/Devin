import argparse
from dataclasses import replace
import math
from pathlib import Path

import pandas as pd

from .backtest import Costs
from .metrics import parameter_plateau, parameter_variants
from .scorecard import evaluate, score
from .strategies.overnight_premarket_breakout import (
    OvernightPremarketBreakout,
    load_databento_15m_with_rolls,
)
from .strategy import Strategy


class LockedTrial(Strategy):
    name = OvernightPremarketBreakout.name
    default_params = OvernightPremarketBreakout.default_params
    primary_params = ()

    def __init__(self, strategy: OvernightPremarketBreakout) -> None:
        self.strategy = strategy

    def generate_signals(self, bars, params):
        targets = self.strategy.generate_signals(bars, params)
        fills = targets.shift(fill_value=0)
        switched = bars["symbol"].ne(bars["symbol"].shift()).fillna(False)
        if (switched & fills.ne(0)).any() or (switched & fills.shift(fill_value=0).ne(0)).any():
            raise ValueError("position exposed to a contract switch")
        return targets


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Reproduce the locked Trial 20 V1.2 evaluation.")
    parser.add_argument("bars", type=Path)
    parser.add_argument("rolls", type=Path)
    args = parser.parse_args(argv)

    bars, roll_dates = load_databento_15m_with_rolls(args.bars, args.rolls)
    start, cutoff, end = map(pd.Timestamp, ("2020-01-01", "2024-01-01", "2026-11-26"))
    bars = bars.loc[bars["session"].between(start, end)]
    sessions = pd.DatetimeIndex(bars["session"].unique())
    if not {2020, 2021, 2022, 2023, 2024, 2025, 2026}.issubset(sessions.year):
        parser.error("release must cover both the 2020–2023 IS and 2024–2026 OOS periods")
    boundary = sessions.searchsorted(cutoff)
    fraction = math.nextafter(boundary / len(sessions), 1.0)
    if int(len(sessions) * fraction) != boundary:
        raise ValueError("holdout must begin at the first 2024 Globex session")

    strategy = OvernightPremarketBreakout(roll_dates)
    costs = Costs()
    is_bars = bars.loc[bars["session"] < cutoff]
    variants = parameter_variants(strategy.default_params, strategy.primary_params)
    plateau = parameter_plateau(is_bars, strategy, costs, strategy.default_params, variants)
    card = score(bars, LockedTrial(strategy), costs=costs, trials=25, in_sample_fraction=fraction)
    metrics = dict(card.metrics, plateau=plateau)
    statuses, gates, verdict = evaluate(metrics)
    card = replace(card, metrics=metrics, metric_statuses=statuses, gates=gates, verdict=verdict)
    print(card.format_markdown(), end="")
    print("\nThe 25 registered selection trials are fixed. The additional rows below are "
          "IS-only sensitivity diagnostics, not candidates for selection or OOS evaluation.")
    print(f"Roll sessions blocked: {len(roll_dates)}. Missing execution bars prevented trading on: "
          + ", ".join(day.date().isoformat() for day in bars.attrs["unavailable_premarket_sessions"]) + ".")
    print("\n| ATR window | Entry buffer ATR | Stop ATR | IS PF |\n|---:|---:|---:|---:|")
    for neighbor in plateau["neighbors"]:
        params = neighbor["parameters"]
        print(f"| {params['atr_window']} | {params['entry_buffer_atr']:g} | "
              f"{params['stop_atr_mult']:g} | {neighbor['pf']:.4f} |")


if __name__ == "__main__":
    main()
