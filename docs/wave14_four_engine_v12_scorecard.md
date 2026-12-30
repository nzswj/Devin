# Wave 14 — four-engine MNQ arbiter, V1.2

Sealed IS: 2020-01-02–2023-12-29. Selection trials: 10. Cumulative M: 323 → 333.
Fixed 1 MNQ; native 15m PR #15/17 and native 5m PR #36/IBS_MR signals, all filled on raw 1m bars.
$0.62 commission and 1 tick of slippage per side; daily-equity Sharpe and yearly benchmark B.
The five-year sample rule applies to the combined scorecard, not the prescribed four-year IS window.

| Trial | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery (d) | Mean trade / cost | Trades | Profitable years | Consecutive losing years | IBS_MR trades | IS verdict |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥250 | ≥70% | <2 | ≥1 | — |
| 01 | 77.48% | 19.62% | 3.950 | 1.595 | 1.498 | 2.237 | 0.9680 | 117 | 7.89 | 933 | 100.00% | 0 | 265 | Fail: pf |
| 02 | 69.34% | 18.54% | 3.740 | 1.585 | 1.482 | 2.048 | 0.9208 | 132 | 7.22 | 934 | 100.00% | 0 | 265 | Fail: pf |
| 03 | 73.85% | 23.53% | 3.138 | 1.512 | 1.427 | 2.058 | 0.9199 | 118 | 7.59 | 925 | 100.00% | 0 | 265 | Fail: max_drawdown, pf |
| 04 | 70.86% | 20.14% | 3.519 | 1.533 | 1.442 | 1.991 | 0.8944 | 111 | 7.32 | 957 | 100.00% | 0 | 291 | Fail: max_drawdown, pf |
| 05 | 66.33% | 17.43% | 3.806 | 1.543 | 1.451 | 1.959 | 0.8833 | 185 | 7.46 | 863 | 100.00% | 0 | 196 | Fail: pf, recovery_days |
| 06 | 73.68% | 19.11% | 3.856 | 1.607 | 1.512 | 2.162 | 0.9535 | 137 | 8.36 | 847 | 100.00% | 0 | 179 | Pass |
| 07 | 76.60% | 26.56% | 2.884 | 1.460 | 1.367 | 2.133 | 0.9417 | 126 | 5.93 | 1228 | 100.00% | 0 | 562 | Fail: max_drawdown, pf |
| 08 | 71.08% | 21.27% | 3.342 | 1.590 | 1.494 | 2.065 | 0.9260 | 185 | 7.96 | 874 | 100.00% | 0 | 206 | Fail: max_drawdown, pf, recovery_days |
| 09 | 74.09% | 17.36% | 4.268 | 1.666 | 1.564 | 2.205 | 0.9638 | 131 | 8.66 | 826 | 100.00% | 0 | 157 | Pass |
| 10 | 72.74% | 18.04% | 4.033 | 1.631 | 1.534 | 2.137 | 0.9481 | 134 | 8.59 | 820 | 100.00% | 0 | 152 | Pass |

All trials use the locked PR #39 Trial 01 momentum settings and suppress MR after prior momentum-family fills in the same RTH session.

