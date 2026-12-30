import argparse
from datetime import date
import hashlib
import json
from pathlib import Path

import pandas as pd

from .backtest import MULTIPLIER, BacktestResult, Costs
from .data import session_dates, validate_bars
from .intraday import EXCHANGE_TZ
from .metrics import parameter_variants, profit_factor, summarize_results, yearly_capital
from .scorecard import Scorecard, _json_value, evaluate
from .strategies.multi_engine_5m import CENTER, features, roll_blackouts, simulate


START, SPLIT, END = date(2020, 1, 1), date(2024, 1, 1), date(2026, 11, 26)
REGISTERED_N = 81
SOURCE = "Databento GLBX.MDP3 MNQ release data-mnq-2020-2026"


def load_period(asset: Path, start: date, end: date) -> pd.DataFrame:
    frames = []
    for chunk in pd.read_csv(asset, dtype=str, chunksize=40_000):
        stamps = pd.DatetimeIndex(pd.to_datetime(chunk["ts"], utc=True))
        et = stamps.tz_convert(EXCHANGE_TZ).tz_localize(None)
        sessions = (et + pd.Timedelta(hours=6)).normalize()
        mask = (sessions >= pd.Timestamp(start)) & (sessions <= pd.Timestamp(end))
        if mask.any():
            part = chunk.loc[mask, ["open", "high", "low", "close", "volume", "symbol"]].copy()
            part.index = stamps[mask].rename("timestamp")
            part["session"] = sessions[mask]
            frames.append(part)
        if sessions[-1] > pd.Timestamp(end):
            break
    if not frames:
        raise ValueError("release data has no bars in specified session range")
    bars = pd.concat(frames)
    for field in ("open", "high", "low", "close", "volume"):
        bars[field] = pd.to_numeric(bars[field])
    if (bars["volume"].isna().any() or bars["volume"].lt(0).any() or bars["symbol"].isna().any()
            or not bars.index.equals(bars.index.floor("5min"))):
        raise ValueError("invalid volume, contract symbol or 5m grid")
    validate_bars(bars)
    return bars


def reprice(result: BacktestResult, bars: pd.DataFrame, costs: Costs) -> BacktestResult:
    trades = result.trades.copy()
    change = 2 * costs.per_side - trades["cost"]
    days = bars["session"].reindex(trades["exit_date"]).to_numpy()
    daily_change = change.groupby(days).sum().reindex(result.daily_pnl.index, fill_value=0.0)
    trades["cost"] = 2 * costs.per_side
    trades["net_pnl"] = trades["gross_pnl"] - trades["cost"]
    return BacktestResult(trades, result.daily_pnl - daily_change)


def tradeify_eod(result: BacktestResult, bars: pd.DataFrame, costs: Costs) -> dict:
    """Uncapped prior-EOD high-water mark; test both EOD and intraday equity against it."""
    equity = result.daily_pnl.cumsum()
    previous_peak = equity.shift(fill_value=0.0).cummax().clip(lower=0.0)
    eod_dd = previous_peak - equity
    session_open_equity = equity.shift(fill_value=0.0)
    lows = session_open_equity.combine(equity, min)
    realized_today = 0.0
    previous_day = None
    for tr in result.trades.itertuples(index=False):
        day = bars.at[tr.entry_date, "session"]
        if day != previous_day:
            previous_day, realized_today = day, 0.0
        first, last = bars.index.get_indexer([tr.entry_date, tr.exit_date])
        adverse = bars.iloc[first:last]["low" if tr.side == 1 else "high"]
        realized_after = realized_today + tr.net_pnl
        if not adverse.empty:
            unrealized = tr.side * (adverse - tr.entry_price) * MULTIPLIER - costs.per_side
            lows[day] = min(lows[day], session_open_equity[day] + realized_today + unrealized.min())
        lows[day] = min(lows[day], session_open_equity[day] + realized_after)
        realized_today = realized_after
    dd = previous_peak - lows
    breaches = dd[dd >= 2000.0]
    return {
        "starting_balance_usd": 50_000,
        "trailing_buffer_usd": 2_000,
        "max_eod_to_eod_drawdown_usd": float(eod_dd.max()),
        "max_drawdown_against_prior_eod_peak_usd": float(dd.max()),
        "first_breach": breaches.index[0].date().isoformat() if len(breaches) else None,
        "pass": breaches.empty,
    }


def _combine(a: BacktestResult, b: BacktestResult) -> BacktestResult:
    return BacktestResult(pd.concat([a.trades, b.trades], ignore_index=True), pd.concat([a.daily_pnl, b.daily_pnl]))


def _baseline(bars: pd.DataFrame, globex: pd.DataFrame, calendar, costs: Costs) -> BacktestResult:
    run = simulate(bars, CENTER, calendar, costs)
    return BacktestResult(run.trades, run.daily_pnl.reindex(session_dates(globex).unique(), fill_value=0.0))


