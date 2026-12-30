# Session-Scoped 4-Engine MNQ Arbiter — V1.2 evaluation

**Verdict: 淘汰 (reject).** The full-period strategy returned 26.72% annualized
but drew down 88.80%. It failed the cost-doubling, winner-trim, and parameter
plateau hard gates. OOS annual return retained 64.99% of IS, short of 70%.
No post-holdout tuning or QuantConnect reproduction was performed.

## Design and execution

| Priority | Engine | ET entry window | Signal |
|---|---|---|---|
| 1 | G | 09:30–10:15 | Cash open versus prior RTH close, divided by prior daily ATR(14); enter in the gap direction past ±0.35 if price confirms the direction from the open. |
| 2 | I | 09:45–11:30 | Fade an extreme bar (range ≥ 1.5× prior intraday ATR) closing near either extreme (IBS ≤ 0.15 or ≥ 0.85). |
| 3 | N | 10:00–14:30 | Cross the same-clock noise area `open × (1 ± k × σₜ)`, with `k = 1` and `σₜ` the mean absolute open-to-clock return over the prior 14 sessions (minimum 10 observations). |
| 4 | P | 13:00–15:00 | Buy RSI(2) ≤ 10 above EMA(50), or short RSI(2) ≥ 90 below EMA(50). |

These are distinct signal mechanisms, not a claim of statistically independent
returns. The window gates both the start of the signal bar and the next-open
fill; a fill exactly at the right endpoint is eligible. One contract can be
open, each engine gets at most one entry per day, and two net losing trades
halt all four engines for that session. The research uses the release's roll
dates; the standalone strategy uses the quarterly CME fallback when no dates
are supplied. On the verified tape, no baseline or stress trade crossed an
actual contract switch or its session's flatten deadline.

The initial stop uses signal-bar ATR(14) and the actual next-open fill. At
1R the stop locks break-even; at 2R it locks +1R and activates the ATR runner.
The standing stop is checked before tightening for the next bar, with stop
touches filled at the next open, not at the threshold. Positions flatten at the
15:55 ET open or earlier at scheduled holiday halts. Costs are $0.62 commission
and one 0.25-point tick of slippage per side ($2.24 round trip); the stress
case doubles both and recomputes the shared loss halt.

## V1.2 scorecard

Native Databento 5-minute MNQ: **488,263 bars / 1,786 sessions**. Requested
coverage 2020-01-01 to 2026-11-26, inclusive. Tradable coverage is 2020-01-02
to 2026-11-26 (IS ends 2023-12-29; OOS begins 2024-01-02). Fixed one contract
without compounding; each year's B is its first session's close × $2 × 20%.
Sharpe and DSR use normalized daily equity.

| V1.2 metric | Full 2020–2026 | IS 2020–2023 | Untouched OOS 2024–2026 | Full status |
|---|---:|---:|---:|---|
| Simple annualized net (monthly mean) | 26.72% (2.23%) | 31.37% (2.61%) | 20.39% (1.70%) | Pass |
| Maximum drawdown | 88.80% | 88.80% | 60.94% | Redline |
| Return / drawdown | 0.301 | 0.353 | 0.335 | Redline |
| PF (double-cost PF) | 1.0746 (1.0383) | 1.1036 (1.0607) | 1.0487 (1.0181) | Redline |
| Daily Sharpe | 0.435 | 0.486 | 0.358 | Redline |
| Deflated Sharpe, N = 11 | 0.320 | 0.261 | 0.155 | Redline |
| Longest recovery, calendar days | 651 | 651 | 255 | Redline |
| Average trade net (cost multiple) | $4.78 (2.13×) | $5.51 (2.46×) | $3.81 (1.70×) | Redline |
| Sample and cycle coverage | 2,843 / 6.90 y, incl. 2020 and 2022 | 1,616 / 3.99 y, incl. both | 1,227 / 2.90 y | Pass |
| Annual stability: profitable years; worst year; consecutive losses | 6/7; −34.66%; 1 | 3/4; −34.66%; 1 | 3/3; +10.56%; 0 | Pass |
| ±20% plateau (IS-only) | 0/8 with PF ≥ 1.30 | 0/8 with PF ≥ 1.30 | Not retuned | Redline |
| OOS retention: PF / annual return | 95.02% / 64.99% | Reference | 95.02% / 64.99% | Below |

The periods ended underwater. IS and OOS columns are diagnostics, not
independent five-year strategy certifications.

