# Wave 8 Track 2 — MNQ afternoon drift, V1.2

**淘汰 — do not advance to paper trading or QuantConnect.** Locked Center #2 lost
money in each holdout year. Full-period maximum drawdown was **84.75%**;
profit factor was **1.2234**, and longest recovery was **573 days**. The
IS plateau passed, but OOS retention and two Python hard gates failed.

## Strategy and data

- One MNQ contract long or short, no sizing or compounding. Pure, start-stamped
  15m bars from the `data-mnq-2020-2026` release. Signals use RTH only, on the
  13:15–15:00 ET bars at their close, for 13:30–15:15 ET next-open entry.
  The 15:45 bar requests a flat position at 16:00 ET; there is no 15:55 open on this grid.
- ATR is the rolling mean of 14 completed, full RTH session true ranges, shifted
  by one session. Prior closes are not used across a contract switch to compute
  true range. Use the current 09:30 open and cumulative RTH VWAP; require trend
  return from that open of at least 0.35 ATR in the trade direction, a close on
  the corresponding side of VWAP, and a confirming candle body. Block signals
  above 3.5% ATR / prior RTH close or 1.8 ATR of running RTH range.
- At the signal close, fix a stop 0.50 ATR away for the locked center. PR #29's
  audited resting stop is live on the entry bar, fills at the trigger or
  adverse opening gap plus slippage, and does not re-enter after a stop.
  No profit target. Skip explicit and detected roll sessions, scheduled early
  closes, and the first session of each year.
