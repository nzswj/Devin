"""Screen eight clean-sheet G/I/N trials; certify only a locked IS survivor."""

from argparse import ArgumentParser
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, time, timezone
import gzip
from io import BytesIO
from itertools import takewhile
import json
import math
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.backtest import BacktestResult, Costs
from mnq_factory.data import contract_switches, session_dates
from mnq_factory.intraday import EXCHANGE_TZ, LocalFileProvider, fetch_intraday
from mnq_factory.metrics import (
    b_normalized_correlation, daily_returns, deflated_sharpe, is_passes_redlines, profit_factor,
    summarize_backtests, yearly_capital,
)
from mnq_factory.scorecard import Scorecard, _json_value, evaluate
from mnq_factory.strategies.gin_3engine_arbiter import FLATTEN_AT, G, I, N, GIN3EngineArbiter1m
from mnq_factory.trial_ledger import TrialLedger


DATA = Path("/home/ubuntu/data/mnq_databento")
LEDGER = DATA.parent / "mnq_trial_ledger.json"
REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave18_gin_3engine_arbiter_v12_scorecard.md"
IS = (date(2020, 1, 2), date(2023, 12, 29))
OOS = (date(2024, 1, 2), date(2026, 11, 27))
COSTS = Costs(commission_per_side=.62, slippage_ticks_per_side=1)
WAVE = "wave18-gin-3engine-arbiter"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 379, 8, 387
BARS = (
    ("annual_return", "Ann", .22, True, ".4%"),
    ("max_drawdown", "DD", .20, False, ".4%"),
    ("return_drawdown", "R/DD", 1.30, True, ".4f"),
    ("pf", "PF", 1.60, True, ".4f"),
    ("stress_pf", "2× PF", 1.35, True, ".4f"),
    ("sharpe", "Sharpe", 1., True, ".4f"),
    ("dsr", "DSR", .80, True, ".6f"),
    ("recovery_days", "Recovery d", 180, False, "d"),
    ("trade_cost_multiple", "Avg net/cost", 4., True, ".4f"),
    ("trade_count", "Trades", 250, True, "d"),
    ("profitable_year_fraction", "Winning years", .70, True, ".2%"),
)


def grid():
    base = GIN3EngineArbiter1m()
    return (
        base,
        replace(base, g_stop_atr=1.10, i_stop_atr=1.10, n_stop_atr=1.10),
        replace(base, g_stop_atr=1.65, i_stop_atr=1.65, n_stop_atr=1.65),
        replace(base, trail_atr_mult=1.50),
        replace(base, priority=(I, N, G)),
        replace(base, g_drive_atr=1.45, g_eff_min=.70),
        replace(base, i_nr_ratio=.48, i_exp_mult=1.35),
        replace(base, n_trend_atr=.75, n_pb_atr=.40),
    )


def history():
    # Only the prior registrations are reused; no Wave 17 signals or evaluation are called.
    from scripts import wave17_mtf_4sleeve_arbiter as prior

    register = prior.wave16._registration
    configs = prior.grid()
    winner = configs[1]
    return (
        *prior.history(),
        *(register(prior.WAVE, config, phase="sealed IS grid", trial=trial)
          for trial, config in enumerate(configs, 1)),
        *(register(prior.PLATEAU_WAVE, replace(winner, **{axis: round(getattr(winner, axis) * factor, 10)}),
                   phase="locked IS axial robustness", trial=2, axis=axis, factor=factor)
          for axis in winner.primary_params for factor in (.8, 1.2)),
    )


@dataclass(frozen=True)
class SealedISProvider:
    path: Path
    timeframe: str
    timezone: str = "UTC"

    def load(self, start, end):
        if (start, end) != IS:
            raise ValueError("sealed provider accepts only the fixed Wave 18 IS span")
        cutoff = datetime.combine(end, time(17), ZoneInfo(EXCHANGE_TZ)).astimezone(timezone.utc)
        boundary = cutoff.strftime("%Y-%m-%d %H:%M:%S").encode("ascii")
        with gzip.open(self.path, "rb") as source:
            header = next(source)
            if not header.startswith(b"ts,"):
                raise ValueError("expected Databento release timestamp as its first column")
            payload = header + b"".join(takewhile(lambda row: row[:19] < boundary, source))
        return pd.read_csv(BytesIO(payload)).assign(source="local OHLCV")


