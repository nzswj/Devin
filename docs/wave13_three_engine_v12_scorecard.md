# Wave 13 — three-engine MNQ arbiter, V1.2

Sealed IS: 2020-01-02–2023-12-29. Selection trials: 10. Cumulative M: 301 → 311.
Raw 1m execution, native 15m PR #15/17 and native 5m PR #36 signals, fixed 1 MNQ, $0.62 commission and 1 tick of slippage per side. Yearly B is known at the start of each year.

| Trial | Extra throttle | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |
|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | — | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥200 | ≥70% | <2 | — |
| 01 | None | 72.51% | 18.06% | 4.015 | 1.741 | 1.643 | 2.181 | 0.9625 | 117 | 10.50 | 669 | 100.00% | 0 | Pass |
| 02 | max_losses_per_day=1 | 66.20% | 21.33% | 3.103 | 1.716 | 1.620 | 2.039 | 0.9253 | 139 | 10.27 | 631 | 100.00% | 0 | Fail: max_drawdown |
| 03 | max_stop_pct_of_b=0.02 | 56.95% | 18.60% | 3.061 | 1.729 | 1.623 | 1.936 | 0.8904 | 154 | 9.57 | 590 | 100.00% | 0 | Pass |
| 04 | max_losses_per_day=1, max_stop_pct_of_b=0.02 | 50.94% | 27.17% | 1.875 | 1.684 | 1.581 | 1.771 | 0.7937 | 154 | 9.12 | 557 | 100.00% | 0 | Fail: max_drawdown, dsr |
| 05 | max_losses_per_day=1, max_stop_pct_of_b=0.025 | 50.03% | 23.68% | 2.113 | 1.607 | 1.512 | 1.694 | 0.7296 | 219 | 8.51 | 599 | 100.00% | 0 | Fail: max_drawdown, dsr, recovery_days |
| 06 | dd_throttle_pct=0.06 | 50.79% | 27.34% | 1.858 | 1.607 | 1.525 | 1.750 | 0.7746 | 269 | 8.47 | 574 | 100.00% | 0 | Fail: max_drawdown, dsr, recovery_days |
| 07 | dd_throttle_pct=0.08 | 64.32% | 27.57% | 2.333 | 1.768 | 1.649 | 2.087 | 0.9448 | 259 | 10.70 | 598 | 100.00% | 0 | Fail: max_drawdown, recovery_days |
| 08 | vol_regime_max_ann_vol=0.25 | 50.73% | 15.96% | 3.178 | 1.593 | 1.496 | 1.784 | 0.7955 | 195 | 8.04 | 585 | 100.00% | 0 | Fail: pf, dsr, recovery_days |
| 09 | max_losses_per_day=1, dd_throttle_pct=0.06 | 49.63% | 27.34% | 1.816 | 1.620 | 1.560 | 1.725 | 0.7574 | 269 | 8.66 | 554 | 100.00% | 0 | Fail: max_drawdown, dsr, recovery_days |
| 10 | max_losses_per_day=1, max_stop_pct_of_b=0.02, dd_throttle_pct=0.06 | 49.75% | 26.89% | 1.850 | 1.712 | 1.623 | 1.762 | 0.7891 | 263 | 9.40 | 540 | 100.00% | 0 | Fail: max_drawdown, dsr, recovery_days |

Locked **Trial 01**, highest IS R/DD among passing trials; one OOS evaluation.
Audited cumulative M: **323** including 12 axial robustness trials. The continuous replay carries IS equity state into OOS; slice metrics are scored independently.

## Combined MNQ scorecard: `three_engine_arbiter_1m` — **淘汰**