| V1.2 Python hard gate | Full | IS | OOS |
|---|---|---|---|
| #1 Double costs: PF ≥ 1.30 and positive net | **Fail** — 1.0383, $7,117.22 | Fail — 1.0607, $5,348.74 | Fail — 1.0181, $1,768.48 |
| #2 Remove top 2% winners (min. 5): PF ≥ 1.10 and positive net | **Fail** — 57 removed, PF 0.8299, −$30,965.64 | Fail — 33 removed, PF 0.8928, −$9,216.42 | Fail — 25 removed, PF 0.7830, −$20,843.48 |
| #3 Annual B and daily Sharpe | Pass | Pass | Pass |
| #5 Fixed single contract | Pass | Pass | Pass |
| #6 Parameter plateau | **Fail** — 0/8 ≥ 1.30 | Fail — 0/8 ≥ 1.30 | IS result only |
| #7 Registered trials | Pass — N = 11 | Pass | Same frozen N |

Gate #4 is external to Python: QC reproduction was not run after rejection.

| Year | Annual B | Net / B |
|---|---:|---:|
| 2020 | $3,560.50 | −34.66% |
| 2021 | $5,075.50 | +14.06% |
| 2022 | $6,597.80 | +137.17% |
| 2023 | $4,377.00 | +8.67% |
| 2024 | $6,692.60 | +28.87% |
| 2025 | $8,473.20 | +19.74% |
| 2026 through Nov. 26 | $10,157.50 | +10.56% |

| Engine | Full trades / net P&L | IS trades / net P&L | OOS trades / net P&L |
|---|---:|---:|---:|
| G | 482 / $6,281.82 | 266 / $3,955.66 | 216 / $2,326.16 |
| I | 1,041 / −$2,322.34 | 590 / −$3,027.60 | 451 / $705.26 |
| N | 756 / $8,929.56 | 432 / $6,639.32 | 324 / $2,290.24 |
| P | 564 / $697.64 | 328 / $1,341.78 | 236 / −$644.14 |
| **Total** | **2,843 / $13,586.68** | **1,616 / $8,909.16** | **1,227 / $4,677.52** |

## Frozen IS trials

The engine rules were held fixed. Search and plateau coverage apply to the two
shared risk parameters: stop ATR and runner ATR. Select on highest IS PF,
then highest IS annual return, then trial order; the eight other grid points
were tested on IS only for robustness, not candidate selection. Frozen before
OOS: trial **3**, stop **2.0** ATR, runner **3.0** ATR. Total registered
`N = 3 candidates + 8 neighbors = 11`; no TV trials. No axial neighbor
cleared PF 1.30, and none of the eight neighbors cleared PF 1.40.
An execution-calendar bug-fix replay changed some IS candidate and neighbor
PF values, but not the frozen configuration, holdout metrics, or verdict.

| Trial | Purpose | Stop ATR | Runner ATR | IS PF |
|---|---|---:|---:|---:|
| 1 | Candidate | 1.5 | 2.5 | 1.06779 |
| 2 | Candidate | 1.0 | 2.0 | 0.95372 |
| 3 | Selected | 2.0 | 3.0 | 1.10361 |
| 4 | Plateau | 1.6 | 2.4 | 1.06327 |
| 5 | Plateau | 1.6 | 3.0 | 1.06380 |
| 6 | Plateau | 1.6 | 3.6 | 1.05462 |
| 7 | Plateau | 2.0 | 2.4 | 1.09375 |
| 8 | Plateau | 2.0 | 3.6 | 1.09090 |
| 9 | Plateau | 2.4 | 2.4 | 1.11868 |
| 10 | Plateau | 2.4 | 3.0 | 1.12326 |
| 11 | Plateau | 2.4 | 3.6 | 1.13649 |

## Reproduction

The 15-minute file is downloaded for completeness, but it cannot execute the
15:55 ET exit and was not used. The two stages below enforce the fixed date
split, evaluate the frozen holdout, and export the trial ledger and scorecard
as JSON. OOS daily results also form the post-2023 part of the full-period
scorecard; no OOS parameter variants are run.

```sh
mkdir -p "$HOME/data/mnq_databento"
DATA="$HOME/data/mnq_databento"
gh release download data-mnq-2020-2026 --repo nzswj/Devin --dir "$DATA" \
  -p mnq_5m_2020_2026.csv.gz -p mnq_15m_2020_2026.csv.gz -p mnq_roll_dates.csv
python -m mnq_factory.session_4engine_research select \
  --data-dir "$DATA" --freeze "$DATA/track2-is.json"
python -m mnq_factory.session_4engine_research report \
  --data-dir "$DATA" --freeze "$DATA/track2-is.json" --output "$DATA/track2-v12.json"
```

Release SHA-256: 5m `e8f3d5368553f22ab9789a7fe7bf3391f871b2be23936d6c2c476058173bda20`;
roll calendar `95389503ddb7fc590e457dde291d85ff9da5ad5e3559a721f6d36782f2d9f3f8`.
Frozen IS ledger SHA-256:
`814eb72a4019b0a81a0ebd150a2479e1f55ac71ee29b74ee54d621c9fb38c84d`.
