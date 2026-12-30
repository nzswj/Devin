# Wave 22 — Counter-trend risk tightening, V1.2

Sealed IS sessions: 2020-01-02–2023-12-29; release holdout: 2024-01-02–2026-11-27. Cumulative M: 415 → 419, including four Wave 22 selection trials.
History counts the 64 Wave 14–18 trials and the 28 Wave 19–21 trials after PR #39's audited M=323.

PR #39 Trial 01, fixed 1 MNQ on the unified raw 1m Bar Magnifier, with 15m PR #15/17 and 5m PR #36 signals derived from 1m. Costs: $0.62 commission and one tick of slippage per side. Annual B and daily-equity Sharpe follow V1.2.

Long below the prior session's roll-adjusted RTH EMA, or short above it: scale the initial stop and arm breakeven at +0.75 times tightened risk. Any update takes effect on the next minute. Equal or unavailable EMA leaves the stop unchanged. The policy blocks zero entries and preserves profit targets. Realized fill counts can change because exit timing and realized outcomes feed the unchanged single-slot and group loss-halt rules.

IS trade counts are shown against PR #39 Trial 01 (669). The twelve sealed screen bars follow PR #39 with the requested stricter IS DSR minimum. The ≥250-trade/≥5-year sample, plateau and OOS retention bars belong to full V1.2 certification.

| Trial | EMA | Stop scale | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | Mean trade / cost | Trades | Profitable years | Consecutive losing years | Δ trades | IS verdict |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | — | — | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.90 | ≤180d | ≥4× | ≥200 | ≥70% | <2 | — | — |
| 01 | 20 | 0.65 | 62.11% | 16.43% | 3.780 | 1.695 | 1.580 | 1.999 | 0.8954 | 135 | 8.37 | 672 | 100.00% | 0 | +3 | Fail: dsr |
| 02 | 20 | 0.75 | 66.00% | 15.73% | 4.195 | 1.748 | 1.634 | 2.109 | 0.9360 | 116 | 9.19 | 669 | 100.00% | 0 | +0 | Pass |
| 03 | 50 | 0.65 | 57.52% | 16.43% | 3.501 | 1.627 | 1.517 | 1.849 | 0.8106 | 151 | 7.67 | 676 | 100.00% | 0 | +7 | Fail: dsr |
| 04 | 50 | 0.75 | 63.58% | 15.73% | 4.041 | 1.721 | 1.608 | 2.028 | 0.9061 | 137 | 8.90 | 673 | 100.00% | 0 | +4 | Pass |

Locked **Trial 02**, highest IS R/DD among passing trials; one OOS evaluation.
Audited cumulative M: **437** including 18 axial robustness trials. The continuous replay carries IS equity state into OOS; slice metrics are scored independently.

## Combined MNQ scorecard: `three_engine_arbiter_1m` — **淘汰**

