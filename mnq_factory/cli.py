import argparse
from datetime import date
import json
from pathlib import Path

from .backtest import Costs
from .contracts import CONTRACTS, get_contract
from .data import fetch_bars, fetch_mgc_bars
from .intraday import INTRADAY_PROVIDERS, INTRADAY_TIMEFRAMES, MINUTES, ProviderOptions, fetch_intraday
from .scorecard import QCReproduction, score
from .strategies import BaselineDonchian
from .strategy import get_strategy, load_strategy


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Score a fixed one-contract futures strategy.")
    parser.add_argument("--contract", type=str.upper, choices=tuple(sorted(CONTRACTS)), default="MNQ",
                        help="futures contract specification (default: MNQ)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--strategy", help="registered strategy name (default: baseline_donchian)")
    selection.add_argument("--strategy-spec", help="external plugin module:ClassName")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2016, 1, 1),
                        help="start date at a calendar year boundary (default: 2016-01-01)")
    parser.add_argument("--end", type=date.fromisoformat, default=date(2025, 12, 31),
                        help="inclusive end date (default: 2025-12-31)")
    parser.add_argument("--timeframe", type=str.lower, choices=("1d", *INTRADAY_TIMEFRAMES), default="1d")
    parser.add_argument("--provider", choices=("yahoo", *INTRADAY_PROVIDERS),
                        help="Yahoo by default for 1d; choose an intraday provider explicitly")
    parser.add_argument("--data-file", type=Path, help="CSV or Parquet for the local provider")
    parser.add_argument("--data-timeframe", type=str.lower, choices=tuple(MINUTES),
                        help="bar interval of the local file (default: 1m)")
    parser.add_argument("--data-timezone", help="timezone of naive local timestamps (default: America/New_York)")
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache"))
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--trials", type=int, help="all prior TV/Python trials including this baseline, excluding this run's grid")
    parser.add_argument("--commission", type=float, default=None,
                        help="commission per side in USD (defaults to contract spec)")
    parser.add_argument("--slippage-ticks", type=float, default=None,
                        help="slippage ticks per side (defaults to contract spec)")
    parser.add_argument("--in-sample-fraction", type=float, default=0.7)
    parser.add_argument("--qc", type=float, nargs=3, metavar=("COUNT_DIFF", "NET_DIFF", "SAME_DIR"),
                        help="externally verified QC trade count difference, profit difference and same-direction fill fractions")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--md-out", type=Path)
    args = parser.parse_args(argv)
    try:
        if (args.start.month, args.start.day) != (1, 1):
            raise ValueError("start must be January 1 to compute the first year's benchmark B")
        if args.trials is not None and args.trials < 1:
            raise ValueError("registered trials must be a positive integer")
        strategy = (
            load_strategy(args.strategy_spec) if args.strategy_spec
            else get_strategy(args.strategy or BaselineDonchian.name)
        )
        contract = get_contract(args.contract)
        costs = Costs.for_contract(contract, args.commission, args.slippage_ticks)
        qc = QCReproduction(*args.qc) if args.qc is not None else None
        options = ProviderOptions(None if args.no_cache else args.cache_dir,
                                  args.data_file, args.data_timeframe, args.data_timezone,
                                  contract.symbol)
        if args.timeframe == "1d":
            if args.provider not in (None, "yahoo") or options.has_file_options:
                raise ValueError("1d uses the Yahoo provider without file options")
            bars = (
                fetch_mgc_bars(args.start, args.end, options.cache_dir)
                if contract.symbol == "MGC"
                else fetch_bars(args.start, args.end, options.cache_dir)
            )
        else:
            if args.provider not in INTRADAY_PROVIDERS:
                supported = ", ".join(INTRADAY_PROVIDERS)
                raise ValueError(f"intraday requires an explicit --provider ({supported})")
            provider = INTRADAY_PROVIDERS[args.provider](options)
            bars = fetch_intraday(provider, args.start, args.end, args.timeframe)
        card = score(bars, strategy, costs, args.trials, args.in_sample_fraction, qc)
        markdown = card.format_markdown()
        if args.md_out:
            args.md_out.write_text(markdown, encoding="utf-8")
        if args.json_out:
            args.json_out.write_text(
                json.dumps(card.to_dict(), indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                encoding="utf-8",
            )
    except (AttributeError, ImportError, TypeError, ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    print(markdown, end="")


if __name__ == "__main__":
    main()
