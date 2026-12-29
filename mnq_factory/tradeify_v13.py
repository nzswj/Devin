"""V13-calibrated proxy for the separate-account Tradeify comparison."""

import argparse
import json

import numpy as np
import pandas as pd

from .tradeify import Account, LIVE_HAIRCUT, SESSIONS_PER_YEAR, _FlexState, _validate_accounts


V13_DATES = pd.bdate_range("2020-01-02", "2026-09-28")
V13_TRADE_COUNT = 936
V13_NET = 26_295.09
V13_DRAWDOWN = 641.41
WINDOW = 504
BLOCKS = (60, 120)
PATHS_PER_BLOCK = 300
TRADER_SHARE = .8
EXTRA_SLIPPAGE = 6.0
OVERHEAD_PER_DAY = 157 * 12 / SESSIONS_PER_YEAR
REPLACEMENT_DELAY = 20
TIER_PROFILES = {"A": (5_000, 1.8), "B": (3_500, 1.3)}


def eod_drawdown(close, axis=0):
    equity = np.cumsum(close, axis=axis)
    return (np.maximum.accumulate(equity, axis=axis).clip(min=0) - equity).max(axis=axis)


def calibrated_v13(seed=13):
    rng = np.random.default_rng(seed)
    active = rng.choice(len(V13_DATES), V13_TRADE_COUNT, replace=False)
    trades = rng.standard_t(4, size=len(active))
    trades -= trades.mean()
    base = np.zeros(len(V13_DATES))
    base[active] = V13_NET / V13_TRADE_COUNT
    residual = np.zeros_like(base)
    residual[active] = trades
    hi = 1.
    while eod_drawdown(base + hi * residual) < V13_DRAWDOWN:
        hi *= 2
    lo = 0.
    for _ in range(60):
        guess = (lo + hi) / 2
        if eod_drawdown(base + guess * residual) < V13_DRAWDOWN:
            lo = guess
        else:
            hi = guess
    return base + hi * residual


def sleeve_proxy(mnq, tier, seed):
    annual_net, sharpe = TIER_PROFILES[tier]
    rng = np.random.default_rng(seed)
    active = rng.choice(len(mnq), V13_TRADE_COUNT, replace=False)
    mean = annual_net / SESSIONS_PER_YEAR
    base = np.zeros_like(mnq)
    base[active] = mean * len(mnq) / len(active)
    benchmark = mnq - mnq.mean()
    direction = benchmark[active] - benchmark[active].mean()
    direction /= np.linalg.norm(direction)
    noise = rng.standard_normal(len(active))
    noise -= noise.mean()
    noise -= (noise @ direction) * direction
    noise /= np.linalg.norm(noise)
    norm = mean * np.sqrt(SESSIONS_PER_YEAR * (len(mnq) - 1)) / sharpe
    aligned = (.2 * np.linalg.norm(benchmark) * norm - base @ benchmark) / (direction @ benchmark[active])
    orthogonal = np.sqrt(norm ** 2 - np.linalg.norm(base - mean) ** 2 - aligned ** 2)
    base[active] += aligned * direction + orthogonal * noise
    return base


def block_indices(length, seed=42):
    rng = np.random.default_rng(seed)
    return np.concatenate([
        (rng.integers(length - block + 1, size=(PATHS_PER_BLOCK, -(-2 * WINDOW // block), 1))
         + np.arange(block)).reshape(PATHS_PER_BLOCK, -1)[:, :2 * WINDOW]
        for block in BLOCKS
    ])


def adjust_closes(raw, *, live):
    positive = raw > 0
    net = np.where(positive & live, LIVE_HAIRCUT * raw, raw)
    return net - EXTRA_SLIPPAGE * (raw != 0)


def run_allocation(accounts, raw, indices, *, live):
    _validate_accounts(accounts)
    daily = np.column_stack([adjust_closes(raw[a.strategy], live=live) * a.contracts for a in accounts])
    close = daily[indices]
    state = _FlexState(len(indices), accounts)
    bust = np.zeros((2, len(indices)), dtype=bool)
    cash = np.zeros(len(indices))
    for day, pnl in enumerate(close.transpose(1, 0, 2)):
        breached, pay, amount = state.step(pnl, np.minimum(0, pnl), REPLACEMENT_DELAY)
        bust[day // WINDOW] |= breached.any(axis=1)
        if day >= WINDOW:
            cash += np.where(pay, amount * TRADER_SHARE, 0).sum(axis=1)
    dd = eod_drawdown(close.reshape(len(indices), 2, WINDOW, len(accounts)), axis=2).max(axis=2)
    return {
        "p95_eod_dd_startup": float(np.quantile(dd[:, 0], .95)),
        "p95_eod_dd_steady": float(np.quantile(dd[:, 1], .95)),
        "bust_startup": float(bust[0].mean()),
        "bust_steady": float(bust[1].mean()),
        "steady_usd_per_day": float(cash.mean() / WINDOW - OVERHEAD_PER_DAY),
    }


def study(seed=13):
    mnq = calibrated_v13(seed)
    raw = {"mnq": mnq}
    for tier in TIER_PROFILES:
        for symbol, offset in (("mgc", 101), ("mes", 102)):
            raw[f"{symbol}_{tier}"] = sleeve_proxy(mnq, tier, seed + offset)
    indices = block_indices(len(mnq))
    result = {}
    for size in (50_000, 150_000):
        mnq_only = (1, 1, 1, 1, 1) if size == 50_000 else (2, 1, 1, 1, 1)
        for tier, lots in [(None, mnq_only)] + [
            (tier, lots) for tier in TIER_PROFILES
            for lots in ((1, 1, 1), (2, 1, 1), (2, 2, 1), (2, 2, 2))
        ]:
            accounts = [Account(size, "mnq", "MNQ", lot, long_only=True) for lot in lots]
            key = f"{size}-{''.join(map(str, lots))}"
            if tier:
                accounts += [
                    Account(size, f"{symbol.lower()}_{tier}", symbol, 1, long_only=True)
                    for symbol in ("MGC", "MES")
                ]
                key += f"-{tier}"
            back = run_allocation(accounts, raw, indices, live=False)
            live = run_allocation(accounts, raw, indices, live=True)
            result[key] = {
                "back": back, "live": live,
                "passes_live_gates": (
                    max(live["p95_eod_dd_startup"], live["p95_eod_dd_steady"]) <= 1500 and
                    max(live["bust_startup"], live["bust_steady"]) <= .10
                ),
            }
    return {
        "seed": seed, "baseline": {
            "weekdays": len(mnq), "closes": int(np.count_nonzero(mnq)),
            "raw_net": float(mnq.sum()), "raw_eod_dd": float(eod_drawdown(mnq)),
            "daily_sd": float(mnq.std(ddof=1)),
        }, "allocations": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=13, help="synthetic input seed, not bootstrap seed")
    args = parser.parse_args()
    print(json.dumps(study(args.seed), indent=2))


if __name__ == "__main__":
    main()