2020-01-02 to 2026-11-27 (2,440,423 1m bars across 1,787 sessions). Sources: `local OHLCV` × 2,440,423.
Data: 27 instrument switches. Roll gaps are excluded from execution P&L. Indicators use back-adjusted prices; execution and benchmark B use raw prices.

Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 18,664.38.
Parameters: `breakout_stop_atr=2.5`, `pullback_stop_atr=1.55`, `momentum_stop_atr=0.12`, `opening_min_efficiency=0.64`, `opening_stop_atr_mult=1.55`, `opening_trail_atr_mult=5.0`, `max_losses_per_day=None`, `max_stop_pct_of_b=None`, `chop_min_er20=None`, `vol_regime_max_ann_vol=None`, `dd_throttle_pct=None`, `daily_ema_period=20`, `ct_stop_scale=0.75`, `ct_be_r=0.75`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 46.20% (monthly 3.85%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 28.97% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 1.59 | ≥ 1.30 | ≥ 2.00 | pass |
| Profit factor | 1.48 (2× 1.39) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | below |
| Daily-equity Sharpe | 1.64 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9406 (N=437) | ≥ 0.80 | ≥ 0.95 | pass |
| Longest recovery (calendar days) | 545 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 7.21× (USD 16.16 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 1155 trades; 6.91 years; 2020 and 2022: yes; worst -10.92% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | champion |
| Annual stability | 85.71% profitable; 1 consecutive loss years; 209.69% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 100.00% at PF ≥ 1.40; 18 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 70.66%; annualized return 28.99% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.39; net USD 16,077.18. |
| 2. Remove top 2% of trades (minimum 5 winners) | fail | Removed 24 of 24 requested; PF 1.09; net USD 3,676.02. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 419; additional grid trials: 18; DSR N: 437. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 669 | 1.75 | 66.00% |
| OOS | 2024-01-02 to 2026-11-27 | 486 | 1.24 | 19.13% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 61.15% |
| 2021 | 5,154.00 | 51.71% |
| 2022 | 6,533.40 | 109.35% |
| 2023 | 4,416.30 | 41.25% |
| 2024 | 6,801.60 | 28.19% |
| 2025 | 8,494.00 | -10.92% |
| 2026 | 10,173.80 | 38.31% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## IS / OOS / combined comparison

| Metric | IS | OOS | Combined |
|:---|---:|---:|---:|
| annual_return | 66.00% | 19.13% | 46.20% |
| max_drawdown | 15.73% | 28.97% | 28.97% |
| return_drawdown | 4.195 | 0.660 | 1.595 |
| pf | 1.748 | 1.235 | 1.476 |
| stress_pf | 1.634 | 1.177 | 1.393 |
| sharpe | 2.109 | 0.817 | 1.636 |
| dsr | 0.9341 | 0.0417 | 0.9406 |
| recovery_days | 116 | 545 | 545 |
| trade_cost_multiple | 9.19 | 4.49 | 7.21 |
| trade_count | 669 | 486 | 1155 |
| profitable_year_fraction | 100.00% | 66.67% | 85.71% |
| consecutive_losing_years | 0 | 1 | 1 |

OOS objectives: DD **28.97%** (≤20%); PF retention **70.66%** and annual-return retention **28.99%** (both ≥70%). **Fail.**

## ±20% IS axial plateau

One ±20% perturbation per listed axis.

| Axis | Factor | Value | PF |
|:---|---:|---:|---:|
| breakout_stop_atr | 0.8 | 2 | 1.7995 |
| breakout_stop_atr | 1.2 | 3 | 1.7340 |
| pullback_stop_atr | 0.8 | 1.24 | 1.7454 |
| pullback_stop_atr | 1.2 | 1.86 | 1.7553 |
| momentum_stop_atr | 0.8 | 0.096 | 1.6498 |
| momentum_stop_atr | 1.2 | 0.144 | 1.7285 |
| opening_min_efficiency | 0.8 | 0.512 | 1.6586 |
| opening_min_efficiency | 1.2 | 0.768 | 1.8151 |
| opening_stop_atr_mult | 0.8 | 1.24 | 1.7723 |
| opening_stop_atr_mult | 1.2 | 1.86 | 1.6800 |
| opening_trail_atr_mult | 0.8 | 4 | 1.7034 |
| opening_trail_atr_mult | 1.2 | 6 | 1.7467 |
| daily_ema_period | 0.8 | 16 | 1.7748 |
| daily_ema_period | 1.2 | 24 | 1.7682 |
| ct_stop_scale | 0.8 | 0.6 | 1.7114 |
| ct_stop_scale | 1.2 | 0.9 | 1.7308 |
| ct_be_r | 0.8 | 0.6 | 1.7192 |
| ct_be_r | 1.2 | 0.9 | 1.7568 |

## Active-day B-normalized family correlation (combined)

Each pair uses sessions with nonzero P&L in either family; PR #15 combines breakout and pullback.

| Family | PR #15 | PR #17 | PR #36 |
|:---|---:|---:|---:|
| PR #15 | 1.000000 | -0.012024 | -0.010337 |
| PR #17 | -0.012024 | 1.000000 | -0.032737 |
| PR #36 | -0.010337 | -0.032737 | 1.000000 |

Pairwise sample sizes:

| Family | PR #15 | PR #17 | PR #36 |
|:---|---:|---:|---:|
| PR #15 | 406 | 973 | 556 |
| PR #17 | 973 | 582 | 677 |
| PR #36 | 556 | 677 | 167 |

## Tradeify 50K — historical EOD check

**Fail**: max EOD trailing drawdown $2,301.21 on 2025-08-07 vs $2,000; worst session $-314.72 on 2025-03-04; 0 late or overnight exits (16:40 ET cutoff). This does not model intraday liquidation or other Tradeify rules.
