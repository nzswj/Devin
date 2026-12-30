from dataclasses import dataclass
from datetime import date
import math

import pandas as pd

from .backtest import Costs
from .data import contract_switches, session_dates
from .metrics import calculate_metrics, is_passes_redlines
from .strategy import Strategy


@dataclass(frozen=True)
class QCReproduction:
    trade_count_difference: float
    net_profit_difference: float
    same_direction_fills: float

    def __post_init__(self) -> None:
        for value in (self.trade_count_difference, self.net_profit_difference, self.same_direction_fills):
            if not math.isfinite(value) or value < 0:
                raise ValueError("QC fractions must be finite and nonnegative")
        if self.same_direction_fills > 1:
            raise ValueError("QC same-direction fraction cannot exceed 1")

    @property
    def passes(self) -> bool:
        return (
            self.trade_count_difference <= 0.05
            and self.net_profit_difference <= 0.15
            and self.same_direction_fills >= 0.90
        )


def _ge(value, limit):
    return value is not None and value >= limit


def _status(redline, target, champion, close):
    if redline:
        return "redline"
    if target and champion:
        return "champion"
    if target:
        return "pass"
    return "borderline" if close else "below"


def _minimum(value, redline, target, champion):
    return _status(
        not _ge(value, redline), _ge(value, target), _ge(value, champion), _ge(value, 0.95 * target)
    )


def _maximum(value, redline, target, champion):
    return _status(value > redline, value <= target, value <= champion, value <= 1.05 * target)


def evaluate(metrics: dict, qc: QCReproduction | None = None) -> tuple[dict, dict, str]:
    m = metrics
    plateau, oos, trimmed = m["plateau"], m["oos"], m["trimmed"]
    after = oos["out_of_sample"]
    before = oos.get("in_sample")
    is_blocked = oos.get("is_gate_passed") is False or (
        before is not None and not is_passes_redlines(before)[0]
    )
    plateau_pass = _ge(plateau["fraction_pf_130"], 0.7) and not plateau["isolated"]
    oos_pass = _ge(oos["pf_retention"], 0.7) and _ge(oos["return_retention"], 0.7)

    rows = {
        "annual_return": _minimum(m["annual_return"], 0.18, 0.22, 0.35),
        "max_drawdown": _maximum(m["max_drawdown"], 0.22, 0.20, 0.15),
        "return_drawdown": _minimum(m["return_drawdown"], 1.0, 1.3, 2.0),
        "profit_factor": _status(
            m["pf"] < 1.45,
            m["pf"] >= 1.60 and m["stress_pf"] >= 1.35,
            m["pf"] >= 1.80 and m["stress_pf"] >= 1.50,
            m["pf"] >= 1.60 * 0.95 and m["stress_pf"] >= 1.35 * 0.95,
        ),
        "sharpe": _minimum(m["sharpe"], 0.8, 1.0, 1.3),
        "dsr": _minimum(m["dsr"], 0.50, 0.80, 0.95),
        "recovery": _maximum(m["recovery_days"], 300, 180, 120),
        "trade_expectancy": _minimum(m["trade_cost_multiple"], 3, 4, 6),
        "sample": _status(
            m["trade_count"] < 200 or m["years_elapsed"] < 3,
            m["trade_count"] >= 250 and m["years_elapsed"] >= 5 and m["includes_2020_and_2022"],
            m["trade_count"] >= 300 and m["worst_year_return"] >= -0.15,
            m["trade_count"] >= 250 * 0.95 and m["years_elapsed"] >= 5 * 0.95 and m["includes_2020_and_2022"],
        ),
        "annual_stability": _status(
            m["consecutive_losing_years"] >= 2 or m["without_best_year"] <= 0,
            m["profitable_year_fraction"] >= 0.7,
            m["profitable_year_fraction"] >= 0.8 and m["worst_year_return"] >= 0,
            m["profitable_year_fraction"] >= 0.7 * 0.95,
        ),
        "plateau": _status(
            plateau["isolated"], plateau_pass,
            _ge(plateau["fraction_pf_140"], 0.8) and plateau["no_axial_cliff"], False,
        ),
        "oos": _status(
            is_blocked or after is None or after["pf"] < 1 or after["annual_return"] <= 0,
            oos_pass,
            oos_pass and qc is not None and qc.passes,
            _ge(oos["pf_retention"], 0.7 * 0.95) and _ge(oos["return_retention"], 0.7 * 0.95),
        ),
    }
    gates = {
        "1_cost_doubling": "pass" if m["stress_pf"] >= 1.30 and m["stress_net_usd"] > 0 else "fail",
        "2_trim_winners": "pass" if trimmed["pf"] >= 1.10 and trimmed["net_usd"] > 0 else "fail",
        "3_normalization": "pass",
        "4_qc_reproduction": "pending" if qc is None else ("pass" if qc.passes else "fail"),
        "5_single_contract": "pass",
        "6_parameter_plateau": "pass" if plateau_pass else "fail",
        "7_registered_trials": "pass" if _ge(m["total_trials"], 1) else "fail",
    }
    states = list(rows.values())
    if (
        "fail" in gates.values() or "redline" in states or "below" in states
        or states.count("borderline") > 1 or rows["return_drawdown"] == "borderline"
    ):
        verdict = "淘汰"
    elif all(state == "champion" for state in states) and all(gate == "pass" for gate in gates.values()):
        verdict = "王牌"
    else:
        verdict = "达标"
    return rows, gates, verdict


