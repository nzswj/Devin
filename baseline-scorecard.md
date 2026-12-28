# MNQ scorecard: `baseline_donchian` — **淘汰**

2016-01-04 to 2025-12-31 (2,515 daily bars). Sources: `MNQ=F` × 1,678, `NQ=F (pre-launch)` × 837.
Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 7,371.26.
Parameters: `breakout=20`, `exit=10`, `ema=50`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 9.28% (monthly 0.77%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | redline |
| Maximum drawdown | 247.69% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 0.04 | ≥ 1.30 | ≥ 2.00 | redline |
| Profit factor | 1.21 (2× 1.20) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | redline |
| Daily-equity Sharpe | 0.09 | ≥ 1.00 | ≥ 1.30 | redline |
| Deflated Sharpe | 0.0417 (N=27) | ≥ 0.80 | ≥ 0.95 | redline |
| Longest recovery (calendar days) | 1548 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 43.30× (USD 96.99 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 76 trades; 9.99 years; 2020 and 2022: yes; worst -120.12% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | redline |
| Annual stability | 60.00% profitable; 1 consecutive loss years; -60.99% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | redline |
| ±20% parameter plateau | 26.92% at PF ≥ 1.30; 3.85% at PF ≥ 1.40; 26 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | below |
| Out-of-sample retention | PF 138.77%; annualized return n/a | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | fail | PF 1.20; net USD 7,201.02. |
| 2. Remove top 2% of trades (minimum 5 winners) | fail | Removed 5 of 5 requested; PF 0.65; net USD -12,526.54. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | fail | Isolated: no; neighbor pass rate 26.92%. |
| 7. Register all trials | pass | Input including baseline: 1; additional grid trials: 26; DSR N: 27. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2016-01-04 to 2022-12-30 | 55 | 1.05 | -4.13% |
| OOS | 2023-01-03 to 2025-12-31 | 22 | 1.46 | 39.37% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2016 | 1,801.80 | -120.12% |
| 2017 | 1,962.50 | 39.06% |
| 2018 | 2,605.90 | -113.88% |
| 2019 | 2,548.40 | 34.07% |
| 2020 | 3,556.70 | 153.74% |
| 2021 | 5,074.20 | -50.23% |
| 2022 | 6,594.20 | 28.48% |
| 2023 | 4,378.20 | 87.73% |
| 2024 | 6,688.00 | 35.99% |
| 2025 | 8,467.00 | -2.09% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.
