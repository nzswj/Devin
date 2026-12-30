# Wave 7 MNQ forensic audit and V1.2 scorecard

**淘汰 — do not advance to paper trading or QuantConnect.** None of the 18 IS
configurations met the 20% drawdown or 180-day recovery targets. The locked
momentum candidate also breached both redlines on the holdout.

## What the audit established

- PR #10 filled a stop-triggered flat signal at the next bar's open, not at the
  stop price. The opt-in 5m engine now fills a resting stop at the trigger or
  adverse gap-open, with slippage; if both orders touch, the stop wins. A profit
  limit gets no opening-gap improvement.
- All three release resolutions agree on 27 dated-symbol switches; 20 occur
  within a Globex trading session. The old-close/new-open differences are
  −77.50 to +423.00 points (−$155 to +$846), median absolute 178 points.
  These differences include any intervening market move, not just basis.
  The stock engine marked a holding across the splice even if it exited at the
  new open. The June 2026 three-bar replay now exits at 29,677.00, before the
  30,100.00 new open, with −$7 actual gross and $0 splice P&L. Aggregation
  no longer mixes contracts. Raw discontinuities remain visible to indicators.
- Replays of PR #15 and #17 found zero exposure through any switch, with
  published DD/recovery reproduced (21.67%/477d and 30.62%/397d). Phantom P&L
  therefore did not drive those failures. PR #17's published resting-stop
  sensitivity reduced OOS DD to 22.51% but lengthened recovery to 448 days.
  PR #17's 1.50 PF was full-period; OOS PF was 1.36.
- Annual B is the first Globex session's final unadjusted close × $2 × 20%.
  Sessions and RTH use `America/New_York`: 09:30 ET is 14:30 UTC before spring
  DST and 13:30 UTC after. Equity adds session P&L/B without compounding.

## Protocol and exact IS ledger

The 5m asset SHA-256 was
`e8f3d5368553f22ab9789a7fe7bf3391f871b2be23936d6c2c476058173bda20`.
Selection used only 2020–2023 sessions. The nominal holdout was January 1,
2024–December 31, 2026; the release ends November 26, 2026, so no December
coverage is claimed. Prior waves already published results for these years;
they were not used to tune the Wave 7 configurations.

Each archetype declared one selectable center and its eight ±20% neighbors in
advance. Centers were ranked by the number of seven IS targets met (DD,
recovery, PF, annual return, Sharpe, 2× PF, R/DD), then their weakest ratio to
target, then R/DD. Neighbors were diagnostics, not selectable centers: promoting
a boundary point would leave its complete centered grid untested. Trial 8 was
the only row above 22% annual return, but had 60.13% DD and 688d recovery.
Trial 1 was locked before running OOS. **N = 18** includes both centers and
all 16 neighbors; 2×-cost stress is part of each trial, not another parameter
configuration. The single OOS pass computed baseline and 2× cost stress for the
locked configuration only. Full-period metrics concatenate the two flat
segments without re-running OOS.

Both structures trade at most once per day, after the 10:00 ET opening range,
with next-open entries and flatten at the 15:50 ET open. They skip the first
session of each year (its closing benchmark was not yet known), scheduled early
closes, and preannounced roll sessions. An unscheduled switch closes exposure
at the outgoing contract's last close and blocks entries from the switch onward;
it does not invalidate earlier trades. No indicator carries across sessions
or contracts. Momentum uses an opening-range band and session VWAP;
compression uses a 6-bar channel compressed versus the prior 18 bars, or a
one-bar VWAP reclaim. Stops are the lower of half the opening-range width
and the cap after round-trip costs, rounded down to a tick from the entry
open. The cap is nominal; a gap can exceed it.

