# MNQ scorecard: `pr15_pr17_low_corr_arbiter_1m` — **淘汰**

> Wave 12, locked Trial 11. Data: `mnq_1m_2020_2026.csv.gz` and `mnq_roll_dates.csv` from the Databento MNQ `data-mnq-2020-2026` release. The 15m signals were aggregated from the raw 1m bars. No parameter reselection or second OOS run was performed.
>
> Reproduction entry point: `python -m scripts.wave12_certify_v12 <work-dir>` with the intact Wave 12 IS scorecard and the original M=275 ledger. The ledger-anchored OOS lock prevents repeating the completed evaluation.

2020-01-02 to 2026-11-27 (2,440,423 1m bars across 1,787 sessions). Sources: `local OHLCV` × 2,440,423.
Data: 27 instrument switches. Roll gaps are excluded from execution P&L. Indicators use back-adjusted prices; execution and benchmark B use raw prices.

Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 18,806.84.
Parameters: `channel=20`, `compression=0.85`, `trend_ema=240`, `pullback_depth_atr=0.75`, `breakout_stop_atr=2.5`, `pullback_stop_atr=1.55`, `momentum_band_mult=1.3`, `momentum_lookback=14`, `momentum_stop_atr=0.12`, `momentum_stage_r=1.5`, `momentum_atr_period=14`, `vol_min=0.00035`, `vol_max=0.0045`, `momentum_first=True`, `max_stop_pct_of_b=None`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 45.31% (monthly 3.78%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 30.61% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 1.48 | ≥ 1.30 | ≥ 2.00 | pass |
| Profit factor | 1.47 (2× 1.40) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | below |
| Daily-equity Sharpe | 1.61 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9445 (N=285) | ≥ 0.80 | ≥ 0.95 | pass |
| Longest recovery (calendar days) | 751 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 8.18× (USD 18.31 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 1027 trades; 6.91 years; 2020 and 2022: yes; worst -6.52% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | champion |
| Annual stability | 85.71% profitable; 1 consecutive loss years; 195.33% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 100.00% at PF ≥ 1.40; 10 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 67.51%; annualized return 21.97% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.40; net USD 16,506.36. |
| 2. Remove top 2% of trades (minimum 5 winners) | pass | Removed 21 of 21 requested; PF 1.15; net USD 6,055.19. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 275; additional grid trials: 10; DSR N: 285. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 594 | 1.78 | 67.58% |
| OOS | 2024-01-02 to 2026-11-27 | 433 | 1.20 | 14.84% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 44.91% |
| 2021 | 5,154.00 | 66.53% |
| 2022 | 6,533.40 | 117.55% |
| 2023 | 4,416.30 | 40.77% |
| 2024 | 6,801.60 | 5.20% |
| 2025 | 8,494.00 | -6.52% |
| 2026 | 10,173.80 | 44.44% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## Locked Trial 11 — slice scorecards

Locked IS selection count: **M=275**. The ten predeclared IS axial robustness runs were not used for selection and bring the audited cumulative count to **M=285**.

| Metric | IS | OOS | Combined |
|---|---:|---:|---:|
| Annual return | 67.58% | 14.84% | 45.31% |
| Max DD | 17.57% | 30.61% | 30.61% |
| R/DD | 3.847 | 0.485 | 1.480 |
| PF | 1.777 | 1.200 | 1.467 |
| 2× PF | 1.677 | 1.150 | 1.396 |
| Daily Sharpe | 2.162 | 0.636 | 1.606 |
| DSR (locked M=275) | 0.9623 | 0.0304 | 0.9460 |
| Longest recovery, days | 116 | 751 | 751 |
| Mean trade / RT cost | 10.89 | 4.46 | 8.18 |
| Trades | 594 | 433 | 1027 |
| Years elapsed | 3.99 | 2.90 | 6.91 |
| Profitable years | 100.00% | 66.67% | 85.71% |
| Worst year | 40.77% | -6.52% | -6.52% |

## ±20% IS-only axial plateau

| Axis | Factor | Value | PF |
|---|---:|---:|---:|
| breakout_stop_atr | 0.8 | 2 | 1.8003 |
| breakout_stop_atr | 1.2 | 3 | 1.8041 |
| pullback_stop_atr | 0.8 | 1.24 | 1.7776 |
| pullback_stop_atr | 1.2 | 1.86 | 1.7603 |
| momentum_stop_atr | 0.8 | 0.096 | 1.7531 |
| momentum_stop_atr | 1.2 | 0.144 | 1.8003 |
| vol_max | 0.8 | 0.0036 | 1.5831 |
| vol_max | 1.2 | 0.0054 | 1.6809 |
| momentum_stage_r | 0.8 | 1.2 | 1.6967 |
| momentum_stage_r | 1.2 | 1.8 | 1.8351 |

## B-normalized active-day correlation

PR #15 vs PR #17: r=-0.01275793127325397, n=1012 days with nonzero P&L in either engine.
`tradeify-v13-raw.csv`: not available; not scored.

## Tradeify 50K — historical 1 MNQ check

**Fail** against the requested flat-time and EOD trailing-DD checks. Late or overnight exits: 0 (cutoff 16:40:00 ET). Maximum EOD trailing DD: $2,298.83 on 2025-08-05 against the $2,000 limit. Worst session: $-341.25 on 2026-06-29.
EOD drawdown is measured from the running EOD balance high, including $50,000 starting equity. This does not model intraday liquidation or other Tradeify program rules.
