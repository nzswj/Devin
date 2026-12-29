"""Separate-account Tradeify comparison using the historical RAW V13 ledger."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .tradeify import Account, LIVE_HAIRCUT, SESSIONS_PER_YEAR, _FlexState, _validate_accounts


V13_DATES = pd.bdate_range("2020-01-02", "2026-09-28")
DEFAULT_LEDGER = Path(__file__).with_name("tradeify-v13-raw.csv")
WINDOW = 504
BLOCKS = (60, 120)
PATHS_PER_BLOCK = 300
TRADER_SHARE = .8
EXTRA_SLIPPAGE = 6.0
OVERHEAD_PER_DAY = 157 * 12 / SESSIONS_PER_YEAR
REPLACEMENT_DELAY = 20
V08_RESERVE = 1500.0
V08_MAE_FEE = 3.0
TIER_PROFILES = {"A": (5_000, 1.8), "B": (3_500, 1.3)}


def _drawdown_series(close, axis):
    equity = np.cumsum(close, axis=axis)
    return np.maximum(0, np.maximum.accumulate(equity, axis=axis)) - equity


def eod_drawdown(close, axis=0):
    return _drawdown_series(close, axis).max(axis=axis)


def load_ledger(path=DEFAULT_LEDGER):
    ledger = pd.read_csv(path, dtype={"exit_date": str})
    ledger["exit_date"] = pd.to_datetime(ledger["exit_date"], format="%Y%m%d")
    numeric = ledger[["exit_hm", "pnl_usd", "mae_usd"]].to_numpy(dtype=float)
    if (ledger.empty or ledger["exit_date"].isna().any() or
        not ledger["exit_date"].isin(V13_DATES).all() or not np.isfinite(numeric).all() or
        (ledger["mae_usd"] < 0).any()):
        raise ValueError("invalid trades for the RAW V13 weekday window")
    return ledger.sort_values(["exit_date", "exit_hm"])


def ledger_sessions(ledger, *, live):
    close = np.zeros(len(V13_DATES))
    low = np.zeros_like(close)
    for date, trades in ledger.groupby("exit_date", sort=False):
        raw = trades["pnl_usd"].to_numpy()
        pnl = adjust_closes(raw, live=live, traded=True)
        trade_low = np.minimum(-trades["mae_usd"].to_numpy() - V08_MAE_FEE, np.minimum(raw, 0)) - EXTRA_SLIPPAGE
        cumulative = np.cumsum(pnl)
        idx = V13_DATES.get_loc(date)
        close[idx] = cumulative[-1]
        low[idx] = min(0, (np.r_[0, cumulative[:-1]] + trade_low).min())
    return close, low


def sleeve_proxy(mnq, trade_count, tier, seed):
    annual_net, sharpe = TIER_PROFILES[tier]
    if not 3 <= trade_count <= len(mnq):
        raise ValueError(f"cannot fit Tier {tier} sleeve: need 3 to {len(mnq)} ledger trades")
    rng = np.random.default_rng(seed)
    active = rng.choice(len(mnq), trade_count, replace=False)
    mean = annual_net / SESSIONS_PER_YEAR
    base = np.zeros_like(mnq, dtype=float)
    base[active] = mean * len(mnq) / len(active)
    benchmark = mnq - mnq.mean()
    direction = benchmark[active] - benchmark[active].mean()
    direction_norm = np.linalg.norm(direction)
    if not np.isfinite(direction_norm) or direction_norm == 0:
        raise ValueError(f"cannot fit Tier {tier} sleeve: sampled MNQ P&L needs finite, nonzero variance")
    direction /= direction_norm
    norm = mean * np.sqrt(SESSIONS_PER_YEAR * (len(mnq) - 1)) / sharpe
    aligned = (.2 * np.linalg.norm(benchmark) * norm - base @ benchmark) / (direction @ benchmark[active])
    variance_budget = norm ** 2 - np.linalg.norm(base - mean) ** 2 - aligned ** 2
    if not np.isfinite(variance_budget) or variance_budget < 0:
        raise ValueError(f"cannot fit Tier {tier} sleeve: ledger trade count and P&L exceed the variance budget")
    noise = rng.standard_normal(len(active))
    noise -= noise.mean()
    noise -= (noise @ direction) * direction
    noise /= np.linalg.norm(noise)
    base[active] += aligned * direction + np.sqrt(variance_budget) * noise
    return base


def block_indices(length, seed=3):
    return np.concatenate([
        (np.random.default_rng(seed).integers(length - block + 1,
                                             size=(PATHS_PER_BLOCK, -(-2 * WINDOW // block), 1))
         + np.arange(block)).reshape(PATHS_PER_BLOCK, -1)[:, :2 * WINDOW]
        for block in BLOCKS
    ])


def adjust_closes(raw, *, live, traded=None):
    positive = raw > 0
    net = np.where(positive & live, LIVE_HAIRCUT * raw, raw)
    return net - EXTRA_SLIPPAGE * ((raw != 0) if traded is None else traded)


def run_allocation(accounts, sessions, indices, *, sensitivity_only=False):
    _validate_accounts(accounts, check_directions=not sensitivity_only)
    close, low = (
        np.column_stack([sessions[a.strategy][i] * a.contracts for a in accounts])[indices]
        for i in range(2)
    )
    state = _FlexState(len(indices), accounts, v08_reserve=V08_RESERVE)
    bust = np.zeros((2, len(indices)), dtype=bool)
    cash = np.zeros(len(indices))
    for day, (pnl, adverse) in enumerate(zip(close.swapaxes(0, 1), low.swapaxes(0, 1))):
        breached, pay, amount = state.step(pnl, adverse, REPLACEMENT_DELAY)
        bust[day // WINDOW] |= breached.any(axis=1)
        if day >= WINDOW:
            cash += np.where(pay, amount * TRADER_SHARE, 0).sum(axis=1)
    drawdown = _drawdown_series(close, axis=1)
    dd = drawdown.reshape(len(indices), 2, WINDOW, len(accounts)).max(axis=(2, 3))
    return {
        "p95_eod_dd_startup": float(np.quantile(dd[:, 0], .95)),
        "p95_eod_dd_steady": float(np.quantile(dd[:, 1], .95)),
        "bust_startup": float(bust[0].mean()),
        "bust_steady": float(bust[1].mean()),
        "steady_usd_per_day": float(cash.mean() / WINDOW - OVERHEAD_PER_DAY),
    }


def study(ledger_path=DEFAULT_LEDGER, seed=13):
    ledger = load_ledger(ledger_path)
    mnq = ledger.groupby("exit_date")["pnl_usd"].sum().reindex(V13_DATES, fill_value=0).to_numpy()
    sleeves = {}
    for tier in TIER_PROFILES:
        for symbol, offset in (("mgc", 101), ("mes", 102)):
            sleeves[f"{symbol}_{tier}"] = sleeve_proxy(mnq, len(ledger), tier, seed + offset)
    panels = {}
    for live in (False, True):
        panel = {"mnq": ledger_sessions(ledger, live=live)}
        for sleeve, raw in sleeves.items():
            pnl = adjust_closes(raw, live=live)
            panel[sleeve] = pnl, np.minimum(0, pnl)
        panels[live] = panel
    indices = block_indices(len(mnq))
    result = {}
    for size in (50_000, 150_000):
        mnq_only = (1, 1, 1, 1, 1) if size == 50_000 else (2, 1, 1, 1, 1)
        for tier, lots in [(None, mnq_only)] + [
            (tier, lots) for tier in TIER_PROFILES
            for lots in ((1, 1, 1), (2, 1, 1), (2, 2, 1), (2, 2, 2))
        ]:
            accounts = [Account(size, "mnq", "MNQ", lot) for lot in lots]
            key = f"{size}-{''.join(map(str, lots))}"
            if tier:
                accounts += [
                    Account(size, f"{symbol.lower()}_{tier}", symbol, 1, long_only=True)
                    for symbol in ("MGC", "MES")
                ]
                key += f"-{tier}"
            back, live = (run_allocation(accounts, panels[flag], indices, sensitivity_only=tier is not None)
                          for flag in (False, True))
            result[key] = {
                "back": back, "live": live,
                "sensitivity_only": tier is not None,
                "passes_live_risk_gates": (
                    max(live["p95_eod_dd_startup"], live["p95_eod_dd_steady"]) <= 1500 and
                    max(live["bust_startup"], live["bust_steady"]) <= .10
                ),
            }
    return {
        "seed": seed, "baseline": {
            "weekdays": len(mnq), "trades": len(ledger), "trade_days": ledger["exit_date"].nunique(),
            "raw_net": float(mnq.sum()), "raw_eod_dd": float(eod_drawdown(mnq)),
            "daily_sd": float(mnq.std(ddof=1)),
        }, "allocations": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER, help="RAW V13 ledger CSV")
    parser.add_argument("--seed", type=int, default=13, help="synthetic sleeve seed, not bootstrap seed")
    args = parser.parse_args()
    try:
        result = json.dumps(study(args.ledger, args.seed), indent=2, allow_nan=False)
    except ValueError as exc:
        parser.error(str(exc))
    print(result)


if __name__ == "__main__":
    main()
