# RTH intraday momentum (15m MNQ) scorecard

**Verdict: 淘汰 under V1.2. Do not paper trade or deploy.** In-sample (2020–2023)
clears the 达标 lines, but the untouched 2024–2026 holdout does not: maximum
drawdown 30.62% (redline > 22%), recovery 397 days (redline > 300), and
annualized return retention 51.6% (needs ≥ 70%). QuantConnect reproduction has
not been run.

Strategy: `mnq_factory/strategies/rth_intraday_momentum.py`. Data: release
`data-mnq-2020-2026`, asset `mnq_15m_2020_2026.csv.gz` (decompressed to CSV).

```sh
python -m mnq_factory.cli --strategy-spec mnq_factory.strategies.rth_intraday_momentum:RthIntradayMomentum \
  --timeframe 15m --provider local --data-file mnq_15m_2020_2026.csv --data-timeframe 15m \
  --data-timezone UTC --start 2020-01-01 --end 2026-11-26 --trials 25 --in-sample-fraction 0.579227
```

The fraction puts the holdout boundary at 2024-01-02. A first run used 0.578903,
which put the single session 2023-12-29 in the holdout; parameters were not
changed between or after the two runs.

## Segments and sensitivity

| Slice | Annualized | Max DD | Sharpe | PF | Trades | Recovery days | Net USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| IS 2020–2023 | 55.57% | 16.73% | 1.72 | 1.64 | 455 | 132 | 11,531 |
| OOS 2024–2026 | 28.68% | 30.62% | 1.15 | 1.36 | 310 | 397 | 6,581 |
| OOS, resting stop¹ | 15.71% | 22.51% | 0.72 | 1.22 | 310 | 448 | 3,524 |

