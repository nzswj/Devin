"""One-strategy-per-account Monte Carlo for Tradeify Select Flex Sim Funded."""

from dataclasses import dataclass
import argparse
import json

import numpy as np
import pandas as pd


LIVE_HAIRCUT = 0.65
LOCKED_FLOOR = 100.0
TRADER_SHARE = 0.9
WINNING_DAYS = 5
SESSIONS_PER_YEAR = 252


@dataclass(frozen=True)
class SelectFlex:
    drawdown: int
    starting_micros: int
    winning_day: int
    payout_cap: int


RULES = {50_000: SelectFlex(2_000, 20, 150, 2_500),
         150_000: SelectFlex(4_500, 30, 250, 4_500)}
GROUP = {"MNQ": "equity", "MES": "equity", "MGC": "metals"}


@dataclass(frozen=True)
class Account:
    size: int
    strategy: str
    symbol: str
    contracts: int
    long_only: bool = False


def _validate_accounts(accounts, *, check_directions=True):
    if not 1 <= len(accounts) <= 5:
        raise ValueError("portfolio must contain 1–5 funded accounts")
    strategies = {}
    for account in accounts:
        if account.size not in RULES or account.symbol not in GROUP:
            raise ValueError("supported accounts are 50K/150K Select Flex with MNQ, MES or MGC")
        if type(account.contracts) is not int or not 1 <= account.contracts <= RULES[account.size].starting_micros:
            raise ValueError("contract quantity must be an integer within the starting account limit")
        if not isinstance(account.strategy, str) or not account.strategy:
            raise ValueError("each account must have exactly one named strategy")
        spec = (account.symbol, account.long_only)
        if strategies.setdefault(account.strategy, spec) != spec:
            raise ValueError("copied strategies must use the same instrument and direction policy")
    if sum(a.contracts for a in accounts if a.symbol == "MNQ") > 6:
        raise ValueError("portfolio MNQ contract limit is 6")
    if check_directions:
        for group in set(GROUP.values()):
            members = [a for a in accounts if GROUP[a.symbol] == group]
            if len({a.strategy for a in members}) > 1 and not all(a.long_only for a in members):
                raise ValueError("different strategies in the same product group must be long-only")


def _session_arrays(accounts, history):
    if not isinstance(history.index, pd.DatetimeIndex) or (
        not history.index.is_monotonic_increasing or not history.index.is_unique or history.index.hasnans
    ):
        raise ValueError("history requires a unique, ascending trading-session date index")
    if not history.columns.is_unique:
        raise ValueError("history columns must be unique")
    columns = [f"{a.strategy}_{metric}" for a in accounts for metric in ("pnl", "low")]
    if missing := set(columns) - set(history):
        raise ValueError(f"missing strategy columns: {', '.join(sorted(missing))}")
    values = history[columns].to_numpy(dtype=float)
    pnl, low = values[:, ::2], values[:, 1::2]
    if not np.isfinite(values).all() or np.any(low > np.minimum(0, pnl)):
        raise ValueError("history must be finite and session lows cannot exceed min(0, session P&L)")
    scale = LIVE_HAIRCUT * np.array([a.contracts for a in accounts])
    return pnl * scale, low * scale


class _FlexState:
    def __init__(self, paths, accounts, *, v08_reserve=None):
        rules = [RULES[a.size] for a in accounts]
        self.drawdown, self.threshold, self.cap = (
            np.array([getattr(r, name) for r in rules])
            for name in ("drawdown", "winning_day", "payout_cap")
        )
        shape = (paths, len(accounts))
        self.balance = np.zeros(shape)
        self.floor = np.broadcast_to(-self.drawdown, shape).astype(float, copy=True)
        self.cycle_start = np.zeros(shape)
        self.wins = np.zeros(shape, dtype=int)
        self.paid_before = np.zeros(shape, dtype=bool)
        self.cooldown = np.zeros(shape, dtype=int)
        self.v08_reserve = v08_reserve

    def step(self, close, low, replacement_delay):
        active = self.cooldown == 0
        breached = active & (self.balance + low <= self.floor)
        trading = active & ~breached
        self.balance += np.where(trading, close, 0)
        self.floor = np.where(
            trading, np.minimum(LOCKED_FLOOR, np.maximum(self.floor, self.balance - self.drawdown)), self.floor
        )
        self.wins += trading & (close >= self.threshold)
        amount = np.minimum(self.balance / 2, self.cap)
        required_floor = np.maximum(self.floor, LOCKED_FLOOR)
        floor_limit = np.floor((self.balance - required_floor) * 100) / 100
        floor_limit = np.where(self.balance - floor_limit > required_floor, floor_limit, floor_limit - .01)
        amount = np.minimum(amount, floor_limit)
        if self.v08_reserve is not None:
            amount = np.minimum(amount, self.balance - LOCKED_FLOOR - self.v08_reserve)
        pay = (trading & (self.wins >= WINNING_DAYS) &
               (~self.paid_before | (self.balance > self.cycle_start)) &
               (amount > 0) & (self.balance - amount > required_floor))
        if self.v08_reserve is not None:
            pay &= (amount >= 250) & (self.paid_before | (self.balance >= self.drawdown + LOCKED_FLOOR))
        self.balance -= np.where(pay, amount, 0)
        self.floor[pay] = LOCKED_FLOOR
        self.wins[pay] = 0
        self.cycle_start[pay] = self.balance[pay]
        self.paid_before |= pay

        self.balance[breached] = self.cycle_start[breached] = 0
        self.floor = np.where(breached, -self.drawdown, self.floor)
        self.wins[breached] = 0
        self.paid_before[breached] = False
        self.cooldown = np.where(breached, replacement_delay, np.maximum(self.cooldown - 1, 0))
        return breached, pay, amount


