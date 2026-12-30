# MNQ scorecard: `mtf_smooth_swing` — **淘汰**

2016-01-04 to 2025-12-31 (2,515 daily bars). Sources: `MNQ=F` × 1,678, `NQ=F (pre-launch)` × 837.
Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 14,351.42.
Parameters: `htf_ema=20`, `pullback_atr=0.5`, `init_stop_atr=2.5`, `allow_short=0`, `stage1_trigger_r=1.0`, `stage1_lock_r=0.0`, `stage2_trigger_r=2.0`, `stage2_lock_r=1.0`, `atr_trail_mult=3.0`, `atr_trail_activate_r=1.5`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 44.22% (monthly 3.69%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 135.56% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 0.33 | ≥ 1.30 | ≥ 2.00 | redline |
| Profit factor | 1.58 (2× 1.57) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | borderline |
| Daily-equity Sharpe | 0.60 | ≥ 1.00 | ≥ 1.30 | redline |
| Deflated Sharpe | 0.4389 (N=28) | ≥ 0.80 | ≥ 0.95 | redline |
| Longest recovery (calendar days) | 706 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 95.63× (USD 214.20 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 67 trades; 9.99 years; 2020 and 2022: yes; worst -72.18% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | redline |
| Annual stability | 70.00% profitable; 1 consecutive loss years; 280.22% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 92.31% at PF ≥ 1.40; 26 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 122.66%; annualized return 151.49% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | pass |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.57; net USD 14,201.34. |
| 2. Remove top 2% of trades (minimum 5 winners) | fail | Removed 5 of 5 requested; PF 0.91; net USD -2,189.38. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 2; additional grid trials: 26; DSR N: 28. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2016-01-04 to 2022-12-30 | 47 | 1.42 | 38.34% |
| OOS | 2023-01-03 to 2025-12-31 | 20 | 1.75 | 58.08% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2016 | 1,801.80 | -28.16% |
| 2017 | 1,962.50 | 144.47% |
| 2018 | 2,605.90 | -10.54% |
| 2019 | 2,548.40 | 50.69% |
| 2020 | 3,556.70 | 161.70% |
| 2021 | 5,074.20 | 21.98% |
| 2022 | 6,594.20 | -72.18% |
| 2023 | 4,378.20 | 126.52% |
| 2024 | 6,688.00 | 36.86% |
| 2025 | 8,467.00 | 10.57% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## Trial ledger and scope

Two frozen hypotheses: long-only with bear-flat filter (baseline), and the same parameters with strict bear shorts enabled. No TV runs or searches beyond the mandatory plateau. The three distinct axes each have three points, so the plateau adds 26 noncenter parameter combinations; the total target of 15–25 is therefore exceeded (**final N = 28**). Stress, holdout, walk-forward, and hourly verification replay existing configurations without retuning.

Yahoo daily data is a 60m/4H architecture fallback at 1D/4D, not evidence of five-year intraday performance. Yahoo continuous roll handling has not been independently reconciled. QC is not run.

## Frozen hypothesis comparison (daily fallback)

| Mode | Trades | PF | Annualized return | EOD drawdown | Recovery days |
|---|---:|---:|---:|---:|---:|
| Long-only | 67 | 1.58 | 44.22% | 135.56% | 706 |
| Bidirectional | 85 | 1.20 | 28.91% | 182.67% | 706 |

## Expanding walk-forward (frozen long-only parameters)

Each fold uses expanding history for indicator warm-up and holds parameters fixed; it starts the test year flat and skips any inherited trade until the next flat target. PF and annualized return retention targets are both 70%. These retrospective folds do not replace independent forward data.

| IS | OOS | IS PF / return | OOS PF / return | PF / return retention | OOS trades |
|---|---|---:|---:|---:|---:|
| 2016–2019 | 2020 | 1.65 / 39.19% | 6.18 / 150.46% | 375.09% / 383.96% | 7 |
| 2016–2020 | 2021 | 2.47 / 63.71% | 1.27 / 15.48% | 51.37% / 24.30% | 8 |
| 2016–2021 | 2022 | 2.12 / 56.75% | 0.00 / -55.70% | 0.00% / -98.14% | 3 |
| 2016–2022 | 2023 | 1.42 / 38.34% | 2.50 / 127.98% | 176.01% / 333.84% | 7 |
| 2016–2023 | 2024 | 1.66 / 49.39% | 1.97 / 51.28% | 118.19% / 103.82% | 6 |
| 2016–2024 | 2025 | 1.67 / 47.96% | 1.19 / 10.60% | 71.31% / 22.11% | 7 |

## True 60m/4H execution verification (not acceptance)

Yahoo returned 13,634 NQ hourly rows. Excluded 28 off-grid rows rather than relabeling them as 60m; incomplete Globex 4H buckets do not update the HTF regime. Hourly OHLC is not adjusted by yfinance. NQ index points use the MNQ multiplier.

Loaded 13,552 60m bars across 609 sessions (2024-08-08 to 2026-12-28); 292 trades, PF 1.22. Using 2025 onward for full start-of-year benchmarks, session-EOD drawdown 66.02%, recovery 196 days. This short verification history omits 2020 and 2022.

Reproduce from the repository root with `python -m mnq_factory.evaluate_mtf_smooth_swing`
(install `yfinance` separately for hourly verification). Yahoo's hourly retention is
rolling, so older input bars may no longer be available on a later rerun.
