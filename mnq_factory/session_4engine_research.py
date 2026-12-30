"""Two-step V1.2 certification for the Databento release; never tune on OOS."""
import argparse
from datetime import date
import gzip
from hashlib import sha256
from io import StringIO
from itertools import takewhile
import json
from pathlib import Path

import pandas as pd

from .backtest import BacktestResult, Costs, backtest
from .data import session_dates
from .intraday import EXCHANGE_TZ, LocalFileProvider, fetch_intraday
from .metrics import (
    compare_periods, daily_returns, elapsed_years, parameter_plateau, parameter_variants,
    profit_factor, summarize_results, yearly_capital,
)
from .scorecard import score_results
from .strategies.session_4engine_arbiter import (
    Session4EngineArbiter, WINDOWS, _rth_exit_minutes, load_roll_blackouts,
)


START = date(2020, 1, 1)
IS_END = date(2023, 12, 31)
END = date(2026, 11, 26)
SPLIT = pd.Timestamp("2024-01-01")
COSTS = Costs()
CANDIDATES = (
    {"stop_atr": 1.5, "runner_atr": 2.5},
    {"stop_atr": 1.0, "runner_atr": 2.0},
    {"stop_atr": 2.0, "runner_atr": 3.0},
)


class ReleaseProvider(LocalFileProvider):
    def load(self, start: date, end: date) -> pd.DataFrame:
        # The release is sorted by UTC time. Don't parse any held-out prices
        # while selecting or testing the IS plateau.
        if end == IS_END:
            with gzip.open(self.path, "rt", encoding="utf-8") as stream:
                header = next(stream)
                rows = takewhile(lambda row: row[:10] < "2024-01-01", stream)
                raw = pd.read_csv(StringIO(header + "".join(rows)))
        else:
            raw = super().load(start, end)
        return raw.assign(source="Databento GLBX.MDP3 MNQ (release)", instrument_id=raw["symbol"])


def _data(root: Path, end: date) -> pd.DataFrame:
    return fetch_intraday(ReleaseProvider(root / "mnq_5m_2020_2026.csv.gz", "5m", "UTC"), START, end, "5m")


def _json(path: Path, payload: dict) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def _strategy(data: Path) -> Session4EngineArbiter:
    return Session4EngineArbiter(load_roll_blackouts(data / "mnq_roll_dates.csv"))


def _summary(result: BacktestResult, capital: pd.Series) -> dict:
    days = result.daily_pnl.index
    return {
        "start": days[0].date().isoformat(), "end": days[-1].date().isoformat(),
        "trades": len(result.trades), "net_usd": float(result.trades.net_pnl.sum()),
        "pf": profit_factor(result.trades.net_pnl),
        "annual_return": float(daily_returns(result, capital).sum() / elapsed_years(days)),
    }


def select(data: Path, freeze: Path) -> dict:
    if freeze.exists():
        raise ValueError("the IS selection ledger already exists")
    bars = _data(data, IS_END)
    strategy = _strategy(data)
    capital = yearly_capital(bars)
    ledger = []
    for params in CANDIDATES:
        outcome = backtest(bars, strategy.signals_for_costs(bars, params, COSTS), COSTS)
        ledger.append({"trial": len(ledger) + 1, "kind": "candidate", "params": params,
                       **_summary(outcome, capital)})
    chosen = max(ledger, key=lambda entry: (entry["pf"], entry["annual_return"]))
    params = chosen["params"]
    variants = parameter_variants(params, strategy.primary_params)
    if len(ledger) + len(variants) > 25:
        raise ValueError("IS trial cap exceeded")
    plateau = parameter_plateau(bars, strategy, COSTS, params, variants)
    for neighbor in plateau["neighbors"]:
        ledger.append({"trial": len(ledger) + 1, "kind": "plateau",
                       "params": neighbor["parameters"], "pf": neighbor["pf"]})
    record = {
        "selected_trial": chosen["trial"], "selected_params": params,
        "selection_rule": "highest IS PF, then highest IS annual return, then first recorded",
        "n": len(ledger), "trials": ledger, "plateau": plateau,
    }
    _json(freeze, record)
    return record


def _segment(result: BacktestResult, after: bool) -> BacktestResult:
    entry = result.trades.entry_date.dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    return BacktestResult(result.trades.loc[(entry >= SPLIT) == after],
                          result.daily_pnl.loc[(result.daily_pnl.index >= SPLIT) == after])