def _load(root, holdout=False):
    span = (IS[0], OOS[1]) if holdout else IS
    provider = LocalFileProvider if holdout else SealedISProvider
    frames = tuple(fetch_intraday(provider(root / f"mnq_{interval}_2020_2026.csv.gz", interval, "UTC"),
                                  *span, interval) for interval in ("1m", "5m"))
    for frame in frames:
        days = session_dates(frame)
        if (days[0].date(), days[-1].date()) != span:
            raise ValueError(f"expected sessions spanning {span[0]} to {span[1]}")
    with (root / "mnq_roll_dates.csv").open(encoding="utf-8") as source:
        next(source)
        next(source)
        rolls = tuple((pd.Timestamp(row.split(",", 1)[0]) + pd.offsets.BDay(0)).date()
                      for row in takewhile(lambda row: row[:10] <= span[1].isoformat(), source))
    return (*frames, rolls)


def _register(ledger, wave, limit, trial, config, **notes):
    ledger.record_wave(wave, config.name, 1, json.dumps(dict(trial=trial, parameters=asdict(config), **notes),
                                                       sort_keys=True), wave_limit=limit)


def is_failures(metrics):
    failures = dict.fromkeys(is_passes_redlines(metrics)[1])
    for key, _, threshold, minimum, _ in BARS:
        value = metrics[key]
        if pd.isna(value) or not (value >= threshold if minimum else value <= threshold):
            failures[key] = None
    if not metrics["includes_2020_and_2022"]:
        failures["regime_coverage"] = None
    if not metrics["stress_net_usd"] > 0:
        failures["stress_net_usd"] = None
    if not (metrics["trimmed"]["pf"] >= 1.10 and metrics["trimmed"]["net_usd"] > 0):
        failures["trim"] = None
    if (metrics["total_trials"] or 0) < LOCKED_M:
        failures["trial_ledger"] = None
    return list(failures)


def _replay(config, minutes, bars, rolls):
    signals = config.prepare(bars)
    return tuple(config.replay(minutes, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))


def _fmt(value, spec):
    return "—" if pd.isna(value) else format(value, spec)


def _row(values):
    return "| " + " | ".join(values) + " |"


def _cells(metrics):
    return [*(_fmt(metrics[key], spec) for key, _, _, _, spec in BARS),
            _fmt(metrics["trimmed"]["pf"], ".4f"), _fmt(metrics["trimmed"]["net_usd"], ".2f")]


def _json_block(value):
    return ["```json", json.dumps(_json_value(value), indent=2, allow_nan=False), "```"]


def _plateau(ledger, trial, config, minutes, bars, rolls):
    variants = [(axis, factor, replace(config, **{axis: round(getattr(config, axis) * factor, 10)}))
                for axis in config.primary_params for factor in (.8, 1.2)]
    rows = []
    for axis, factor, variant in variants:
        _register(ledger, PLATEAU_WAVE, len(variants), trial, variant, phase="locked IS axial robustness",
                  axis=axis, factor=factor)
        replay = variant.replay(minutes, variant.prepare(bars), rolls, COSTS)
        rows.append((axis, factor, profit_factor(replay.trades["net_pnl"])))
    above = sum(pf >= 1.30 for _, _, pf in rows)
    plateau = dict(neighbor_count=len(rows), fraction_pf_130=above / len(rows),
                   fraction_pf_140=sum(pf >= 1.40 for _, _, pf in rows) / len(rows),
                   isolated=not above, no_axial_cliff=above == len(rows))
    return plateau, rows


def _trade_days(result):
    local = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    return (local + pd.Timedelta(hours=6)).dt.normalize()


def _split(result, span):
    start, end = map(pd.Timestamp, span)
    mask = _trade_days(result).between(start, end)
    owners = tuple(np.asarray(result.trade_engines, dtype=str)[mask.to_numpy()])
    return BacktestResult(result.trades.loc[mask].reset_index(drop=True), result.daily_pnl.loc[start:end], owners)


def _correlation(result, capital):
    owners = pd.Series(result.trade_engines, index=result.trades.index, dtype=str)
    days = _trade_days(result)
    pnl = {name: result.trades["net_pnl"].where(owners.eq(name), 0).groupby(days).sum()
           .reindex(result.daily_pnl.index, fill_value=0) for name in (G, I, N)}
    np.testing.assert_allclose(sum(pnl.values()), result.daily_pnl, atol=1e-8)
    matrices = b_normalized_correlation(pnl, capital)
    lines = ["", "### Combined active-day B-normalized correlation", "",
             "Realized fills; pairwise sample includes days with nonzero P&L in either engine.",
             "Fills: " + ", ".join(f"{name} = {int(owners.eq(name).sum())}" for name in pnl) + "."]
    for key, label, spec in (("active_day", "Pearson r", ".6f"), ("active_day_counts", "Active days", "d")):
        lines.extend(("", _row([label, *pnl]), _row([":---", "---:", "---:", "---:"])))
        for name in pnl:
            lines.append(_row([name, *(_fmt(value, spec) for value in matrices[key].loc[name])]))
    return lines