| Trial | mr_stop_atr_mult | mr_target_r | stretch_atr | ibs_thresh | max_session_eff | max_session_range_atr | max_gap_atr | mr_entry_window | mr_max_trades_per_day |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 01 | 1.0 | 1.0 | 1.5 | 0.2 | 0.55 | 0.85 | 0.45 | 10:00–14:30 | 1 |
| 02 | 0.7 | 0.8 | 1.5 | 0.2 | 0.55 | 0.85 | 0.45 | 10:00–14:30 | 1 |
| 03 | 1.25 | 1.35 | 1.5 | 0.2 | 0.55 | 0.85 | 0.45 | 10:00–14:30 | 1 |
| 04 | 1.0 | 1.0 | 1.1 | 0.27 | 0.44 | 0.85 | 0.45 | 10:00–14:30 | 1 |
| 05 | 1.0 | 1.0 | 1.85 | 0.15 | 0.55 | 0.75 | 0.45 | 10:00–14:30 | 1 |
| 06 | 1.0 | 1.2 | 1.5 | 0.2 | 0.55 | 0.65 | 0.3 | 10:00–14:30 | 1 |
| 07 | 1.0 | 1.0 | 1.5 | 0.2 | 0.55 | 1.05 | 0.6 | 10:00–14:30 | 2 |
| 08 | 0.85 | 1.0 | 1.25 | 0.2 | 0.55 | 0.85 | 0.45 | 10:00–11:30 | 1 |
| 09 | 1.0 | 0.75 | 1.5 | 0.2 | 0.4 | 0.85 | 0.45 | 11:30–14:30 | 1 |
| 10 | 0.85 | 1.2 | 1.5 | 0.2 | 0.48 | 0.85 | 0.35 | 10:00–12:30 | 1 |

Locked **Trial 09**, highest IS R/DD among passing trials.
Audited cumulative M: **347**, including 14 IS axial trials. Audited IS DSR: **0.9626**.

## ±20% IS axial plateau

Axes are the seven continuous MR parameters. Locked PR #39 parameters, entry window, and trade cap are held fixed.

| Axis | Factor | Value | PF |
|:---|---:|---:|---:|
| mr_stop_atr_mult | 0.8 | 0.8 | 1.6738 |
| mr_stop_atr_mult | 1.2 | 1.2 | 1.6632 |
| mr_target_r | 0.8 | 0.6 | 1.6704 |
| mr_target_r | 1.2 | 0.9 | 1.6416 |
| stretch_atr | 0.8 | 1.2 | 1.6203 |
| stretch_atr | 1.2 | 1.8 | 1.6553 |
| ibs_thresh | 0.8 | 0.16 | 1.6657 |
| ibs_thresh | 1.2 | 0.24 | 1.6481 |
| max_session_eff | 0.8 | 0.32 | 1.6854 |
| max_session_eff | 1.2 | 0.48 | 1.6513 |
| max_session_range_atr | 0.8 | 0.68 | 1.6631 |
| max_session_range_atr | 1.2 | 1.02 | 1.6469 |
| max_gap_atr | 0.8 | 0.36 | 1.6700 |
| max_gap_atr | 1.2 | 0.54 | 1.6674 |

PF ≥ 1.30: **100.00%**; PF ≥ 1.40: **100.00%**.

One OOS evaluation of the locked trial (baseline and mandatory 2×-cost stress). The continuous replay reproduced both sealed IS prefixes exactly.

## Combined MNQ scorecard: `four_engine_arbiter_1m` — **淘汰**