def _validate_trades(
    bars: pd.DataFrame, trades: pd.DataFrame, switches: pd.DatetimeIndex,
) -> None:
    entry = trades.entry_date.dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    exit_ = trades.exit_date.dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    cutoff = pd.Series(_rth_exit_minutes(session_dates(bars)), index=bars.index)
    deadlines = cutoff.reindex(pd.DatetimeIndex(trades.exit_date)).to_numpy()
    minutes = entry.dt.hour * 60 + entry.dt.minute
    for name, (first, last) in WINDOWS.items():
        if not minutes.loc[trades.engine == name].between(first + 5, last).all():
            raise ValueError(f"{name} fill outside the entry window")
    if (not entry.dt.normalize().equals(exit_.dt.normalize())
            or (exit_.dt.hour * 60 + exit_.dt.minute > deadlines).any()
            or trades.duplicated(["engine", "day"]).any()):
        raise ValueError("trade log violated the daily engine cap or the session flatten deadline")
    if (switches.searchsorted(trades.entry_date, side="right")
            != switches.searchsorted(trades.exit_date, side="right")).any():
        raise ValueError("a trade crossed an actual switch between contract symbols")


def _simulate(
    bars: pd.DataFrame, strategy: Session4EngineArbiter, params: dict,
    costs: Costs, switches: pd.DatetimeIndex,
) -> BacktestResult:
    decisions = strategy.arbitrate(bars, params, costs)
    result = backtest(bars, decisions.signals, costs)
    trades = result.trades
    owners = decisions.active_engine.shift().reindex(pd.DatetimeIndex(trades.entry_date))
    if owners.isna().any():
        raise ValueError("realized entry lacks arbiter ownership")
    trades["engine"] = owners.to_numpy()
    trades["day"] = trades.entry_date.dt.tz_convert(EXCHANGE_TZ).dt.date
    _validate_trades(bars, trades, switches)
    return result


def report(data: Path, freeze: Path, output: Path) -> dict:
    if output.exists():
        raise ValueError("the frozen holdout has already been evaluated at this output path")
    document = freeze.read_bytes()
    record = json.loads(document)
    params, plateau = record["selected_params"], record["plateau"]
    registered = record["n"] - plateau["neighbor_count"]
    if not 1 <= registered <= record["n"] <= 25 or record["n"] != len(record["trials"]):
        raise ValueError("invalid frozen trial ledger")
    strategy = _strategy(data)
    bars = _data(data, END)
    symbols = pd.read_csv(data / "mnq_5m_2020_2026.csv.gz", usecols=["ts", "symbol"])
    switches = pd.DatetimeIndex(pd.to_datetime(symbols.loc[symbols.symbol.ne(symbols.symbol.shift()), "ts"],
                                              utc=True))
    capital = yearly_capital(bars)
    baseline = _simulate(bars, strategy, params, COSTS, switches)
    stress = _simulate(bars, strategy, params, COSTS.doubled(), switches)
    before, after = _segment(baseline, False), _segment(baseline, True)
    before_summary = _summary(before, capital)
    selected = record["trials"][record["selected_trial"] - 1]
    if any(abs(before_summary[key] - selected[key]) > 1e-10
           for key in ("trades", "net_usd", "annual_return", "pf")):
        raise ValueError("frozen IS results changed when the holdout was appended")
    comparison = compare_periods(before_summary, _summary(after, capital))
    periods = (
        ("full", bars, baseline, stress),
        ("is", bars.loc[session_dates(bars) < SPLIT], before, _segment(stress, False)),
        ("oos", bars.loc[session_dates(bars) >= SPLIT], after, _segment(stress, True)),
    )
    reports = {}
    for name, segment, base, stressed in periods:
        segment = segment.copy(deep=False)
        segment.attrs["instrument_switches"] = int(
            ((switches[1:] > segment.index[0]) & (switches[1:] <= segment.index[-1])).sum()
        )
        metrics = summarize_results(segment, params, COSTS, base, stressed, registered, plateau, comparison)
        card = score_results(segment, strategy, COSTS, metrics)
        trades = base.trades
        engines = {
            engine: {"trades": int((trades.engine == engine).sum()),
                     "net_usd": round(float(trades.loc[trades.engine == engine, "net_pnl"].sum()), 2)}
            for engine in WINDOWS
        }
        reports[name] = {**card.to_dict(), "roll_gaps_in_pnl": False, "engines": engines}
    payload = {"freeze_sha256": sha256(document).hexdigest(), "reports": reports}
    _json(output, payload)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("select", "report"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--freeze", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.stage == "select":
        record = select(args.data_dir, args.freeze)
        print(f"IS frozen: N={record['n']}, parameters={record['selected_params']}")
    else:
        if args.output is None:
            parser.error("report requires --output")
        payload = report(args.data_dir, args.freeze, args.output)
        print(f"V1.2 full-period verdict: {payload['reports']['full']['verdict']}")


if __name__ == "__main__":
    main()