- Costs: $0.62 commission plus one tick of slippage per side, $2.24 round trip.
  Double both for the stress run. Normalize daily net P&L by annual B (first
  Globex session's final close × $2 × 20%). Results cover 1,786 Globex sessions
  from 2020-01-02 to 2026-11-26; 2026 is partial.

## IS selection and ±20% plateau

The 12 predeclared centers were ranked by fewer V1.2 redlines and failed
assessable gates, then fewer misses of the 20% drawdown and 180-day recovery
targets, then higher PF and return/drawdown. No center met either risk target.
Center #2 (shorts enabled, 0.35 ATR minimum move, 0.50 ATR stop) was locked
before OOS. The eight joint ±20% neighbors were IS diagnostics only. All eight
cleared both PF 1.30 and PF 1.40, including all four axial neighbors. **N=20**
counts every center and neighbor; paired cost stress is not a new parameter
trial. The selection counts below exclude checks not yet assessable in IS.

| # | Kind | Short | Min ret/ATR | Stop/ATR | Trades | Annual | Max DD | Recovery d | PF | 2× PF | R/DD | Sharpe | Redlines | Failed gates |
|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | center | yes | 0.350 | 0.350 | 599 | 69.73% | 26.71% | 187 | 1.567 | 1.504 | 2.611 | 1.833 | 1 | 0 |
| 2 | center | yes | 0.350 | 0.500 | 599 | 72.60% | 27.33% | 203 | 1.590 | 1.528 | 2.656 | 1.842 | 1 | 0 |
| 3 | center | yes | 0.550 | 0.350 | 365 | 38.53% | 42.84% | 532 | 1.522 | 1.461 | 0.899 | 1.319 | 3 | 0 |
| 4 | center | yes | 0.550 | 0.500 | 365 | 41.00% | 45.80% | 532 | 1.557 | 1.495 | 0.895 | 1.352 | 3 | 0 |
| 5 | center | yes | 0.750 | 0.350 | 217 | 15.61% | 59.95% | 606 | 1.394 | 1.338 | 0.260 | 0.700 | 8 | 0 |
| 6 | center | yes | 0.750 | 0.500 | 217 | 16.13% | 61.71% | 602 | 1.410 | 1.353 | 0.261 | 0.701 | 8 | 0 |
| 7 | center | no | 0.350 | 0.350 | 327 | 30.12% | 33.16% | 546 | 1.563 | 1.491 | 0.908 | 1.288 | 3 | 0 |
| 8 | center | no | 0.350 | 0.500 | 327 | 29.42% | 33.85% | 545 | 1.550 | 1.481 | 0.869 | 1.191 | 3 | 0 |
| 9 | center | no | 0.550 | 0.350 | 191 | 12.49% | 43.78% | 761 | 1.475 | 1.402 | 0.285 | 0.719 | 8 | 0 |
| 10 | center | no | 0.550 | 0.500 | 191 | 11.47% | 51.14% | 982 | 1.455 | 1.385 | 0.224 | 0.629 | 8 | 0 |
| 11 | center | no | 0.750 | 0.350 | 102 | 4.31% | 31.73% | 824 | 1.408 | 1.332 | 0.136 | 0.347 | 9 | 1 |
| 12 | center | no | 0.750 | 0.500 | 102 | 4.30% | 33.84% | 824 | 1.401 | 1.327 | 0.127 | 0.335 | 9 | 1 |
| 13 | neighbor | yes | 0.280 | 0.400 | 667 | 74.47% | 29.13% | 218 | 1.553 | 1.491 | 2.557 | 1.857 | 1 | 0 |
| 14 | neighbor | yes | 0.280 | 0.500 | 667 | 75.77% | 32.40% | 211 | 1.556 | 1.496 | 2.339 | 1.851 | 1 | 0 |
| 15 | neighbor | yes | 0.280 | 0.600 | 667 | 74.63% | 31.81% | 195 | 1.528 | 1.469 | 2.346 | 1.776 | 1 | 0 |
| 16 | neighbor | yes | 0.350 | 0.400 | 599 | 71.54% | 30.59% | 215 | 1.595 | 1.532 | 2.339 | 1.854 | 1 | 0 |
| 17 | neighbor | yes | 0.350 | 0.600 | 599 | 71.20% | 28.96% | 409 | 1.555 | 1.496 | 2.459 | 1.754 | 2 | 0 |
| 18 | neighbor | yes | 0.420 | 0.400 | 504 | 61.01% | 36.26% | 462 | 1.661 | 1.593 | 1.683 | 1.742 | 2 | 0 |
| 19 | neighbor | yes | 0.420 | 0.500 | 504 | 62.32% | 28.49% | 461 | 1.665 | 1.598 | 2.187 | 1.748 | 2 | 0 |
| 20 | neighbor | yes | 0.420 | 0.600 | 504 | 61.66% | 28.47% | 461 | 1.625 | 1.561 | 2.166 | 1.678 | 2 | 0 |

## Locked candidate: IS, OOS, and full period

The one holdout invocation tested only Center #2 at baseline and doubled
costs. OOS ATR inherits prior completed IS sessions; no OOS data informed
selection or the plateau. The locked IS replay reproduced the saved metrics
exactly. The 432 OOS trades lost $2,595.68 net, and OOS retained only 57.82% of
IS PF. The annualized return changed sign.

| Slice | Dates | Trades | Net USD | Ann. return | Max DD | Recovery | PF | 2× PF |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| IS | 2020-01-02–2023-12-29 | 599 | 15,729.31 | 72.60% | 27.33% | 203d | 1.5897 | 1.5276 |
| OOS | 2024-01-02–2026-11-26 | 432 | -2,595.68 | -9.91% | 84.75% | 573d | 0.9192 | 0.8908 |
| Full | 2020-01-02–2026-11-26 | 1,031 | 13,133.63 | 37.82% | 84.75% | 573d | 1.2234 | 1.1807 |

## V1.2 scorecard

OOS values are diagnostics; the full column determines formal acceptance.
Plateau and retention compare the named IS/OOS slices rather than being
recomputed as standalone metrics within the holdout.

| Metric | Locked OOS | Full | 达标 target | Full status |
|---|---|---|---|---|
| Simple annualized net | -9.91% (monthly -0.83%) | 37.82% (monthly 3.15%) | ≥22% (monthly ≥1.8%) | Champion |
| Maximum drawdown | 84.75% | 84.75% | ≤20% | Redline |
| Annual return / drawdown | -0.117 | 0.446 | ≥1.30 | Redline |
| PF / double-cost PF | 0.9192 / 0.8908 | 1.2234 / 1.1807 | ≥1.60 / ≥1.35 | Redline |
| Daily-equity Sharpe | -0.3221 | 1.0486 | ≥1.00 | Pass |
| Deflated Sharpe | 0.0080 (N=20) | 0.8223 (N=20) | ≥0.80 | Pass |
| Longest recovery | 573d; underwater at end | 573d; underwater at end | ≤180d | Redline |
| Net expectancy / round-trip cost | -2.68× (-$6.01 / $2.24) | 5.69× ($12.74 / $2.24) | ≥4× | Pass |
| Sample / regime coverage | 432 trades; 2.90y | 1,031 trades; 6.90y; includes 2020 and 2022; worst year -18.54% | ≥250 trades and ≥5y including both years | Pass |
| Annual stability | 0/3 profitable; 3 consecutive loss years | 4/7 profitable; 3 consecutive loss years; +117.59% without best year | ≥70% profitable, no consecutive loss years | Redline |
| IS ±20% plateau | IS only | 8/8 at PF ≥1.30; 8/8 at PF ≥1.40; no axial cliff | ≥70% at PF ≥1.30 | Champion |
| OOS retention | PF 57.82%; annual return -13.66% | PF 57.82%; annual return -13.66% | ≥70% on both | Redline |

| Hard gate | OOS diagnostic | Full status | Full evidence |
|---|---|---|---|
| 1. Double costs | Fail: PF 0.8908; net -$3,563.36 | Fail | PF 1.1807 < 1.30 despite net +$10,824.19 |
| 2. Remove best 2%, minimum five | Fail: 9 removed; PF 0.6958; net -$9,766.02 | Fail | 21 removed; PF 0.9900; net -$588.83 |
| 3. No normalization inflation | Pass | Pass | Annual B and daily-equity Sharpe |
| 4. Independent QC replication | Not run | Pending | Not a Python gate; strategy eliminated |
| 5. One contract | Pass | Pass | Fixed ±1 or flat; no sizing or compounding |
| 6. Parameter plateau | IS only | Pass | All eight IS neighbors cleared PF 1.30; no axial cliff |
| 7. Register all trials | Pass | Pass | N=20; no new configurations after lock |

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,560.50 | 42.19% |
| 2021 | 5,075.50 | 29.19% |
| 2022 | 6,597.80 | 143.44% |
| 2023 | 4,377.00 | 74.99% |
| 2024 | 6,692.60 | -0.42% |
| 2025 | 8,473.20 | -18.54% |
| 2026 through Nov 26 | 10,157.50 | -9.81% |

Neither IS (~150 trades/year) nor OOS (~149 trades/year) met the requested
50–100 frequency band. The 18% drawdown, 150-day recovery, and 1.60 PF targets
also failed. The high full-period annualized return does not offset those misses.

## Reproduction

Place `mnq_15m_2020_2026.csv.gz` and `mnq_roll_dates.csv` from the release in a
fresh working directory. Run selection, review and lock the result, then run
holdout only once:

```sh
python scripts/wave8_afternoon_drift.py select /path/to/work
python scripts/wave8_afternoon_drift.py holdout /path/to/work
pytest
```

The runner writes `wave8_select.json` and `wave8_holdout.json` exclusively.
Neither market data nor run artifacts are tracked in git.
