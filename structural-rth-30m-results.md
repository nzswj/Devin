# MNQ scorecard: `structural_rth_30m` — **淘汰**

2020-01-02 to 2026-11-26 (22,812 30m RTH bars across 1,782 sessions). Sources: `Databento MNQ` × 22,812.
Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 5,426.26.
Parameters: `breakout_atr=0.1`, `deviation_atr=1.25`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 3.82% (monthly 0.32%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | redline |
| Maximum drawdown | 135.92% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 0.03 | ≥ 1.30 | ≥ 2.00 | redline |
| Profit factor | 1.05 (2× 1.01) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | redline |
| Daily-equity Sharpe | 0.09 | ≥ 1.00 | ≥ 1.30 | redline |
| Deflated Sharpe | 0.0969 (N=9) | ≥ 0.80 | ≥ 0.95 | redline |
| Longest recovery (calendar days) | 1239 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 1.18× (USD 2.65 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | redline |
| Sample and regime coverage | 2051 trades; 6.90 years; 2020 and 2022: yes; worst -116.91% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | pass |
| Annual stability | 85.71% profitable; 1 consecutive loss years; -15.22% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | redline |
| ±20% parameter plateau | 0.00% at PF ≥ 1.30; 0.00% at PF ≥ 1.40; 8 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | redline |
| Out-of-sample retention | PF 106.92%; annualized return n/a | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | fail | PF 1.01; net USD 832.02. |
| 2. Remove top 2% of trades (minimum 5 winners) | fail | Removed 42 of 42 requested; PF 0.79; net USD -22,699.16. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | fail | Isolated: yes; neighbor pass rate 0.00%. |
| 7. Register all trials | pass | Input including baseline: 1; additional grid trials: 8; DSR N: 9. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 1230 | 1.02 | -6.44% |
| OOS | 2024-01-02 to 2026-11-26 | 821 | 1.09 | 17.95% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,555.50 | -116.91% |
| 2021 | 5,075.30 | 14.17% |
| 2022 | 6,595.80 | 41.59% |
| 2023 | 4,377.00 | 35.43% |
| 2024 | 6,688.40 | 6.48% |
| 2025 | 8,467.80 | 29.33% |
| 2026 | 10,154.10 | 16.27% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## IS and OOS diagnostics

The sample/coverage thresholds apply to the combined window, not the separate slices. Plateau is IS-only; retention compares the two slices.

| Metric | IS (2020–2023) | OOS (2024–2026) | V1.2 达标 | V1.2 Ace |
|---|---|---|---|---|
| Annualized net return (simple) | -6.44% (monthly -0.54%) | 17.95% (monthly 1.50%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) |
| Maximum drawdown | 135.92% | 44.05% | ≤ 20% | ≤ 15% |
| Return / drawdown | -0.05 | 0.41 | ≥ 1.30 | ≥ 2.00 |
| Profit factor | 1.02 (2× 0.97) | 1.09 (2× 1.05) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 |
| Daily-equity Sharpe | -0.14 | 0.40 | ≥ 1.00 | ≥ 1.30 |
| Deflated Sharpe | 0.0351 (N=9) | 0.1920 (N=9) | ≥ 0.80 | ≥ 0.95 |
| Longest recovery (calendar days) | 1239 (open drawdown at end: yes) | 575 (open drawdown at end: yes) | ≤ 180 | ≤ 120 |
| Mean trade net / round-trip cost | 0.31× (USD 0.70 net, USD 2.24 cost) | 2.48× (USD 5.57 net, USD 2.24 cost) | ≥ 4× | ≥ 6× |
| Sample and regime coverage | 1230 trades; 3.99 years; 2020 and 2022: yes; worst -116.91% | 821 trades; 2.90 years; 2020 and 2022: no; worst 6.48% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% |
| Annual stability | 75.00% profitable; 1 consecutive loss years; -67.31% without best year | 100.00% profitable; 0 consecutive loss years; 22.76% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ |
| ±20% parameter plateau | 0.00% at PF ≥ 1.30; 0.00% at PF ≥ 1.40; 8 neighbors | 0.00% at PF ≥ 1.30; 0.00% at PF ≥ 1.40; 8 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff |
| Out-of-sample retention | PF 106.92%; annualized return n/a | PF 106.92%; annualized return n/a | PF and annualized return each ≥ 70% of IS | Same plus QC replication |

IS net USD 856.80; OOS net USD 4,569.46.

## IS trial log (center fixed before IS; no selection)

| Trial | Breakout / ATR | VWAP deviation / ATR | PF | Annualized return |
|---:|---:|---:|---:|---:|
| 1 | 0.100 | 1.250 | 1.0159 | -6.44% |
| 2 | 0.080 | 1.000 | 1.0097 | -7.27% |
| 3 | 0.080 | 1.250 | 1.0163 | -4.96% |
| 4 | 0.080 | 1.500 | 1.0191 | -4.24% |
| 5 | 0.100 | 1.000 | 1.0110 | -8.36% |
| 6 | 0.100 | 1.500 | 1.0187 | -5.72% |
| 7 | 0.120 | 1.000 | 1.0214 | -6.29% |
| 8 | 0.120 | 1.250 | 1.0266 | -4.37% |
| 9 | 0.120 | 1.500 | 1.0296 | -3.65% |

## Release asset fingerprints (SHA-256)

- `mnq_15m_2020_2026.csv.gz`: `0a2c40a67b690cf2849c62988bf5c35fb7c8489c5424c68696204168c64faa7e`
- `mnq_roll_dates.csv`: `95389503ddb7fc590e457dde291d85ff9da5ad5e3559a721f6d36782f2d9f3f8`