2020-01-02 to 2026-11-27 (2,440,423 1m bars across 1,787 sessions). Sources: `local OHLCV` × 2,440,423.
Data: 27 instrument switches. Roll gaps are excluded from execution P&L. Indicators use back-adjusted prices; execution and benchmark B use raw prices.

Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 20,553.17.
Parameters: `breakout_stop_atr=2.5`, `pullback_stop_atr=1.55`, `momentum_stop_atr=0.12`, `opening_min_efficiency=0.64`, `opening_stop_atr_mult=1.55`, `opening_trail_atr_mult=5.0`, `max_losses_per_day=None`, `max_stop_pct_of_b=None`, `chop_min_er20=None`, `vol_regime_max_ann_vol=None`, `dd_throttle_pct=None`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 49.54% (monthly 4.13%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 25.23% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 1.96 | ≥ 1.30 | ≥ 2.00 | pass |
| Profit factor | 1.45 (2× 1.38) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | below |
| Daily-equity Sharpe | 1.64 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9520 (N=323) | ≥ 0.80 | ≥ 0.95 | champion |
| Longest recovery (calendar days) | 631 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 7.94× (USD 17.79 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 1155 trades; 6.91 years; 2020 and 2022: yes; worst -3.01% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | champion |
| Annual stability | 85.71% profitable; 1 consecutive loss years; 204.09% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 100.00% at PF ≥ 1.40; 12 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 68.81%; annualized return 24.96% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.38; net USD 17,965.97. |
| 2. Remove top 2% of trades (minimum 5 winners) | pass | Removed 24 of 24 requested; PF 1.12; net USD 5,368.81. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 311; additional grid trials: 12; DSR N: 323. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 669 | 1.74 | 72.51% |
| OOS | 2024-01-02 to 2026-11-27 | 486 | 1.20 | 18.10% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 41.56% |
| 2021 | 5,154.00 | 54.48% |
| 2022 | 6,533.40 | 137.96% |
| 2023 | 4,416.30 | 55.47% |
| 2024 | 6,801.60 | 17.08% |
| 2025 | 8,494.00 | -3.01% |
| 2026 | 10,173.80 | 38.51% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## IS / OOS / combined comparison

| Metric | IS | OOS | Combined |
|:---|---:|---:|---:|
| annual_return | 72.51% | 18.10% | 49.54% |
| max_drawdown | 18.06% | 25.23% | 25.23% |
| return_drawdown | 4.015 | 0.717 | 1.963 |
| pf | 1.741 | 1.198 | 1.451 |
| stress_pf | 1.643 | 1.149 | 1.380 |
| sharpe | 2.181 | 0.719 | 1.645 |
| dsr | 0.9613 | 0.0377 | 0.9520 |
| recovery_days | 117 | 631 | 631 |
| trade_cost_multiple | 10.50 | 4.43 | 7.94 |
| trade_count | 669 | 486 | 1155 |
| profitable_year_fraction | 100.00% | 66.67% | 85.71% |
| consecutive_losing_years | 0 | 1 | 1 |

OOS objectives: DD **25.23%** (≤20%); PF retention **68.81%** and annual-return retention **24.96%** (both ≥70%). **Fail.**

## ±20% IS axial plateau

Axes: continuous engine parameters and active continuous throttles. Integer opening range and loss-count settings are fixed.

| Axis | Factor | Value | PF |
|:---|---:|---:|---:|
| breakout_stop_atr | 0.8 | 2 | 1.7657 |
| breakout_stop_atr | 1.2 | 3 | 1.7620 |
| pullback_stop_atr | 0.8 | 1.24 | 1.7479 |
| pullback_stop_atr | 1.2 | 1.86 | 1.7320 |
| momentum_stop_atr | 0.8 | 0.096 | 1.6797 |
| momentum_stop_atr | 1.2 | 0.144 | 1.7407 |
| opening_min_efficiency | 0.8 | 0.512 | 1.6629 |
| opening_min_efficiency | 1.2 | 0.768 | 1.7978 |
| opening_stop_atr_mult | 0.8 | 1.24 | 1.7616 |
| opening_stop_atr_mult | 1.2 | 1.86 | 1.6816 |
| opening_trail_atr_mult | 0.8 | 4 | 1.7020 |
| opening_trail_atr_mult | 1.2 | 6 | 1.7396 |

## Active-day B-normalized family correlation (combined)

Each pair uses sessions with nonzero P&L in either family; PR #15 combines breakout and pullback.

| Family | PR #15 | PR #17 | PR #36 |
|:---|---:|---:|---:|
| PR #15 | 1.000000 | -0.012022 | -0.010063 |
| PR #17 | -0.012022 | 1.000000 | -0.028448 |
| PR #36 | -0.010063 | -0.028448 | 1.000000 |

Pairwise sample sizes:

| Family | PR #15 | PR #17 | PR #36 |
|:---|---:|---:|---:|
| PR #15 | 406 | 973 | 556 |
| PR #17 | 973 | 582 | 677 |
| PR #36 | 556 | 677 | 167 |

## Tradeify 50K — historical EOD check

**Pass**: max EOD trailing drawdown $1,975.01 on 2026-07-30 vs $2,000; worst session $-341.25 on 2026-06-29; 0 late or overnight exits (16:40 ET cutoff). This does not model intraday liquidation or other Tradeify rules.
