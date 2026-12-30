import argparse
import csv
from dataclasses import dataclass
from datetime import date, timedelta
import gzip
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .arbiter import RollBlackoutCalendar
from .backtest import BacktestResult, Costs, backtest
from .data import validate_bars
from .intraday import EXCHANGE_TZ
from .metrics import (
    daily_returns, deflated_sharpe, drawdown, elapsed_years, profit_factor, sharpe, trim_winners, yearly_capital,
)
from .strategies.dual_regime_rth import ENGINES, RTH_FLAT, RTH_OPEN, DualRegimeRTHStrategy


IS_START = date(2020, 1, 1)
IS_END = date(2023, 12, 31)
BASE_TRIAL = 25
FIRST_FINAL_TRIAL = 29
FINAL_RISK_CAPS = (0.035, 0.040)
TRIAL_CAP = FIRST_FINAL_TRIAL + len(FINAL_RISK_CAPS) - 1


def _dated_rows(reader: csv.DictReader, start: date, end: date):
    for row in reader:
        day = date.fromisoformat(row["ts"][:10])
        if day > end:
            break
        if day >= start:
            yield day, row


def load_is_bars(path: Path) -> pd.DataFrame:
    """Read the ascending UTC release only up to the fixed IS boundary."""
    return load_rth_bars(path, IS_START, IS_END)


def load_rth_bars(path: Path, start: date, end: date) -> pd.DataFrame:
    with gzip.open(path, "rt", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = ["ts", "open", "high", "low", "close", "volume", "symbol"]
        if not set(columns).issubset(reader.fieldnames or ()):
            raise ValueError("expected Databento ts, OHLCV and symbol columns")
        rows = [[row[key] for key in columns] for _, row in _dated_rows(reader, start, end)]
    if not rows:
        raise ValueError("no Databento bars in the requested period")
    bars = pd.DataFrame(rows, columns=columns)
    index = pd.DatetimeIndex(pd.to_datetime(bars.pop("ts"), utc=True)).tz_convert(EXCHANGE_TZ)
    bars.index = index.rename("timestamp")
    minute = index.hour * 60 + index.minute
    bars = bars.loc[(minute >= RTH_OPEN) & (minute <= RTH_FLAT) & (index.day_of_week < 5)].copy()
    bars["session"] = bars.index.tz_localize(None).normalize()
    numeric = ["open", "high", "low", "close", "volume"]
    bars[numeric] = bars[numeric].apply(pd.to_numeric)
    bars.attrs["timeframe"] = "5m"
    validate_bars(bars)
    return bars


def load_is_blackouts(path: Path) -> RollBlackoutCalendar:
    return load_blackouts(path, IS_END)


def load_blackouts(path: Path, end: date) -> RollBlackoutCalendar:
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"ts", "symbol"}.issubset(reader.fieldnames or ()):
            raise ValueError("expected Databento roll ts and symbol columns")
        dates = {day for day, _ in _dated_rows(reader, IS_START, end)}
    if not dates:
        raise ValueError("no Databento roll dates in the requested period")
    # A weekend roll is effective for the next weekday RTH session.
    dates |= {day + timedelta(days=7 - day.weekday()) for day in dates if day.weekday() >= 5}
    return RollBlackoutCalendar(dates)


def _worst_drawdown(returns: pd.Series) -> tuple[float, dict[str, str | None]]:
    equity = returns.cumsum()
    high_water = equity.cummax().clip(lower=0)
    drawdowns = high_water - equity
    if drawdowns.empty or not drawdowns.max() > 0:
        return 0.0, {"peak": None, "trough": None, "recovery": None}
    trough = drawdowns.idxmax()
    peak_value = high_water.loc[trough]
    earlier = equity.loc[:trough]
    matching = earlier.index[earlier.eq(peak_value)]
    peak = matching[-1] if len(matching) else equity.index[0] - pd.Timedelta(days=1)
    recovery = equity.index[(equity.index > trough) & equity.ge(peak_value)]
    return float(drawdowns.loc[trough]), {
        "peak": peak.date().isoformat(), "trough": trough.date().isoformat(),
        "recovery": recovery[0].date().isoformat() if len(recovery) else None,
    }


@dataclass(frozen=True)
class SimulatedTrial:
    baseline: BacktestResult
    stress: BacktestResult
    engine_breakdown: dict


def simulate_trial(
    bars: pd.DataFrame, strategy: DualRegimeRTHStrategy, params: dict, costs: Costs,
    *, warmup: pd.DataFrame | None = None,
) -> SimulatedTrial:
    context = bars if warmup is None else pd.concat([warmup, bars])
    arbitration = strategy.arbitrate(context, params)
    signals = arbitration.signals.loc[bars.index]
    result = backtest(bars, signals, costs)
    stress = backtest(bars, signals, costs.doubled())
    trades = result.trades
    previous_owner = arbitration.active_engine.shift().reindex(trades["entry_date"]).to_numpy()
    breakdown = {}
    for engine in ENGINES:
        realized = trades.loc[previous_owner == engine, "net_pnl"]
        breakdown[engine] = {"trades": int(len(realized)), "net_usd": float(realized.sum())}
    if sum(item["trades"] for item in breakdown.values()) != len(trades):
        raise RuntimeError("could not attribute each fill to an arbiter engine")
    if len(trades):
        entry = pd.DatetimeIndex(trades["entry_date"]).tz_convert(EXCHANGE_TZ)
        exit_ = pd.DatetimeIndex(trades["exit_date"]).tz_convert(EXCHANGE_TZ)
        if not entry.normalize().equals(exit_.normalize()) or (
            exit_.hour * 60 + exit_.minute > RTH_FLAT
        ).any():
            raise RuntimeError("found a trade held outside the allowed RTH session")

    return SimulatedTrial(result, stress, breakdown)