| # | Archetype | Stop/B | Entry scale | Target R | Trades | Ann | Max DD | R/DD | PF | 2× PF | Sharpe | Recovery d |
|--:|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| 1 | momentum | 1.25% | 1.00 | 3 | 938 | 5.07% | 53.68% | 0.095 | 1.018 | 0.986 | 0.163 | 732 |
| 2 | momentum | 1.00% | 0.80 | 3 | 966 | 4.83% | 49.25% | 0.098 | 1.048 | 0.997 | 0.185 | 820 |
| 3 | momentum | 1.00% | 1.00 | 3 | 938 | 0.84% | 39.50% | 0.021 | 0.989 | 0.923 | 0.033 | 1339 |
| 4 | momentum | 1.00% | 1.20 | 3 | 901 | 5.70% | 52.54% | 0.109 | 1.011 | 0.949 | 0.229 | 709 |
| 5 | momentum | 1.25% | 0.80 | 3 | 966 | 5.28% | 56.46% | 0.094 | 1.042 | 0.980 | 0.166 | 629 |
| 6 | momentum | 1.25% | 1.20 | 3 | 901 | -0.98% | 48.71% | -0.020 | 0.984 | 0.965 | -0.033 | 732 |
| 7 | momentum | 1.50% | 0.80 | 3 | 966 | 17.34% | 53.77% | 0.322 | 1.092 | 1.037 | 0.467 | 566 |
| 8 | momentum | 1.50% | 1.00 | 3 | 938 | 22.67% | 60.13% | 0.377 | 1.106 | 1.016 | 0.621 | 688 |
| 9 | momentum | 1.50% | 1.20 | 3 | 901 | 17.95% | 43.60% | 0.412 | 1.077 | 0.984 | 0.510 | 307 |
| 10 | compression | 1.25% | 0.50 | 2 | 962 | -12.15% | 67.80% | -0.179 | 0.942 | 0.876 | -0.473 | 1253 |
| 11 | compression | 1.00% | 0.40 | 2 | 938 | -10.99% | 57.24% | -0.192 | 0.930 | 0.847 | -0.533 | 1242 |
| 12 | compression | 1.00% | 0.50 | 2 | 962 | -12.36% | 61.82% | -0.200 | 0.928 | 0.839 | -0.593 | 1242 |
| 13 | compression | 1.00% | 0.60 | 2 | 972 | -12.32% | 69.02% | -0.178 | 0.929 | 0.838 | -0.587 | 1242 |
| 14 | compression | 1.25% | 0.40 | 2 | 938 | -14.29% | 74.09% | -0.193 | 0.924 | 0.855 | -0.565 | 1253 |
| 15 | compression | 1.25% | 0.60 | 2 | 972 | -11.66% | 71.70% | -0.163 | 0.943 | 0.884 | -0.452 | 1253 |
| 16 | compression | 1.50% | 0.40 | 2 | 938 | -13.12% | 103.56% | -0.127 | 0.927 | 0.871 | -0.444 | 1247 |
| 17 | compression | 1.50% | 0.50 | 2 | 962 | -16.33% | 112.78% | -0.145 | 0.922 | 0.869 | -0.547 | 1247 |
| 18 | compression | 1.50% | 0.60 | 2 | 972 | -17.55% | 120.48% | -0.146 | 0.916 | 0.871 | -0.586 | 1247 |

## V1.2 scorecard — frozen momentum, 1.25% stop, 1.00 band, 3R

| Metric | Full result | 达标 target | Status |
|---|---:|---|---|
| Simple annualized net | 10.4663% (monthly 0.87%) | ≥22% | Redline |
| Maximum DD | 53.6801% | ≤20% | Redline |
| Return/DD | 0.195 | ≥1.30 | Redline |
| PF / double-cost PF | 1.0558 / 1.0274 | ≥1.60 / ≥1.35 | Redline |
| Daily-equity Sharpe | 0.3427 | ≥1.00 | Redline |
| Deflated Sharpe | 0.1702 (N=18) | ≥0.80 | Redline |
| Longest recovery | 897d; underwater at end | ≤180d | Redline |
| Net expectancy / round-trip cost | 1.30× ($2.92 / $2.24) | ≥4× | Redline |
| Sample / regime coverage | 1,618 trades, 6.90y; includes 2020, 2022 | ≥250 and ≥5y including both | Pass |
| Annual stability | 4/7 profitable; 2 successive losing years; 34.86% cumulative without best year | ≥70%; no consecutive losing years | Redline |
| IS ±20% plateau | 0/8 at PF ≥1.30; 0/8 at PF ≥1.40 | ≥70% at PF ≥1.30 | Redline |
| OOS retention | PF 106.98%; annual return 353.05% | ≥70% on both | Pass |