def _audit(run: BacktestResult, capital: pd.Series, costs: Costs) -> None:
    if (not capital.index.is_unique or not capital.gt(0).all()
            or not set(run.daily_pnl.index.year).issubset(capital.index)):
        raise ValueError("every session must have its own positive annual benchmark")
    trades = run.trades
    if (
        not trades["side"].isin((-1, 1)).all()
        or (trades["entry_date"] < trades["exit_date"].shift()).any()
        or abs(run.daily_pnl.sum() - trades["net_pnl"].sum()) > 1e-7
        or not trades["cost"].eq(2 * costs.per_side).all()
    ):
        raise ValueError("single-slot or trade accounting reconciliation failed")


def _slice_summary(period: dict) -> dict:
    return {
        "start": period["start"], "end": period["end"], "trades": period["trade_count"],
        "pf": period["pf"], "annual_return": period["annual_return"],
    }


def evaluate_release(asset: Path, roll_asset: Path) -> tuple[Scorecard, dict]:
    costs = Costs()
    rolls = pd.read_csv(roll_asset)
    is_globex = load_period(asset, START, date(2023, 12, 31))
    is_bars = features(is_globex)
    is_roll = roll_blackouts(is_globex, rolls)
    before = _baseline(is_bars, is_globex, is_roll, costs)
    neighbors = []
    variants = parameter_variants(CENTER, tuple(CENTER))
    if len(variants) + 1 != REGISTERED_N:
        raise ValueError("trial grid differs from the preregistered count")
    print("IS center complete (1/81); running IS-only plateau", flush=True)
    for params in variants:
        pnl = simulate(is_bars, params, is_roll, costs).trades["net_pnl"]
        neighbors.append({
            "parameters": params, "pf": profit_factor(pnl),
            "changed": sum(params[key] != v for key, v in CENTER.items()),
        })
    axial = [entry["pf"] for entry in neighbors if entry["changed"] == 1]
    plateau = {
        "neighbor_count": len(neighbors), "neighbors": neighbors,
        "fraction_pf_130": sum(n["pf"] >= 1.30 for n in neighbors) / len(neighbors),
        "fraction_pf_140": sum(n["pf"] >= 1.40 for n in neighbors) / len(neighbors),
        "isolated": not any(pf >= 1.30 for pf in axial),
        "no_axial_cliff": all(pf >= 1.30 for pf in axial),
    }
    print("81/81 IS configurations complete; opening frozen holdout", flush=True)
    oos_globex = load_period(asset, SPLIT, END)
    oos_bars = features(oos_globex)
    after = _baseline(oos_bars, oos_globex, roll_blackouts(oos_globex, rolls), costs)
    bars = pd.concat([is_bars, oos_bars])
    capital = pd.concat([yearly_capital(is_globex), yearly_capital(oos_globex)])
    full = _combine(before, after)
    stress_is, stress_oos = (reprice(run, bars, costs.doubled()) for run in (before, after))
    periods = {}
    for label, run, stress in (
        ("in_sample", before, stress_is), ("out_of_sample", after, stress_oos),
        ("full", full, _combine(stress_is, stress_oos)),
    ):
        _audit(run, capital, costs)
        days = run.daily_pnl.index
        periods[label] = {
            "start": days[0].date().isoformat(),
            "end": days[-1].date().isoformat(),
            **summarize_results(run, stress, capital, costs, REGISTERED_N),
            "tradeify": tradeify_eod(run, bars, costs),
        }
    train, holdout = (periods[k] for k in ("in_sample", "out_of_sample"))
    oos = {
        "in_sample": _slice_summary(train), "out_of_sample": _slice_summary(holdout),
        "pf_retention": holdout["pf"] / train["pf"] if train["pf"] > 0 else None,
        "return_retention": holdout["annual_return"] / train["annual_return"] if train["annual_return"] > 0 else None,
    }
    m = {
        **periods["full"], "parameters": CENTER, "plateau": plateau, "oos": oos,
        "registered_trials": 1, "total_trials": REGISTERED_N,
    }
    rows, gates, verdict = evaluate(m)
    return Scorecard(
        "track_a_multi_engine_5m", full.daily_pnl.index[0].date(), full.daily_pnl.index[-1].date(),
        len(bars), {SOURCE: len(bars)}, costs, m, rows, gates, verdict, None,
        timeframe="5m", sessions=len(full.daily_pnl),
    ), periods


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the fixed Track A V1.2 Databento experiment.")
    parser.add_argument("bars", type=Path)
    parser.add_argument("rolls", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    scorecard, periods = evaluate_release(args.bars, args.rolls)
    report = scorecard.to_dict()
    report["periods"] = _json_value(periods)
    report["assets_sha256"] = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (args.bars, args.rolls)}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(scorecard.format_markdown())


if __name__ == "__main__":
    main()