def summarize_trial(
    bars: pd.DataFrame, run: SimulatedTrial, params: dict, costs: Costs, trials: int | None = None,
) -> dict:
    result, stress = run.baseline, run.stress
    trades = result.trades
    returns = daily_returns(result, yearly_capital(bars))
    by_year = returns.groupby(returns.index.year).sum()
    annual_return = float(returns.sum() / elapsed_years(returns.index))
    max_dd, worst_drawdown_dates = _worst_drawdown(returns)
    _, recovery_days, underwater = drawdown(returns)
    net = trades["net_pnl"]
    mean_net = float(net.mean()) if len(net) else None
    return {
        "parameters": dict(params),
        "trades": len(net),
        "annual_return": annual_return,
        "max_dd": max_dd,
        "worst_drawdown_dates": worst_drawdown_dates,
        "recovery_days": recovery_days,
        "underwater_at_end": underwater,
        "return_dd": annual_return / max_dd if max_dd else (math.inf if annual_return > 0 else 0.0),
        "pf": profit_factor(net),
        "stress_pf": profit_factor(stress.trades["net_pnl"]),
        "stress_net_usd": float(stress.daily_pnl.sum()),
        "daily_sharpe": sharpe(returns),
        "dsr": deflated_sharpe(returns, trials),
        "dsr_registered_trials": trials,
        "mean_trade_net_usd": mean_net,
        "mean_trade_cost_multiple": mean_net / (2 * costs.per_side) if mean_net is not None else None,
        "worst_year": int(by_year.idxmin()),
        "worst_year_return": float(by_year.min()),
        "profitable_year_fraction": float((by_year > 0).mean()),
        "yearly_returns": {int(year): float(value) for year, value in by_year.items()},
        "trimmed_winners": trim_winners(net),
        "engine_breakdown": run.engine_breakdown,
    }


def measure_trial(
    bars: pd.DataFrame, strategy: DualRegimeRTHStrategy, params: dict, costs: Costs, trials: int | None = None,
) -> dict:
    return summarize_trial(bars, simulate_trial(bars, strategy, params, costs), params, costs, trials)


def _json(value):
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _remaining_trials(lines):
    recorded = [row for line in lines if "trial" in (row := json.loads(line))]
    numbers = [row["trial"] for row in recorded]
    previous_trials = FIRST_FINAL_TRIAL - 1
    if numbers != list(range(1, len(numbers) + 1)) or not previous_trials <= len(numbers) <= TRIAL_CAP:
        raise ValueError(f"expected a consecutive Track 3 ledger starting with trials 1–{previous_trials}")
    base = recorded[BASE_TRIAL - 1]
    params = base.get("parameters", {})
    if params.keys() != DualRegimeRTHStrategy.default_params.keys() or params["max_risk_pct_b"] != 0.03:
        raise ValueError("expected Trial 25 parameters with a 3.0% risk cap")
    costs = Costs(**base["costs"])
    grid = {
        number: (f"trial_25_risk_{risk:.3f}", {**params, "max_risk_pct_b": risk})
        for number, risk in enumerate(FINAL_RISK_CAPS, FIRST_FINAL_TRIAL)
    }
    for row in recorded[previous_trials:]:
        label, params = grid[row["trial"]]
        if (row.get("configuration"), row.get("parameters"), row.get("costs")) != (label, params, vars(costs)):
            raise ValueError(f"ledger trial {row['trial']} does not match the predeclared final trial")
    planned = [(number, label, params) for number, (label, params) in grid.items() if number not in numbers]
    return costs, planned


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Append Track 3 final trials 29–30 on 2020–2023 IS only.")
    parser.add_argument("--bars", required=True, type=Path)
    parser.add_argument("--rolls", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    args = parser.parse_args(argv)
    with args.ledger.open("r+", encoding="utf-8", newline="") as ledger:
        lines = ledger.readlines()
        costs, planned = _remaining_trials(lines)
        if not planned:
            print("Trials 29–30 are already recorded; no trials run.")
            return
        bars = load_is_bars(args.bars)
        strategy = DualRegimeRTHStrategy(load_is_blackouts(args.rolls), costs)
        terminal = bars.groupby("session", sort=False).tail(1).index
        print(json.dumps({
            "start": IS_START.isoformat(), "end": IS_END.isoformat(), "bars": len(bars),
            "sessions": len(terminal),
            "shortened_sessions": int((terminal.hour * 60 + terminal.minute < RTH_FLAT - 5).sum()),
            "planned_trials": len(planned),
        }), flush=True)
        separator = "" if not lines or lines[-1].endswith("\n") else "\n"
        for number, label, params in planned:
            row = measure_trial(bars, strategy, params, costs, trials=TRIAL_CAP)
            line = json.dumps({
                "trial": number, "configuration": label, "costs": vars(costs), **_json(row),
            }, allow_nan=False)
            ledger.write(separator + line + "\n")
            separator = ""
            ledger.flush()
            print(line, flush=True)


if __name__ == "__main__":
    main()