| Hard gate | Status | Evidence |
|---|---|---|
| 1. Double costs | Fail | PF 1.0274; net +$2,329.36 |
| 2. Remove best 2%, minimum five | Fail | 33 removed; PF 0.91; net −$7,531.90 |
| 3. No normalization inflation | Pass | Annual B; daily-equity Sharpe |
| 4. Independent QC replication | Pending | Not run |
| 5. One contract | Pass | Fixed ±1 or flat; no sizing/compounding |
| 6. Parameter plateau | Fail | 0/8 IS neighbors cleared PF 1.30, including all four axial neighbors |
| 7. Register every trial | Pass | 18 total, zero extra trials after lock |

| Slice | Trades | Net USD | Ann | DD | R/DD | PF | 2× PF | Sharpe | DSR | Recovery |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| IS, 2020-01-02–2023-12-29 | 938 | 716.88 | 5.0738% | 53.6801% | 0.095 | 1.0181 | 0.9862 | 0.1633 | 0.0628 | 732d |
| OOS, 2024-01-02–2026-11-26 | 680 | 4,002.80 | 17.9131% | 31.1692% | 0.575 | 1.0892 | 1.0636 | 0.5988 | 0.2011 | 316d |
| Full | 1,618 | 4,719.68 | 10.4663% | 53.6801% | 0.195 | 1.0558 | 1.0274 | 0.3427 | 0.1702 | 897d |

| Year | B (USD) | Net return / B |
|---|--:|--:|
| 2020 | 3,560.50 | 5.76% |
| 2021 | 5,075.50 | 31.28% |
| 2022 | 6,597.80 | -15.36% |
| 2023 | 4,377.00 | -1.43% |
| 2024 | 6,692.60 | 37.38% |
| 2025 | 8,473.20 | -1.04% |
| 2026, partial | 10,157.50 | 15.64% |

## Why the risk cap did not solve drawdown

For daily net dollar P&L `P[d]`, equity is
`E[t] = Σ(d ≤ t) P[d] / B[year(d)]`. A 20% bound requires that **every**
peak-to-later-date sum stay at or above −0.20. The 1.25% cap bounds a single
nominal stop, not the sum: 16 full 1.25% losses with no offsetting gains
exhaust the entire budget, even without a gapped stop. The OOS interval
2024-12-02 to 2025-03-07 summed to **−31.1692%**, equivalent to **24.94**
nominal 1.25%-B risk units, not necessarily 25 consecutive losing trades.
The peak was not regained until 2025-10-14 (**316 calendar days**).
The deepest full-period interval, 2020-04-29 to 2021-04-12, summed to
**−53.6801%** (42.94 nominal risk units); a separate full-period drawdown
set the 897-day recovery metric. OOS retention passed only relative to a
weak IS baseline; it did not establish adequate absolute edge. A qualifying
strategy needs fewer or smaller clusters of net normalized losses and timely
offsetting gains, not merely smaller single stops.

## Reproduction

With a fresh working directory and the four licensed release assets:

```sh
python scripts/wave7.py select /path/to/release /path/to/empty-work-dir
python scripts/wave7.py holdout /path/to/release /path/to/same-work-dir
pytest
```

The runner writes the exact numeric IS ledger before the winner file; holdout
creates its output exclusively and will not overwrite an existing result.