METRIC_LABELS = {
    "annual_return": ("Annualized net return (simple)", "≥ 22% (monthly ≥ 1.8%)", "≥ 35% (monthly ≥ 2.9%)"),
    "max_drawdown": ("Maximum drawdown", "≤ 20%", "≤ 15%"),
    "return_drawdown": ("Return / drawdown", "≥ 1.30", "≥ 2.00"),
    "profit_factor": ("Profit factor", "≥ 1.60; 2× ≥ 1.35", "≥ 1.80; 2× ≥ 1.50"),
    "sharpe": ("Daily-equity Sharpe", "≥ 1.00", "≥ 1.30"),
    "dsr": ("Deflated Sharpe", "≥ 0.80", "≥ 0.95"),
    "recovery": ("Longest recovery (calendar days)", "≤ 180", "≤ 120"),
    "trade_expectancy": ("Mean trade net / round-trip cost", "≥ 4×", "≥ 6×"),
    "sample": ("Sample and regime coverage", "≥ 250 trades, ≥ 5 years, includes 2020 and 2022", "≥ 300 trades, worst year ≥ −15%"),
    "annual_stability": ("Annual stability", "≥ 70% profitable, no consecutive losses", "≥ 80% profitable; worst year flat or better¹"),
    "plateau": ("±20% parameter plateau", "≥ 70% with PF ≥ 1.30", "≥ 80% with PF ≥ 1.40; no axial cliff"),
    "oos": ("Out-of-sample retention", "PF and annualized return each ≥ 70% of IS", "Same plus QC replication"),
}


def _number(value, fmt=".2f"):
    return "n/a" if value is None else format(value, fmt)


def _json_value(value):
    if isinstance(value, float) and math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(entry) for entry in value]
    return value