2020-01-02 to 2026-11-27 (2,440,423 1m bars across 1,787 sessions). Sources: `local OHLCV` × 2,440,423.
Data: 27 instrument switches. Roll gaps are excluded from execution P&L. Indicators use back-adjusted prices; execution and benchmark B use raw prices.

Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 20,955.56.
Parameters: `breakout_stop_atr=2.5`, `pullback_stop_atr=1.55`, `momentum_stop_atr=0.12`, `opening_min_efficiency=0.64`, `opening_stop_atr_mult=1.55`, `opening_trail_atr_mult=5.0`, `max_losses_per_day=None`, `max_stop_pct_of_b=None`, `chop_min_er20=None`, `vol_regime_max_ann_vol=None`, `dd_throttle_pct=None`, `mr_stop_atr_mult=1.0`, `mr_target_r=0.75`, `mr_entry_window=['11:30', '14:30']`, `stretch_atr=1.5`, `ibs_thresh=0.2`, `max_session_eff=0.4`, `max_session_range_atr=0.85`, `max_gap_atr=0.45`, `mr_max_trades_per_day=1`, `mr_skip_if_momentum_traded_today=True`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 50.54% (monthly 4.21%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 26.55% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 1.90 | ≥ 1.30 | ≥ 2.00 | pass |
| Profit factor | 1.41 (2× 1.34) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | redline |
| Daily-equity Sharpe | 1.66 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9538 (N=347) | ≥ 0.80 | ≥ 0.95 | champion |
| Longest recovery (calendar days) | 595 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 6.71× (USD 15.03 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 1394 trades; 6.91 years; 2020 and 2022: yes; worst -1.91% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | champion |
| Annual stability | 85.71% profitable; 1 consecutive loss years; 206.28% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 100.00% at PF ≥ 1.40; 14 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 71.20%; annualized return 24.74% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.34; net USD 17,833.00. |
| 2. Remove top 2% of trades (minimum 5 winners) | fail | Removed 28 of 28 requested; PF 1.08; net USD 4,107.16. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 333; additional grid trials: 14; DSR N: 347. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 826 | 1.67 | 74.09% |
| OOS | 2024-01-02 to 2026-11-27 | 568 | 1.19 | 18.33% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 50.16% |
| 2021 | 5,154.00 | 53.69% |
| 2022 | 6,533.40 | 142.73% |
| 2023 | 4,416.30 | 49.18% |
| 2024 | 6,801.60 | 15.36% |
| 2025 | 8,494.00 | -1.91% |
| 2026 | 10,173.80 | 39.80% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## IS / OOS / combined comparison

| Metric | IS | OOS | Combined |
|:---|---:|---:|---:|
| annual_return | 74.09% | 18.33% | 50.54% |
| max_drawdown | 17.36% | 26.55% | 26.55% |
| return_drawdown | 4.268 | 0.690 | 1.904 |
| pf | 1.666 | 1.186 | 1.415 |
| stress_pf | 1.564 | 1.134 | 1.340 |
| sharpe | 2.205 | 0.723 | 1.662 |
| dsr | 0.9626 | 0.0365 | 0.9538 |
| recovery_days | 131 | 595 | 595 |
| trade_cost_multiple | 8.66 | 3.88 | 6.71 |
| trade_count | 826 | 568 | 1394 |
| profitable_year_fraction | 100.00% | 66.67% | 85.71% |
| consecutive_losing_years | 0 | 1 | 1 |
| IBS_MR trades | 157 | 82 | 239 |

OOS objectives: DD **26.55%** (≤20%); recovery **595d** (≤180d); PF retention **71.20%** and annual-return retention **24.74%** (both ≥70%). **Fail.**

## 4×4 active-day B-normalized family correlation (combined)

Each pair uses sessions with nonzero P&L in either family; PR #15 combines breakout and pullback.

| Family | PR #15 | PR #17 | PR #36 | IBS_MR |
|:---|---:|---:|---:|---:|
| PR #15 | 1.000000 | -0.012022 | -0.010063 | -0.026400 |
| PR #17 | -0.012022 | 1.000000 | -0.028448 | -0.003906 |
| PR #36 | -0.010063 | -0.028448 | 1.000000 | -0.002831 |
| IBS_MR | -0.026400 | -0.003906 | -0.002831 | 1.000000 |

Pairwise sample sizes:

| Family | PR #15 | PR #17 | PR #36 | IBS_MR |
|:---|---:|---:|---:|---:|
| PR #15 | 406 | 973 | 556 | 615 |
| PR #17 | 973 | 582 | 677 | 807 |
| PR #36 | 556 | 677 | 167 | 406 |
| IBS_MR | 615 | 807 | 406 | 239 |

## Tradeify 50K — historical EOD check

**Fail**: max EOD trailing drawdown $2,015.23 on 2025-03-20 vs $2,000; worst session $-341.25 on 2026-06-29; 0 late or overnight exits (16:40 ET cutoff). This does not model intraday liquidation or other Tradeify rules.