def _tradeify(result):
    entered = result.trades["entry_date"].dt.tz_convert(EXCHANGE_TZ)
    exited = result.trades["exit_date"].dt.tz_convert(EXCHANGE_TZ)
    bad_exits = int(((exited.dt.time > FLATTEN_AT) | (entered.dt.date != exited.dt.date)).sum())
    balance = 50_000 + result.daily_pnl.cumsum()
    dd = balance.cummax().clip(lower=50_000) - balance
    return dict(passed=bool(dd.max() < 2_000 and bad_exits == 0), max_eod_dd_usd=float(dd.max()),
                max_eod_dd_day=dd.idxmax().date().isoformat(), eod_limit_usd=2_000,
                worst_day_usd=float(result.daily_pnl.min()), worst_day=result.daily_pnl.idxmin().date().isoformat(),
                late_or_overnight=bad_exits)


def _sample(metrics, span):
    return dict(metrics, start=str(span[0]), end=str(span[1]), trades=metrics["trade_count"])


def _certify(root, ledger, trial, config, before, baseline, capital_is, plateau):
    total = ledger.total_trials
    lock = ledger.path.with_name(ledger.path.name + ".wave18-oos-lock.json")
    with lock.open("x", encoding="utf-8") as file:
        json.dump(dict(trial=trial, parameters=asdict(config), cumulative_M=total, holdout=list(map(str, OOS))), file)
    minutes, bars, rolls = _load(root, holdout=True)
    capital = yearly_capital(minutes)
    pd.testing.assert_series_equal(capital.loc[capital_is.index], capital_is)
    combined = _replay(config, minutes, bars, rolls)
    for full, sealed in zip(combined, baseline):
        prefix = _split(full, IS)
        pd.testing.assert_frame_equal(prefix.trades, sealed.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, sealed.daily_pnl)
        if prefix.trade_engines != sealed.trade_engines:
            raise ValueError("full-history replay changed sealed IS trade ownership")
        trades = full.trades
        if not trades["side"].isin((-1, 1)).all() or (trades["entry_date"] < trades["exit_date"].shift()).any():
            raise ValueError("expected one fixed contract without overlapping fills")
    holdout = minutes.loc[minutes["session"].between(*map(pd.Timestamp, OOS))]
    if (session_dates(holdout)[0].date(), session_dates(holdout)[-1].date()) != OOS:
        raise ValueError("holdout does not span the locked dates")
    after = summarize_backtests(holdout, *(_split(result, OOS) for result in combined), COSTS, total, capital=capital)
    metrics = summarize_backtests(minutes, *combined, COSTS, total, capital=capital)
    metrics.update(parameters=asdict(config), registered_trials=LOCKED_M, plateau=plateau, oos=dict(
        in_sample=_sample(before, IS), out_of_sample=_sample(after, OOS), is_gate_passed=True,
        pf_retention=float(math.isinf(after["pf"])) if math.isinf(before["pf"]) else after["pf"] / before["pf"],
        return_retention=after["annual_return"] / before["annual_return"],
    ))
    states, gates, verdict = evaluate(metrics)
    python_passes = sum(state == "pass" for gate, state in gates.items() if gate != "4_qc_reproduction")
    tradeify = _tradeify(combined[0])
    sessions = session_dates(minutes)
    switches = contract_switches(minutes)
    card = Scorecard(config.name, sessions[0].date(), sessions[-1].date(), len(minutes),
                     minutes["source"].value_counts().to_dict(), COSTS, metrics, states, gates, verdict, None,
                     "1m", sessions.nunique(), minutes.attrs.get("filtered_out_of_session", 0),
                     int(switches.sum()) if switches is not None else None)
    return [
        "", f"## One locked OOS evaluation ({OOS[0]}–{OOS[1]})", "",
        "The same frozen parameters were evaluated at base and 2× costs; both IS prefixes reproduced.",
        f"Combined Python hard veto gates: {python_passes}/6 passed; QuantConnect not run.",
        "", card.format_markdown().replace("# MNQ scorecard:", "### Combined MNQ scorecard:", 1),
        "", "### OOS full-precision metrics", "", *_json_block(after),
        "", "### Tradeify 50K historical EOD check", "", *_json_block(tradeify),
        "This is an EOD trailing-drawdown and flat-time check, not an intraday liquidation model.",
        *_correlation(combined[0], capital),
    ]


