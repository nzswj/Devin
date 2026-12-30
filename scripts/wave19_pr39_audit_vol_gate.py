"""Audit the fixed Wave 13 baseline or certify a pre-registered Wave 19 candidate."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnq_factory.backtest import MULTIPLIER
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.metrics import drawdown, profit_factor, summarize_backtests, yearly_capital
from mnq_factory.strategies.three_engine_arbiter import FAMILIES, OPENING, ThreeEngineArbiter1m, expanding_vol_pause
from mnq_factory.trial_ledger import TrialLedger
from scripts import wave13_three_engine_arbiter as wave13


WAVE = "wave19-pr39-audit-vol-gate"
PLATEAU_WAVE = f"{WAVE}-plateau"
PRIOR_M, N_WAVE, LOCKED_M = 323, 4, 327
PUBLISHED_REPORT = Path(__file__).resolve().parents[1] / "docs" / "wave19_pr39_audit_vol_gate_scorecard.md"
LEDGER = wave13.LEDGER
COSTS, IS, OOS = wave13.COSTS, wave13.IS, wave13.OOS
TRIALS = (
    ("Expanding p90 vol pause (60 prior observations)", dict(vol_pause_expanding_pct=.90, vol_pause_min_obs=60)),
    ("Shorts require negative prior 20-session RTH trend", dict(short_require_downtrend=True)),
    ("Initial stop cap of 1.5% B", dict(max_stop_pct_of_b=.015)),
    ("Expanding p90 vol pause + short downtrend", dict(vol_pause_expanding_pct=.90, vol_pause_min_obs=60,
                                                     short_require_downtrend=True)),
)


def history():
    strategy = ThreeEngineArbiter1m.name
    return (
        *wave13.history(),
        dict(wave_id=wave13.WAVE, strategy=strategy, trials=10, notes="PR #39: ten sealed Wave 13 IS trials"),
        dict(wave_id=wave13.PLATEAU_WAVE, strategy=strategy, trials=12, notes="PR #39: twelve Trial 01 IS neighbors"),
    )


def is_report(rows):
    text = [
        "# Wave 19 — PR #39 drawdown audit and causal gates, V1.2",
        "",
        f"Sealed IS sessions: {IS[0]}–{IS[1]}; release holdout sessions: {OOS[0]}–{OOS[1]}. "
        "The release does not cover December 2026. Cumulative M: 323 → 327 before selection.",
        "",
        "The 1m Bar Magnifier fills one MNQ on raw prices; PR #15/17 signal on 15m and PR #36 on 5m. "
        "Costs: $0.62 and one tick per side. Yearly B and daily-equity Sharpe follow PR #39.",
        "",
        "The vol pause compares prior-closed RTH 20-day annualized realized vol to the expanding p90 "
        "of strictly earlier valid observations, without carrying forward a missing RTH close. "
        "Until 60 prior observations exist, or if vol is missing or "
        "equals the threshold, entries remain eligible. The short gate uses the prior-closed "
        "20-session adjusted RTH change divided by the raw starting close, so a future roll's "
        "additive adjustment cannot change the return. It blocks shorts on positive or zero return, "
        "allows them on negative or missing return, and leaves longs eligible. Both rules only mask "
        "new entries, not incumbent exits. The stop cap skips entries with initial stop distance "
        "strictly above 1.5% B; it does not move a stop.",
        "",
        "The 12 sealed screening bars are exactly Wave 13’s (including ≥200 trades). The full V1.2 "
        "≥250-trade/≥5-year sample bar, plateau and OOS retention are separate certification checks, "
        "not claims about the four-year IS slice.",
        "",
        "| Trial | Rule | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | "
        "Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |",
        "|---:|:---|" + "---:|" * len(wave13.IS_BARS) + ":---|",
        "| Gate | — | " + " | ".join(limit for _, limit, _, _, _ in wave13.IS_BARS) + " | — |",
    ]
    for trial, metrics, failures in rows:
        values = [wave13._number(metrics[key], fmt) for key, _, _, _, fmt in wave13.IS_BARS]
        verdict = "Fail: " + ", ".join(failures) if failures else "Pass"
        text.append("| " + " | ".join([f"{trial:02d}", TRIALS[trial - 1][0], *values, verdict]) + " |")
    return "\n".join(text) + "\n"


def run(root, report, ledger):
    ledger.seed_if_empty(history())
    if (ledger.total_trials != PRIOR_M or ledger.wave_trials(WAVE) or ledger.wave_trials(PLATEAU_WAVE)):
        raise ValueError("expected the intact M=323 ledger; Wave 19 must not be replayed")
    configs = tuple(replace(ThreeEngineArbiter1m(), **params) for _, params in TRIALS)
    if len(set(configs)) != N_WAVE or len(configs) != N_WAVE:
        raise ValueError("expected four distinct Wave 19 trials")
    minutes, rolls = wave13.wave12.load(root)
    wave13._check_dates(minutes, IS)
    capital = yearly_capital(minutes)
    signals = configs[0].prepare(minutes)

    for trial, (config, (rule, _)) in enumerate(zip(configs, TRIALS), 1):
        notes = dict(phase="sealed IS grid", trial=trial, rule=rule, parameters=asdict(config))
        ledger.record_wave(WAVE, config.name, 1, json.dumps(notes, sort_keys=True), wave_limit=N_WAVE)
    if ledger.total_trials != LOCKED_M:
        raise ValueError("Wave 19 IS trial registrations do not reconcile")

    rows, locked = [], None
    for trial, config in enumerate(configs, 1):
        results = tuple(config.replay(minutes, signals, rolls, cost) for cost in (COSTS, COSTS.doubled()))
        metrics = summarize_backtests(minutes, *results, COSTS, LOCKED_M, capital=capital)
        failures = wave13.is_failures(metrics)
        rows.append((trial, metrics, failures))
        if not failures and (locked is None or metrics["return_drawdown"] > locked[2]["return_drawdown"]):
            locked = trial, config, metrics, results
        print(f"Completed sealed IS trial {trial:02d}/{N_WAVE}: {'Fail' if failures else 'Pass'}", flush=True)
    text = is_report(rows)
    if locked is None:
        text += ("\n**淘汰 — 0/4 passed IS. No Wave 19 OOS evaluation.** Plateau, combined Python hard gates, "
                 "family correlations, Tradeify 50K and QuantConnect were not evaluated. M remains 327.\n")
    else:
        report.write_text(text, encoding="utf-8")
        text += wave13._certification(
            root, ledger, *locked, minutes, rolls, selection_m=LOCKED_M, wave_id=WAVE,
            axes=wave13.AXES, plateau_wave=PLATEAU_WAVE,
        )
    report.write_text(text, encoding="utf-8")
    print(text, end="", flush=True)


def _table(headers, rows):
    return [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *["| " + " | ".join(str(value) for value in row) + " |" for row in rows],
    ]


def _sessions(timestamps):
    local = timestamps.dt.tz_convert(EXCHANGE_TZ).dt.tz_localize(None)
    return (local + pd.Timedelta(hours=6)).dt.normalize()


def _trade_frame(result):
    trades = result.trades.assign(engine=list(result.trade_engines), session=_sessions(result.trades.exit_date))
    if not _sessions(trades.entry_date).equals(trades.session):
        raise ValueError("cross-session trades require bar-level attribution")
    trades["family"] = trades.engine.map({engine: family for family, engines in FAMILIES.items() for engine in engines})
    trades["direction"] = trades.side.map({1: "Long", -1: "Short"})
    if trades[["family", "direction"]].isna().any().any():
        raise ValueError("every baseline trade must have a known family and direction")
    return trades


def _drawdown_episodes(returns):
    equity = returns.cumsum()
    peak_date = trough_date = equity.index[0] - pd.Timedelta(days=1)
    peak = trough = 0.
    episodes = []
    for day, value in equity.items():
        if value >= peak:
            if trough < peak:
                episodes.append((peak_date, trough_date, peak, trough, day))
            peak_date = trough_date = day
            peak = trough = value
        elif value < trough:
            trough_date, trough = day, value
    if trough < peak:
        episodes.append((peak_date, trough_date, peak, trough, None))
    return sorted(episodes, key=lambda row: row[2] - row[3], reverse=True)


def _attribution(label, result, capital, continuous_equity):
    trades = _trade_frame(result)
    dollars = result.daily_pnl
    basis = pd.Series(dollars.index.year.map(capital), index=dollars.index)
    returns = dollars / basis
    episodes = _drawdown_episodes(returns)
    peak, trough, peak_equity, trough_equity, recovery = episodes[0]
    window = (dollars.index > peak) & (dollars.index <= trough)
    depth = peak_equity - trough_equity
    np.testing.assert_allclose(depth, drawdown(returns)[0], atol=1e-12)
    text = [
        f"### {label} — drawdown and attribution",
        "",
        f"Largest drawdown: **{peak.date()} → {trough.date()}**, {peak_equity:+.8%} → {trough_equity:+.8%} "
        f"of slice B-normalized equity; **{depth:.8%}** depth and **${dollars[window].sum():+,.5f}** "
        f"P&L. Peak to trough: {(trough - peak).days} days. "
        f"{f'Recovered {recovery.date()}, {(recovery - peak).days} days after the peak.' if recovery is not None else 'Unrecovered.'}",
        f"Continuous baseline equity on the same dates: {continuous_equity.get(peak, 0):+.8%} → "
        f"{continuous_equity.loc[trough]:+.8%}.",
        "",
        "Attribution uses executed trades within the arbiter, not isolated sleeve replays. Contribution "
        "and clipped period P&L exclude the peak session and include the trough session.",
        "",
    ]
    sides = ("Long", "Short")
    partitions = [
        [("Portfolio", trades)],
        [(family, trades.loc[trades.family.eq(family)]) for family in FAMILIES],
        [(side, trades.loc[trades.direction.eq(side)]) for side in sides],
        [(f"{family} {side}", trades.loc[trades.family.eq(family) & trades.direction.eq(side)])
         for family in FAMILIES for side in sides],
    ]
    rows, daily = [], {}
    for partition in partitions:
        for name, group in partition:
            pnl = group.groupby("session").net_pnl.sum().reindex(dollars.index, fill_value=0.)
            daily[name] = pnl / basis
            own = daily[name]
            win_rate = f"{group.net_pnl.gt(0).mean():.5%}" if len(group) else "—"
            pf = f"{profit_factor(group.net_pnl):.5f}" if len(group) else "—"
            rows.append((name, len(group), win_rate, f"{pnl.sum():+,.5f}", f"{own.sum():+.5%}", pf,
                         f"{drawdown(own)[0]:.5%}", f"{pnl[window].sum():+,.5f}", f"{own[window].sum() * 100:+.5f}",
                         f"{-own[window].sum() / depth:.5%}"))
        np.testing.assert_allclose(sum(daily[name] for name, _ in partition), returns, atol=1e-10)
    text += _table(("Partition", "Trades", "Win rate", "Net USD", "Net %B", "PF", "Own max DD %B",
                    "DD window USD", "DD window pp", "Share of loss"), rows)
    breakdown = pd.DataFrame({"USD": dollars, "Total": returns * 100,
                              **{name: daily[name] * 100 for name in (*FAMILIES, *sides)}}).loc[window]
    for freq, title in (("M", "Month"), ("Q", "Quarter")):
        values = breakdown.groupby(breakdown.index.to_period(freq)).sum()
        text += ["", *_table((title, "USD", "Total pp", *(f"{name} pp" for name in (*FAMILIES, *sides))),
                             ((period, *(f"{value:+.5f}" for value in row)) for period, row in values.iterrows()))]
    if label == "OOS":
        largest = episodes[:5]
        open_episodes = [episode for episode in episodes if episode[-1] is None and episode not in largest]
        text += ["", f"Largest OOS episodes (plus the unrecovered episode, if separate; {len(episodes)} total):", "",
                 *_table(("Peak", "Trough", "Depth", "Recovered", "Days to recovery or cutoff"), (
                     (p.date(), t.date(), f"{hi - lo:.8%}", r.date() if r is not None else "Open",
                      ((r if r is not None else returns.index[-1]) - p).days)
                     for p, t, hi, lo, r in (*largest, *open_episodes)))]
    return text


def _is_diagnostics(sealed, signals, capital):
    trades = _trade_frame(sealed)
    regimes = signals.regimes
    vol = regimes.ann_vol20_observation
    pause = expanding_vol_pause(vol, .90, 60)
    eligible = vol.expanding(min_periods=60).quantile(.90).shift().where(vol.notna())
    trend = trades.session.map(regimes.trend_return)
    valid_shorts = trades.side.eq(-1) & trend.notna()
    risk = pd.Series(np.nan, index=trades.index)
    for name, group in trades.groupby("engine"):
        n = 5 if name == OPENING else 15
        decisions = group.entry_date.dt.floor(f"{n}min") - pd.Timedelta(minutes=n)
        order = signals.orders[name]
        np.testing.assert_array_equal(order.entries.reindex(decisions), group.side)
        risk.loc[group.index] = order.risk_points.reindex(decisions).to_numpy()
    if risk.isna().any():
        raise ValueError("each executed trade must have an initial risk")
    stop_pct = (risk * MULTIPLIER / trades.session.dt.year.map(capital)).rename("Initial stop %B")
    stats = (
        ("Prior 20-day annualized vol", vol),
        ("Prior 20-session signed RTH return", regimes.trend_return),
        ("Initial stop %B (executed entries)", stop_pct),
    )
    return [
        "### IS-only gate diagnostics", "",
        *_table(("Feature", "N", "p10", "p25", "p50", "p75", "p90", "p95", "p99"),
                ((label, series.count(), *(f"{series.quantile(p):.5%}" for p in (.1, .25, .5, .75, .9, .95, .99)))
                 for label, series in stats)),
        "",
        f"Expanding p90 marked {pause.sum()}/{eligible.count()} eligible sessions and "
        f"{trades.session.map(pause).sum()}/{len(trades)} executed entries. "
        f"{(valid_shorts & trend.gt(0)).sum()}/{valid_shorts.sum()} shorts with known trend entered in positive trend. "
        f"{stop_pct.gt(.015).sum()}/{len(trades)} executed initial stops exceeded 1.5% B; this is a diagnostic, "
        "not the number of trades removed by a replay.",
    ]


def audit_baseline(root, report):
    config = ThreeEngineArbiter1m()
    minutes, rolls = wave13.wave12.load(root)
    wave13._check_dates(minutes, IS)
    is_capital = yearly_capital(minutes)
    is_signals = config.prepare(minutes)
    costs = (COSTS, COSTS.doubled())
    sealed = tuple(config.replay(minutes, is_signals, rolls, cost) for cost in costs)
    before = summarize_backtests(minutes, *sealed, COSTS, PRIOR_M, capital=is_capital)
    diagnostics = _is_diagnostics(sealed[0], is_signals, is_capital)
    del is_signals, minutes

    full, rolls = wave13._holdout_data(root)
    holdout = full.loc[full.session.between(*map(pd.Timestamp, OOS))]
    wave13._check_dates(holdout, OOS)
    capital = yearly_capital(full)
    pd.testing.assert_series_equal(capital.loc[is_capital.index], is_capital)
    signals = config.prepare(full)
    combined = tuple(config.replay(full, signals, rolls, cost) for cost in costs)
    for whole, expected in zip(combined, sealed):
        prefix = wave13._split_result(whole, *IS)
        pd.testing.assert_frame_equal(prefix.trades, expected.trades)
        pd.testing.assert_series_equal(prefix.daily_pnl, expected.daily_pnl)
        if prefix.trade_engines != expected.trade_engines:
            raise ValueError("continuous replay changed sealed baseline ownership")
    after_results = tuple(wave13._split_result(result, *OOS) for result in combined)
    after = summarize_backtests(holdout, *after_results, COSTS, PRIOR_M, capital=capital)
    whole = summarize_backtests(full, *combined, COSTS, PRIOR_M, capital=capital)
    equity = (combined[0].daily_pnl / combined[0].daily_pnl.index.year.map(capital)).cumsum()
    tradeify = wave13.cert12._tradeify(combined[0])
    expected = ("72.51%", "18.06%", "1.741", "18.10%", "25.23%", "1.198", "1975.01")
    actual = tuple(f"{m['annual_return']:.2%}|{m['max_drawdown']:.2%}|{m['pf']:.3f}".split("|") for m in (before, after))
    if (*actual[0], *actual[1], f"{tradeify['max_eod_dd_usd']:.2f}") != expected or not tradeify["passed"]:
        raise ValueError("default arbiter did not reproduce PR #39 Trial 01")
    text = [
        "## Forensic audit — original PR #39 Trial 01 (M=323)", "",
        "Independent replay of the already disclosed baseline, not a Wave 19 trial or holdout evaluation. "
        "The continuous replay reproduces the sealed IS trades, owners and daily P&L at normal and double costs.",
        "",
        *_table(("Slice", "Ann", "Max DD", "PF", "2× PF", "Daily Sharpe", "DSR (M=323)", "Recovery days", "Trades"),
                ((label, f"{m['annual_return']:.8%}", f"{m['max_drawdown']:.8%}", f"{m['pf']:.8f}",
                  f"{m['stress_pf']:.8f}", f"{m['sharpe']:.8f}", f"{m['dsr']:.8f}", m["recovery_days"], m["trade_count"])
                 for label, m in (("IS", before), ("OOS", after), ("Combined", whole)))),
        "",
        f"OOS PF retention: **{after['pf'] / before['pf']:.8%}**; annualized return retention: "
        f"**{after['annual_return'] / before['annual_return']:.8%}**. Both miss 70%. Tradeify 50K EOD check: "
        f"**Pass**, ${tradeify['max_eod_dd_usd']:,.2f} on {tradeify['max_eod_dd_day']} vs $2,000; "
        f"{tradeify['late_or_overnight']} late or overnight exits. Tradeify tracks dollar P&L, not B-normalized equity.",
        "",
        *_attribution("IS", sealed[0], capital, equity), "",
        *_attribution("OOS", after_results[0], capital, equity), "",
        *diagnostics,
    ]
    output = "\n".join(text) + "\n"
    report.write_text(output, encoding="utf-8")
    print(output, end="", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=wave13.DATA)
    parser.add_argument("--trial-ledger", type=Path, default=LEDGER)
    parser.add_argument("--report", type=Path, help="output path (default: wave19_certification.md next to the data directory)")
    parser.add_argument("--audit-baseline", action="store_true",
                        help="audit only the original PR #39 baseline; requires a separate --report path")
    args = parser.parse_args()
    if args.audit_baseline and args.report is None:
        parser.error("--audit-baseline requires its own --report path")
    report = args.report or args.data.parent / "wave19_certification.md"
    if report.resolve() == PUBLISHED_REPORT.resolve():
        parser.error("--report cannot overwrite the published scorecard")
    if args.audit_baseline:
        audit_baseline(args.data, report)
    else:
        run(args.data, report, TrialLedger(args.trial_ledger))


if __name__ == "__main__":
    main()