def simulate(accounts, history, *, paths=10_000, warmup=252, sessions=1260,
             block=5, replacement_delay=20, replacement_fee=0.0, seed=42):
    """Bootstrap joint session P&L; amounts are USD per market session.

    Input columns are <strategy>_pnl (net close) and <strategy>_low (minimum
    intraday net equity change versus the opening balance), for one micro.
    Same-strategy accounts copy the same path, not independent draws.
    The input owner must verify claimed long-only/flat-at-close behavior.
    """
    accounts = tuple(accounts)
    _validate_accounts(accounts)
    pnl, low = _session_arrays(accounts, history)
    if not (paths > 0 and sessions >= SESSIONS_PER_YEAR and warmup >= 0 and
            1 <= block <= len(history) and replacement_delay >= 0 and
            np.isfinite(replacement_fee) and replacement_fee >= 0):
        raise ValueError("invalid simulation horizon, block, path count or replacement assumptions")

    shape = (paths, len(accounts))
    state = _FlexState(paths, accounts)
    cash = np.zeros(shape)
    payouts = np.zeros(shape, dtype=int)
    busts = np.zeros(shape, dtype=int)
    year_bust = np.zeros(shape, dtype=bool)
    rng = np.random.default_rng(seed)

    for day in range(warmup + sessions):
        offset = day % block
        if offset == 0:
            start = rng.integers(0, len(history) - block + 1, size=paths)
        breached, pay, amount = state.step(pnl[start + offset], low[start + offset], replacement_delay)

        if day >= warmup:
            cash += np.where(pay, amount * TRADER_SHARE, 0)
            payouts += pay
            busts += breached
            if day < warmup + SESSIONS_PER_YEAR:
                year_bust |= breached

    def summary(cash, payouts, busts, year_bust):
        return {
            "payout_usd_per_day": float(cash.mean() / sessions),
            "after_replacement_fees_usd_per_day": float((cash - replacement_fee * busts).mean() / sessions),
            "payouts_per_year": float(payouts.mean() * SESSIONS_PER_YEAR / sessions),
            "mean_payout_usd": float(cash.sum() / payouts.sum()) if payouts.any() else None,
            "busts_per_year": float(busts.mean() * SESSIONS_PER_YEAR / sessions),
            "probability_any_bust_in_first_measured_year": float(year_bust.mean()),
        }

    return {
        "portfolio": summary(cash.sum(1), payouts.sum(1), busts.sum(1), year_bust.any(1)),
        "accounts": [
            summary(cash[:, i], payouts[:, i], busts[:, i], year_bust[:, i])
            for i in range(len(accounts))
        ],
    }


def _demo_history():
    rng = np.random.default_rng(7)
    pnl = rng.multivariate_normal(
        [12, 10, 9],
        np.diag([160, 115, 125]) @ np.array([[1, .05, .55], [.05, 1, .05], [.55, .05, 1]])
        @ np.diag([160, 115, 125]),
        size=2520,
    )
    low = np.minimum(pnl, 0) - rng.exponential([55, 40, 45], size=pnl.shape)
    return pd.DataFrame(
        {f"{strategy}_{metric}": values[:, i] for i, strategy in enumerate(("mnq", "mgc", "mes"))
         for metric, values in (("pnl", pnl), ("low", low))},
        index=pd.bdate_range("2000-01-03", periods=len(pnl)),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="use synthetic, non-accepted strategies")
    source.add_argument("--history", help="aligned long-only strategy CSV with a session date column")
    args = parser.parse_args()
    history = (_demo_history() if args.demo else
               pd.read_csv(args.history, index_col="session", parse_dates=["session"]))
    results = {}
    for size in RULES:
        for name, allocation in {
            "mnq_only": [("MNQ", q) for q in (2, 1, 1, 1, 1)],
            "mnq_core": [("MNQ", 2)] * 3,
            "split": [("MNQ", 2)] * 3 + [("MGC", 1), ("MES", 1)],
        }.items():
            accounts = [Account(size, symbol.lower(), symbol, q, long_only=True) for symbol, q in allocation]
            results[f"{len(accounts)}x{size}_{name}"] = simulate(accounts, history)
    print(json.dumps({"input": "synthetic" if args.demo else args.history, "results": results}, indent=2))


if __name__ == "__main__":
    main()
