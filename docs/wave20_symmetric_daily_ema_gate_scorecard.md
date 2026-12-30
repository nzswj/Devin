# Wave 20 — Symmetric causal daily EMA alignment, V1.2

Sealed IS sessions: 2020-01-02–2023-12-29; release holdout: 2024-01-02–2026-11-27. Cumulative M: 339 → 343 before selection.

The PR #39 arbiter fills one MNQ on raw 1m Bar Magnifier prices; PR #15/17 signal on 15m and PR #36 on 5m, both derived from 1m. Costs: $0.62 commission and one tick per side. Annual B and daily-equity Sharpe follow V1.2.

The previous session's back-adjusted RTH close minus its EMA determines the eligible side. The calculation removes observed contract gaps on a fixed basis and lags the spread one session. Strictly positive allows longs; strictly negative allows shorts. Equality, missing prior RTH and EMA warm-up block both sides. Only new entries are gated. A stop cap skips entries exceeding 1.75% of B.

The 12 sealed screen bars match PR #39 and PR #45. The full V1.2 ≥250-trade/≥5-year sample bar, plateau and OOS retention belong to certification; the four-year IS screen is not certification.

| Trial | EMA | Stop cap | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | — | — | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥200 | ≥70% | <2 | — |
| 01 | 20 | — | 49.02% | 16.54% | 2.964 | 1.654 | 1.565 | 1.703 | 0.7292 | 257 | 9.76 | 449 | 100.00% | 0 | Fail: dsr, recovery_days |
| 02 | 50 | — | 45.50% | 13.79% | 3.301 | 1.615 | 1.529 | 1.583 | 0.6243 | 241 | 9.45 | 434 | 100.00% | 0 | Fail: dsr, recovery_days |
| 03 | 20 | 1.75% | 31.33% | 20.82% | 1.505 | 1.654 | 1.549 | 1.374 | 0.4226 | 269 | 8.43 | 349 | 100.00% | 0 | Fail: max_drawdown, dsr, recovery_days |
| 04 | 50 | 1.75% | 33.92% | 12.00% | 2.826 | 1.719 | 1.613 | 1.468 | 0.5179 | 228 | 9.37 | 338 | 100.00% | 0 | Fail: dsr, recovery_days |

**淘汰 — 0/4 passed IS. No Wave 20 OOS evaluation.** Plateau, combined Python hard gates, family correlations, Tradeify 50K and QuantConnect were not evaluated. M remains 343.
