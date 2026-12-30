# Wave 8 Track 1 — 15m RTH MNQ IS screen

**V1.2 IS decision: 淘汰 (eliminated).** All 16 tested configurations breached
the maximum drawdown redline (>22%) or the recovery redline (>300 calendar
days). No winner was frozen. The 2024–2026 holdout was not evaluated.

## Protocol

- One MNQ contract, no compounding. Yearly benchmark B is the first Globex
  session close × $2 per point × 20%. Sharpe uses daily equity normalized by B.
- Data: the 15m bars and roll dates from the `data-mnq-2020-2026` release.
  Only 2020–2023 sessions entered the IS screen.
- Entries require a prior-session SMA trend, RTH VWAP alignment, a directional
  opening-window move scaled by prior-session 14-day ATR, and an opening-range
  cap. The strategy skips roll and early-close days and does not re-enter
  after a stop. The audited engine executes an intrabar resting ATR stop or
  exits at the 15:45 ET open; no profit target is used.
- Baseline costs: $0.62 commission and one tick per side. The 2× stress
  doubles both. The IS grid used fixed stops (no breakeven adjustment).
- Registered trials: **N=16**. Trials 17–20, the plateau, and the holdout were
  not run after the IS elimination. A full-period 12-metric scorecard, the
  aggregate Python gate results, and an independent QC reproduction are
  unavailable; none is inferred from IS.

## Verified IS results

These are the original screen results from `32b68b7`, before the stop-tick
rounding correction. The corrected strategy was unit-tested but not re-run
against the historical data.

| Trial | SMA / OR bars / min move / stop ATR / shorts / max OR | Trades | Trades/yr | Ann. ret. | Max DD | R/DD | PF | PF 2× | Sharpe | Recovery d | Win years |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 20 / 2 / 0.25 / 0.35 / True / 1.0 | 163 | 40.8 | 31.87% | 29.26% | 1.089 | 1.531 | 1.495 | 1.074 | 280 | 3/4 |
| 2 | 20 / 2 / 0.25 / 0.50 / False / 1.0 | 95 | 23.8 | 17.81% | 33.01% | 0.540 | 1.560 | 1.522 | 0.799 | 395 | 3/4 |
| 3 | 20 / 2 / 0.35 / 0.35 / False / 1.0 | 48 | 12.0 | 8.37% | 20.22% | 0.414 | 1.519 | 1.477 | 0.590 | 831 | 4/4 |
| 4 | 20 / 2 / 0.35 / 0.50 / True / 1.0 | 79 | 19.8 | 18.70% | 25.91% | 0.722 | 1.632 | 1.600 | 0.763 | 546 | 3/4 |
| 5 | 20 / 4 / 0.25 / 0.35 / False / 1.0 | 131 | 32.8 | 8.46% | 34.18% | 0.248 | 1.226 | 1.189 | 0.391 | 681 | 3/4 |
| 6 | 20 / 4 / 0.25 / 0.50 / True / 1.0 | 204 | 51.1 | 18.51% | 38.06% | 0.486 | 1.260 | 1.229 | 0.613 | 249 | 4/4 |
| 7 | 20 / 4 / 0.35 / 0.35 / True / 1.0 | 132 | 33.1 | 19.09% | 21.01% | 0.908 | 1.561 | 1.519 | 0.882 | 553 | 3/4 |
| 8 | 20 / 4 / 0.35 / 0.50 / False / 1.0 | 82 | 20.5 | 10.39% | 26.72% | 0.389 | 1.493 | 1.450 | 0.610 | 652 | 3/4 |
| 9 | 50 / 2 / 0.25 / 0.35 / False / 1.0 | 91 | 22.8 | 12.53% | 38.80% | 0.323 | 1.422 | 1.382 | 0.616 | 872 | 3/4 |
| 10 | 50 / 2 / 0.25 / 0.50 / True / 1.0 | 151 | 37.8 | 12.76% | 59.50% | 0.214 | 1.165 | 1.141 | 0.406 | 991 | 2/4 |
| 11 | 50 / 2 / 0.35 / 0.35 / True / 1.0 | 72 | 18.0 | 18.51% | 25.47% | 0.727 | 1.798 | 1.757 | 0.877 | 392 | 3/4 |
| 12 | 50 / 2 / 0.35 / 0.50 / False / 1.0 | 47 | 11.8 | 1.74% | 31.58% | 0.055 | 1.172 | 1.143 | 0.108 | 872 | 3/4 |
| 13 | 50 / 4 / 0.25 / 0.35 / True / 1.0 | 192 | 48.1 | 9.37% | 34.91% | 0.268 | 1.148 | 1.117 | 0.349 | 591 | 2/4 |
| 14 | 50 / 4 / 0.25 / 0.50 / False / 1.0 | 124 | 31.1 | 5.91% | 24.09% | 0.245 | 1.186 | 1.150 | 0.271 | 679 | 3/4 |
| 15 | 50 / 4 / 0.35 / 0.35 / False / 1.0 | 77 | 19.3 | 5.03% | 29.41% | 0.171 | 1.246 | 1.206 | 0.331 | 695 | 3/4 |
| 16 | 50 / 4 / 0.35 / 0.50 / True / 1.0 | 122 | 30.6 | 18.23% | 17.39% | 1.049 | 1.502 | 1.463 | 0.837 | 364 | 3/4 |

Trial 1 had the best return/drawdown ratio among the 16 trials (1.089 with
163 trades), but its 29.26% drawdown disqualified it. Trial 6 was the only
configuration in the 50–80 trades/year target band; its 38.06% drawdown and
1.229 PF at double costs both disqualified it. Trial 16 was the only one to
meet the ticket's ≤18% drawdown target, but its recovery took 364 days.

The original implementation test run, `python -m pytest -v`, reported
`217 passed in 31.90s`.
