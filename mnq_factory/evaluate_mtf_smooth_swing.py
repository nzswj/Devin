"""Reproduce the frozen Track 3 screening report (requires yfinance for hourly data)."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from .backtest import Costs, backtest
from .data import fetch_bars
from .intraday import LocalFileProvider, fetch_intraday
from .metrics import daily_returns, drawdown, elapsed_years, profit_factor, yearly_capital
from .scorecard import score
from .strategies import MTFSmoothSwing


DAILY_START = date(2016, 1, 1)
DAILY_END = date(2025, 12, 31)
HOURLY_START = date(2024, 8, 8)
HOURLY_END = date(2026, 12, 28)
REGISTERED_CONFIGURATIONS = 2


def _summary(bars, signals, capital, costs, start=None, end=None):
    prior_position = signals.shift(fill_value=0)
    bars, signals = bars.loc[start:end], signals.loc[start:end].copy()
    if start is not None and not signals.empty and prior_position.loc[signals.index[0]] != 0:
        signals.loc[~signals.eq(0).cummax()] = 0
    result = backtest(bars, signals, costs)
    returns = daily_returns(result, capital)
    depth, recovery, _ = drawdown(returns)
    return {
        "pf": profit_factor(result.trades.net_pnl),
        "annual": float(returns.sum() / elapsed_years(returns.index)),
        "trades": len(result.trades),
        "drawdown": depth,
        "recovery": recovery,
    }


def _walk_forward(bars, signals, capital, costs):
    for year in range(2020, 2026):
        train = _summary(bars, signals, capital, costs, end=f"{year - 1}-12-31")
        test = _summary(bars, signals, capital, costs, start=f"{year}-01-01", end=f"{year}-12-31")
        pf = f"{test['pf'] / train['pf']:.2%}" if train["pf"] > 0 else "n/a"
        annual = f"{test['annual'] / train['annual']:.2%}" if train["annual"] > 0 else "n/a"
        yield (f"| 2016–{year - 1} | {year} | {train['pf']:.2f} / {train['annual']:.2%} | "
               f"{test['pf']:.2f} / {test['annual']:.2%} | {pf} / {annual} | {test['trades']} |")


def _fetch_hourly():
    import yfinance as yf

    raw = yf.Ticker("NQ=F").history(period="730d", interval="60m", auto_adjust=False)
    if raw.empty:
        raise RuntimeError("Yahoo returned no NQ hourly history")
    et = raw.index.tz_convert("America/New_York")
    offset = et != et.floor("h")
    aligned = raw.loc[~offset].assign(source="Yahoo NQ=F 60m")
    with TemporaryDirectory() as directory:
        file = Path(directory) / "nq.csv"
        aligned.to_csv(file, index_label="timestamp")
        bars = fetch_intraday(LocalFileProvider(file, "60m"), HOURLY_START, HOURLY_END, "60m")
    return bars, len(raw), int(offset.sum())


def main():
    costs = Costs()
    strategy = MTFSmoothSwing()
    daily = fetch_bars(DAILY_START, DAILY_END)
    capital = yearly_capital(daily)
    params = strategy.default_params
    candidate = strategy.generate_signals(daily, params)
    short_variant = strategy.generate_signals(daily, dict(params, allow_short=1))
    card = score(daily, strategy, costs, trials=REGISTERED_CONFIGURATIONS)
    print(card.format_markdown())
    print("## Trial ledger and scope\n")
    print(
        "Two frozen hypotheses: long-only with bear-flat filter (baseline), and the same "
        "parameters with strict bear shorts enabled. No TV runs or searches beyond the "
        "mandatory plateau. The three distinct axes each have three points, so the plateau "
        "adds 26 noncenter parameter combinations; the total target of 15–25 is therefore "
        "exceeded (**final N = 28**). Stress, holdout, walk-forward, and hourly verification "
        "replay existing configurations without retuning.\n"
    )
    print("Yahoo daily data is a 60m/4H architecture fallback at 1D/4D, not evidence of "
          "five-year intraday performance. Yahoo continuous roll handling has not been "
          "independently reconciled. QC is not run.\n")
    print("## Frozen hypothesis comparison (daily fallback)\n")
    print("| Mode | Trades | PF | Annualized return | EOD drawdown | Recovery days |")
    print("|---|---:|---:|---:|---:|---:|")
    for label, signals in (("Long-only", candidate), ("Bidirectional", short_variant)):
        m = _summary(daily, signals, capital, costs)
        print(f"| {label} | {m['trades']} | {m['pf']:.2f} | {m['annual']:.2%} | "
              f"{m['drawdown']:.2%} | {m['recovery']} |")
    print("\n## Expanding walk-forward (frozen long-only parameters)\n")
    print("Each fold uses expanding history for indicator warm-up and holds parameters fixed; "
          "it starts the test year flat and skips any inherited trade until the next flat target. "
          "PF and annualized return retention targets are both 70%. These retrospective folds "
          "do not replace independent forward data.\n")
    print("| IS | OOS | IS PF / return | OOS PF / return | PF / return retention | OOS trades |")
    print("|---|---|---:|---:|---:|---:|")
    print("\n".join(_walk_forward(daily, candidate, capital, costs)))
    hourly, raw_count, offset_count = _fetch_hourly()
    signals = strategy.generate_signals(hourly, params)
    result = backtest(hourly, signals, costs)
    session = hourly["session"]
    benchmark_sample = hourly.loc[session >= "2025-01-01"]
    m = _summary(hourly, signals, yearly_capital(benchmark_sample), costs,
                 start=benchmark_sample.index[0])
    print("\n## True 60m/4H execution verification (not acceptance)\n")
    print(f"Yahoo returned {raw_count:,} NQ hourly rows. Excluded {offset_count} off-grid "
          "rows rather than relabeling them as 60m; incomplete Globex 4H buckets do not "
          "update the HTF regime. Hourly OHLC is not adjusted by yfinance. NQ index points "
          "use the MNQ multiplier.\n")
    print(f"Loaded {len(hourly):,} 60m bars across {session.nunique():,} sessions "
          f"({session.iloc[0].date()} to {session.iloc[-1].date()}); "
          f"{len(result.trades)} trades, PF {profit_factor(result.trades.net_pnl):.2f}. "
          f"Using 2025 onward for full start-of-year benchmarks, session-EOD drawdown "
          f"{m['drawdown']:.2%}, recovery {m['recovery']} days. "
          "This short verification history omits 2020 and 2022.\n")


if __name__ == "__main__":
    main()