¹ Not the scored model. The factory exits a touched stop at the next 15m open;
this fills it at the stop price (or the bar's open if gapped). The stop is tight
(0.15 × daily RTH range), so results depend materially on the fill model.

On IS data alone all 80 ±20% neighbors have PF ≥ 1.40. On the full sample 97.5%
have PF ≥ 1.30 and 67.5% have PF ≥ 1.40.

## Registered in-sample trials (N = 25)

Each was run on 2020–2023 only. Trial 25 was frozen. DSR uses N = 105
(25 plus the 80 plateau neighbors). Choosing the best of 25 on a path-dependent
drawdown favors in-sample results.

| # | Configuration | Annualized | Max DD | PF | Sharpe | Trades | Recovery days |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | noise-area paper baseline: 30m checks, VWAP/band trail, 0.5ATR stop | 54.2% | 49.3% | 1.30 | 1.31 | 838 | 342 |
| 2 | opening drive: 10:00 |ret from prior close|>0 + VWAP, hold to 15:45 | 46.4% | 68.0% | 1.14 | 0.76 | 657 | 323 |
| 3 | opening drive 0.25 ATR, hold to close | 27.9% | 44.0% | 1.15 | 0.59 | 418 | 472 |
| 4 | noise-area, hold to close (no trail) | 75.5% | 33.6% | 1.37 | 1.48 | 625 | 142 |
| 5 | hold, stop 0.3ATR | 62.3% | 65.0% | 1.31 | 1.32 | 759 | 230 |
| 6 | hold, stop 0.3, 1 entry/day | 58.3% | 52.2% | 1.36 | 1.31 | 577 | 218 |
| 7 | hold, stop 0.3, band 1.3 | 57.2% | 25.3% | 1.46 | 1.49 | 455 | 122 |
| 8 | hold, stop 0.3, entries until 12:00 | 47.2% | 43.3% | 1.31 | 1.13 | 485 | 254 |
| 9 | trail, stop 0.3 | 52.7% | 60.8% | 1.29 | 1.26 | 902 | 342 |
| 10 | hold, stop 0.3, 20d trend filter | 37.8% | 43.8% | 1.48 | 1.15 | 300 | 544 |
| 11 | band 1.5 stop 0.3 | 40.9% | 29.5% | 1.40 | 1.16 | 382 | 170 |
| 12 | band 1.3 stop 0.5 | 66.1% | 30.6% | 1.45 | 1.51 | 455 | 127 |
| 13 | band 1.3 stop 0.2 | 62.5% | 29.3% | 1.66 | 1.87 | 455 | 93 |
| 14 | band 1.3 stop 0.3 no staged locks | 68.2% | 26.9% | 1.47 | 1.63 | 455 | 121 |
| 15 | band 1.6 stop 0.3 | 44.2% | 33.6% | 1.50 | 1.33 | 340 | 150 |
| 16 | band 1.3 stop 0.3 lookback 28 | 37.1% | 52.2% | 1.30 | 0.94 | 433 | 204 |
| 17 | band 1.3 stop 0.15 | 42.1% | 19.3% | 1.50 | 1.44 | 455 | 135 |
| 18 | band 1.3 stop 0.2 no staged locks | 71.4% | 34.1% | 1.60 | 1.86 | 455 | 183 |
| 19 | band 1.3 stop 0.2 with band/VWAP trail | 43.8% | 21.6% | 1.54 | 1.45 | 455 | 191 |
| 20 | band 1.2 stop 0.2 | 58.9% | 33.7% | 1.53 | 1.69 | 503 | 163 |
| 21 | band 1.3 stop 0.15 no staged locks | 53.7% | 35.8% | 1.51 | 1.52 | 455 | 167 |
| 22 | band 1.3 stop 0.15 check every 15m | 46.6% | 21.0% | 1.50 | 1.47 | 489 | 141 |
| 23 | band 1.3 stop 0.15 staged 2R/BE 4R/2R | 54.8% | 22.3% | 1.58 | 1.63 | 455 | 149 |
| 24 | band 1.3 stop 0.13 staged 2R/BE 4R/2R | 55.1% | 24.4% | 1.67 | 1.70 | 455 | 191 |
| 25 | band 1.3 stop 0.15 staged 1.5R/BE 3R/1R | 55.6% | 16.7% | 1.64 | 1.72 | 455 | 132 |

---

# MNQ scorecard: `rth_intraday_momentum` — **淘汰**

2020-01-02 to 2026-11-26 (162,800 15m bars across 1,786 sessions). Sources: `local OHLCV` × 162,800.
Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 18,111.90.
Parameters: `band_mult=1.3`, `lookback=14`, `stop_atr=0.15`, `stage_r=1.5`, `atr_period=14`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 44.19% (monthly 3.68%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 30.62% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 1.44 | ≥ 1.30 | ≥ 2.00 | pass |
| Profit factor | 1.50 (2× 1.44) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | below |
| Daily-equity Sharpe | 1.50 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9504 (N=105) | ≥ 0.80 | ≥ 0.95 | champion |
| Longest recovery (calendar days) | 397 (open drawdown at end: no) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 10.57× (USD 23.68 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 765 trades; 6.90 years; 2020 and 2022: yes; worst -15.52% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | pass |
| Annual stability | 85.71% profitable; 1 consecutive loss years; 223.05% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 97.50% at PF ≥ 1.30; 67.50% at PF ≥ 1.40; 80 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | pass |
| Out-of-sample retention | PF 83.45%; annualized return 51.61% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.44; net USD 16,398.30. |
| 2. Remove top 2% of trades (minimum 5 winners) | pass | Removed 16 of 16 requested; PF 1.18; net USD 6,635.24. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 97.50%. |
| 7. Register all trials | pass | Input including baseline: 25; additional grid trials: 80; DSR N: 105. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 455 | 1.64 | 55.57% |
| OOS | 2024-01-02 to 2026-11-26 | 310 | 1.36 | 28.68% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,560.50 | 45.03% |
| 2021 | 5,075.50 | 52.90% |
| 2022 | 6,597.80 | 81.99% |
| 2023 | 4,377.00 | 41.89% |
| 2024 | 6,692.60 | 61.63% |
| 2025 | 8,473.20 | -15.52% |
| 2026 | 10,157.50 | 37.13% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.