@dataclass(frozen=True)
class Scorecard:
    strategy: str
    start: date
    end: date
    bars: int
    sources: dict[str, int]
    costs: Costs
    metrics: dict
    metric_statuses: dict
    gates: dict
    verdict: str
    qc: QCReproduction | None
    timeframe: str = "1d"
    sessions: int | None = None
    filtered_out_of_session: int = 0
    instrument_switches: int | None = None

    def to_dict(self) -> dict:
        intraday = {}
        if self.timeframe != "1d":
            intraday = {
                "timeframe": self.timeframe,
                "sessions": self.sessions,
                "filtered_out_of_session": self.filtered_out_of_session,
                "instrument_switches": self.instrument_switches,
                "roll_jumps": self.instrument_switches,
                "roll_gaps_in_pnl": None if self.instrument_switches is None else False,
            }
        return _json_value({
            "strategy": self.strategy,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "bars": self.bars,
            "sources": self.sources,
            "costs": vars(self.costs),
            "metrics": self.metrics,
            "metric_statuses": self.metric_statuses,
            "gates": self.gates,
            "verdict": self.verdict,
            "qc": vars(self.qc) if self.qc is not None else None,
            **intraday,
        })

    def format_markdown(self) -> str:
        m = self.metrics
        plateau, oos, trimmed = m["plateau"], m["oos"], m["trimmed"]
        n = _number
        trial_count = m["total_trials"] if m["total_trials"] is not None else "unregistered"
        added_trials = (m["total_trials"] - m["registered_trials"] if m["registered_trials"] is not None
                        else plateau["neighbor_count"])
        sample = (f"{self.bars:,} daily bars" if self.timeframe == "1d" else
                  f"{self.bars:,} {self.timeframe} bars across {self.sessions:,} sessions")
        result = [
            f"# MNQ scorecard: `{self.strategy}` — **{self.verdict}**", "",
            f"{self.start} to {self.end} ({sample}). Sources: "
            + (", ".join(f"`{source}` × {count:,}" for source, count in self.sources.items()) or "not supplied")
            + ".",
            f"Fixed 1 contract; USD {self.costs.commission_per_side:.2f} commission and "
            f"{self.costs.slippage_ticks_per_side:g} tick(s) slippage per side; "
            f"net P&L USD {m['net_usd']:,.2f}.",
            "Parameters: " + (", ".join(f"`{k}={v}`" for k, v in m["parameters"].items()) or "none") + ".",
            "", "## Acceptance metrics", "",
            "| Metric | Result | 达标 | 王牌 | Status |",
            "|---|---|---|---|---|",
        ]
        if self.instrument_switches:
            result[3:3] = [
                f"Data: {self.instrument_switches:,} instrument switches. "
                "Roll gaps are excluded from execution P&L. "
                "Indicators use back-adjusted prices; execution and benchmark B use raw prices.", "",
            ]
        values = {
            "annual_return": f"{m['annual_return']:.2%} (monthly {m['monthly_return']:.2%})",
            "max_drawdown": f"{m['max_drawdown']:.2%}",
            "return_drawdown": n(m["return_drawdown"]),
            "profit_factor": f"{m['pf']:.2f} (2× {m['stress_pf']:.2f})",
            "sharpe": n(m["sharpe"]),
            "dsr": f"{n(m['dsr'], '.4f')} (N={trial_count})",
            "recovery": f"{m['recovery_days']} (open drawdown at end: {'yes' if m['underwater_at_end'] else 'no'})",
            "trade_expectancy": f"{n(m['trade_cost_multiple'])}× (USD {n(m['mean_trade_usd'])} net, USD {m['round_trip_usd']:.2f} cost)",
            "sample": f"{m['trade_count']} trades; {m['years_elapsed']:.2f} years; "
            f"2020 and 2022: {'yes' if m['includes_2020_and_2022'] else 'no'}; worst {m['worst_year_return']:.2%}",
            "annual_stability": f"{m['profitable_year_fraction']:.2%} profitable; "
            f"{m['consecutive_losing_years']} consecutive loss years; {m['without_best_year']:.2%} without best year",
            "plateau": f"{n(plateau['fraction_pf_130'], '.2%')} at PF ≥ 1.30; "
            f"{n(plateau['fraction_pf_140'], '.2%')} at PF ≥ 1.40; {plateau['neighbor_count']} neighbors",
            "oos": f"PF {n(oos['pf_retention'], '.2%')}; annualized return {n(oos['return_retention'], '.2%')}",
        }
        for key, (label, target, champion) in METRIC_LABELS.items():
            result.append(f"| {label} | {values[key]} | {target} | {champion} | {self.metric_statuses[key]} |")
        result.extend([
            "", "¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.",
            "", "## Hard gates", "", "| Gate | Status | Evidence |", "|---|---|---|",
        ])
        qc_detail = "Independent QuantConnect reproduction not run; Python screening only."
        if self.qc is not None:
            qc_detail = (
                f"Trade count difference {self.qc.trade_count_difference:.2%}; "
                f"net profit difference {self.qc.net_profit_difference:.2%}; "
                f"same-direction fills {self.qc.same_direction_fills:.2%}."
            )
        details = [
            ("Double costs", f"PF {m['stress_pf']:.2f}; net USD {m['stress_net_usd']:,.2f}."),
            ("Remove top 2% of trades (minimum 5 winners)", f"Removed {trimmed['removed']} "
             f"of {trimmed['requested']} requested; PF {trimmed['pf']:.2f}; net USD {trimmed['net_usd']:,.2f}."),
            ("No normalization inflation", "Yearly benchmark B and daily-equity Sharpe used."),
            ("Independent platform reproduction", qc_detail),
            ("Single contract before money management", "±1 or flat; no sizing or compounding. Live account capital not assessed."),
            ("Parameter plateau", f"Isolated: {'yes' if plateau['isolated'] else 'no'}; "
             f"neighbor pass rate {n(plateau['fraction_pf_130'], '.2%')}."),
            ("Register all trials", f"Input including baseline: {m['registered_trials'] or 'unregistered'}; "
             f"additional grid trials: {added_trials}; DSR N: {trial_count}."),
        ]
        for (key, status), (label, detail) in zip(self.gates.items(), details):
            result.append(f"| {key.split('_')[0]}. {label} | {status} | {detail} |")
        result.extend(["", "## Chronological holdout", "", "| Slice | Dates | Trades | PF | Annualized return |",
                       "|---|---|---:|---:|---:|"])
        for label, key in (("IS", "in_sample"), ("OOS", "out_of_sample")):
            if sample := oos[key]:
                result.append(f"| {label} | {sample['start']} to {sample['end']} | {sample['trades']} "
                              f"| {sample['pf']:.2f} | {sample['annual_return']:.2%} |")
            else:
                result.append(f"| {label} | Not available | — | — | — |")
        if failures := oos.get("is_redline_failures"):
            result.extend(["", "OOS blocked by IS redlines: " + ", ".join(failures) + "."])
        result.extend(["", "## Yearly benchmarks", "", "| Year | B (USD) | Net return / B |", "|---|---:|---:|"])
        for year in m["annual"]:
            result.append(f"| {year['year']} | {year['capital_usd']:,.2f} | {year['return']:.2%} |")
        result.extend(["", "This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.", ""])
        return "\n".join(result)


def score(
    bars: pd.DataFrame,
    strategy: Strategy,
    costs: Costs = Costs(),
    trials: int | None = None,
    in_sample_fraction: float = 0.7,
    qc: QCReproduction | None = None,
    *,
    bars_1m: pd.DataFrame | None = None,
) -> Scorecard:
    metrics = calculate_metrics(bars, strategy, costs, trials, in_sample_fraction, bars_1m=bars_1m)
    statuses, gates, verdict = evaluate(metrics, qc)
    sources = bars["source"].value_counts().to_dict() if "source" in bars else {}
    sessions = session_dates(bars)
    switches = contract_switches(bars)
    roll_jumps = int(switches.sum()) if switches is not None else None
    return Scorecard(
        strategy.name, sessions[0].date(), sessions[-1].date(), len(bars), sources,
        costs, metrics, statuses, gates, verdict, qc,
        bars.attrs.get("timeframe", "intraday") if "session" in bars else "1d",
        sessions.nunique(), bars.attrs.get("filtered_out_of_session", 0),
        roll_jumps,
    )
