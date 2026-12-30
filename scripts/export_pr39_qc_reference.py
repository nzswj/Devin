"""Export the frozen PR #39 Trial 01 continuous replay (no parameter search)."""

from argparse import ArgumentParser
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import daily_returns, yearly_capital
from scripts import wave13_three_engine_arbiter as wave


def export(data_dir, output_dir):
    bars, rolls = wave._holdout_data(data_dir)
    wave._check_dates(bars, (wave.IS[0], wave.OOS[1]))
    result = wave.grid()[0].run(bars, rolls, wave.COSTS)
    trades = result.trades.rename(columns={
        "entry_date": "entry_time", "exit_date": "exit_time", "side": "direction",
        "gross_pnl": "gross_pnl_usd", "cost": "cost_usd", "net_pnl": "net_pnl_usd",
    })
    trades["direction"] = trades["direction"].map({1: "Long", -1: "Short"})
    trades["engine"] = result.trade_engines
    exits_et = trades["exit_time"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    trades["session_date"] = (exits_et + pd.Timedelta(hours=6)).dt.date
    for key in ("entry_time", "exit_time"):
        trades[key] = trades[key].dt.tz_convert("UTC")
    benchmark = yearly_capital(bars)
    returns = daily_returns(result, benchmark)
    cumulative = returns.cumsum()
    daily = pd.DataFrame({
        "date": returns.index.date, "year": returns.index.year,
        "benchmark_b": returns.index.year.map(benchmark),
        "daily_net_usd": result.daily_pnl,
        "daily_return_pct": 100 * returns,
        "cum_return_pct": 100 * cumulative,
        "drawdown_pct": 100 * (cumulative.cummax().clip(lower=0) - cumulative),
    })
    net = trades["net_pnl_usd"].sum()
    if (len(trades), len(daily), round(net, 2)) != (1155, 1787, 20553.17):
        raise ValueError("replay does not match the frozen Trial 01 reference")
    output_dir.mkdir(parents=True, exist_ok=True)
    trades.to_csv(output_dir / "trades_local_v12.csv", index=False)
    daily.to_csv(output_dir / "daily_equity_local_v12.csv", index=False)
    print(f"Exported {len(trades):,} trades, ${net:,.2f} net, {len(daily):,} sessions")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("/home/ubuntu/data/mnq_databento"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "reference_data")
    args = parser.parse_args()
    export(args.data_dir, args.output_dir)


if __name__ == "__main__":
    main()
