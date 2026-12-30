# Wave 21 — Pure 5m three-window session-runner arbiter, V1.2

Sealed IS sessions: 2020-01-02–2023-12-29; release holdout: 2024-01-02–2026-11-27. Cumulative M: 343 → 351 before selection.

One MNQ on raw 1m Bar Magnifier fills, 5m signals derived from 1m. No PR #15 or PR #17 sleeves. Costs: $0.62 commission and one tick per side. Annual B and daily-equity Sharpe follow V1.2.

Macro: 08:30–08:45 ET range. Cash open: locked PR #36 Trial 08. Power: 12:00–13:45 ET range with causal 09:30 ET RTH VWAP alignment. One loss halts all sleeves for the session; initial stop distance is capped at 2% of B; positions flatten at 16:40 ET.

The twelve IS bars match Wave 20. The ≥250-trade/≥5-year sample, plateau and OOS retention bars belong to full certification, not the four-year IS screen.

| Trial | Macro eff | Power eff | New-sleeve stop ATR | New-sleeve trail ATR | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | — | — | — | — | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥200 | ≥70% | <2 | — |
| 01 | 0.55 | 0.55 | 1.25 | 5.00 | 5.42% | 35.10% | 0.154 | 1.091 | 0.989 | 0.220 | 0.0046 | 799 | 0.89 | 804 | 50.00% | 2 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, profitable_year_fraction, consecutive_losing_years, annual_stability, stress_net_usd, winner_trim |
| 02 | 0.55 | 0.55 | 1.55 | 5.00 | 20.66% | 21.13% | 0.978 | 1.223 | 1.124 | 0.721 | 0.0453 | 250 | 2.42 | 790 | 100.00% | 0 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, winner_trim |
| 03 | 0.55 | 0.64 | 1.25 | 5.00 | 6.36% | 33.13% | 0.192 | 1.104 | 1.002 | 0.262 | 0.0056 | 799 | 1.02 | 760 | 75.00% | 1 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, winner_trim |
| 04 | 0.55 | 0.64 | 1.55 | 5.00 | 24.73% | 19.74% | 1.253 | 1.286 | 1.181 | 0.865 | 0.0806 | 242 | 3.04 | 746 | 100.00% | 0 | Fail: return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, winner_trim |
| 05 | 0.64 | 0.55 | 1.25 | 5.00 | 12.21% | 32.02% | 0.381 | 1.166 | 1.061 | 0.454 | 0.0128 | 580 | 1.66 | 751 | 50.00% | 2 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, profitable_year_fraction, consecutive_losing_years, annual_stability, winner_trim |
| 06 | 0.64 | 0.55 | 1.55 | 5.00 | 19.89% | 24.11% | 0.825 | 1.240 | 1.141 | 0.715 | 0.0434 | 274 | 2.63 | 731 | 100.00% | 0 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, winner_trim |
| 07 | 0.64 | 0.64 | 1.25 | 5.00 | 11.46% | 29.64% | 0.387 | 1.157 | 1.056 | 0.432 | 0.0114 | 442 | 1.61 | 704 | 75.00% | 1 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, winner_trim |
| 08 | 0.64 | 0.64 | 1.55 | 5.00 | 22.51% | 21.99% | 1.023 | 1.282 | 1.181 | 0.812 | 0.0640 | 268 | 3.10 | 684 | 100.00% | 0 | Fail: max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, winner_trim |

**淘汰 — 0/8 passed IS. No Wave 21 OOS evaluation.** Plateau, combined Python hard gates, sleeve correlations, Tradeify 50K and QuantConnect were not evaluated. M remains 351.