def run(root, report, ledger):
    configs = grid()
    if len(configs) != N_WAVE or len(set(configs)) != N_WAVE:
        raise ValueError("expected eight distinct Wave 18 configurations")
    registrations = history()
    if sum(entry["trials"] for entry in registrations) != PRIOR_M:
        raise ValueError("historical trials must reconcile to M=379")
    ledger.seed_if_empty(registrations)
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE)
            or ledger.wave_trials("wave17-mtf-4sleeve-arbiter") != 8
            or ledger.wave_trials("wave17-mtf-4sleeve-arbiter-plateau") != 4):
        raise ValueError("expected intact M=379 history; Wave 18 cannot be replayed")
    minutes, bars, rolls = _load(root)
    for trial, config in enumerate(configs, 1):
        _register(ledger, WAVE, N_WAVE, trial, config, phase="sealed IS grid")
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 18 selection trials must reconcile to M=387")
    capital = yearly_capital(minutes)
    lines = [
        "# Wave 18 — clean-sheet G + I + N MNQ arbiter, V1.2", "",
        f"Sealed IS: {IS[0]}–{IS[1]}. N_wave = {N_WAVE}; cumulative M = {PRIOR_M} → {LOCKED_M}.",
        "Back-adjusted 5m signals; unified raw 1m magnifier; fixed one MNQ; $0.62 commission plus one tick per side.",
        "Annual B normalizes returns, drawdown and daily Sharpe. The 2% B cap limits initial stop distance, not gap losses.",
        "One shared loss halt; no new entries at or after 14:30 ET; 16:40 ET flat deadline.",
        "The five-year sample and OOS retention requirements cannot be established on four-year IS, "
        "so neither is credited at selection.", "",
        "## Registered IS trials", "",
        _row(["Trial", "Settings vs T01", *(label for _, label, *_ in BARS), "Trim PF", "Trim USD", "IS gate"]),
        _row(["---:", ":---", *(["---:"] * (len(BARS) + 2)), ":---"]),
        _row(["Gate", "—", *(("≥" if minimum else "≤") + _fmt(threshold, spec)
                             for _, _, threshold, minimum, spec in BARS), "≥1.10", ">0", "—"]),
    ]
    best = locked = None
    passes = 0
    for trial, config in enumerate(configs, 1):
        results = _replay(config, minutes, bars, rolls)
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = is_failures(metrics)
        verdict = ", ".join(failures) if failures else "Pass (pre-plateau)"
        changes = ", ".join(f"{key}={value}" for key, value in asdict(config).items()
                            if value != getattr(configs[0], key))
        lines.append(_row([f"T{trial:02d}", changes or "Base", *_cells(metrics), verdict]))
        candidate = (trial, config, metrics, results)
        if best is None or metrics["return_drawdown"] > best[2]["return_drawdown"]:
            best = candidate
        if not failures:
            passes += 1
            if locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]:
                locked = candidate
        print(f"T{trial:02d}/{N_WAVE} sealed IS: {verdict}", flush=True)
    trial, config, metrics, results = locked or best
    lines.extend(["", f"## T{trial:02d} — highest return/DD " + ("among IS survivors" if locked else "(diagnostic only)"),
                  "", f"{passes}/{N_WAVE} passed measurable pre-plateau IS bars and veto checks.",
                  "", "Full-precision settings and metrics:", "",
                  *_json_block(dict(parameters=asdict(config), metrics=metrics,
                                    redlines=is_passes_redlines(metrics)[1], is_gate_failures=is_failures(metrics)))])
    if locked is None:
        lines.extend(["", "**淘汰 — V1.2 IS gate failed. OOS remained sealed.**",
                      "No plateau, OOS, combined veto, correlation, Tradeify 50K, or QC evaluation was run."])
    else:
        plateau, neighbors = _plateau(ledger, trial, config, minutes, bars, rolls)
        total = ledger.total_trials
        if total != LOCKED_M + len(neighbors):
            raise ValueError("plateau registrations do not reconcile with the ledger")
        audited = dict(metrics, total_trials=total, dsr=deflated_sharpe(daily_returns(results[0], capital), total))
        failures = is_failures(audited)
        if plateau["isolated"] or plateau["fraction_pf_130"] < .70:
            failures.append("parameter_plateau")
        lines.extend(["", "## Locked IS ±20% axial plateau", "",
                      f"Cumulative M = {total}; audited IS DSR = {_fmt(audited['dsr'], '.6f')}.",
                      "", "| Axis | Factor | PF |", "|:---|---:|---:|",
                      *[f"| {axis} | {factor:g} | {pf:.6f} |" for axis, factor, pf in neighbors],
                      "", *_json_block(plateau)])
        if failures:
            lines.extend(["", "**淘汰 — audited IS gate failed; OOS remained sealed:** " + ", ".join(failures)])
        else:
            report.write_text("\n".join(lines) + "\n", encoding="utf-8")
            lines.extend(_certify(root, ledger, trial, config, audited, results, capital, plateau))
    output = "\n".join(lines) + "\n"
    report.write_text(output, encoding="utf-8")
    print(output, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    run(args.data, args.report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
