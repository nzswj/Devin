# Wave 15 — 60m MNQ macro trend, V1.2

Sealed IS: 2020-01-02–2023-12-29. Selection trials: 10. Cumulative M: 347 → 357.
Fixed 1 MNQ; Donchian signals and Wilder ATR(14) on full-session back-adjusted 60m bars, with brackets and staged stops executed on raw 1m bars only.
Signals are eligible on 08:00–13:00 ET bars. The magnifier blocks new fills at and after 14:00 ET and flattens by 16:40 ET. Roll sessions are blacked out.
Risk requests above 2.5% of annual B are rejected; further entries stop after the first net loss of the session. Gaps and trading costs can still make realized losses exceed the stop-distance cap.
$0.62 commission and 1 tick of slippage per side; daily-equity Sharpe and yearly benchmark B. The five-year sample rule applies to the combined scorecard, not the four-year IS window.

| Trial (lookback, stop ATR, trail ATR, reward R) | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery (d) | Mean trade / cost | Trades | Profitable years | Consecutive losing years | Top-2% trim PF | IS verdict |
|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥250 | ≥70% | <2 | ≥1.15 | — |
| 01 (12, 1.5, 2.0, 3.0) | 19.67% | 22.48% | 0.875 | 1.284 | 1.227 | 0.844 | 0.0918 | 273 | 5.61 | 312 | 100.00% | 0 | 1.090 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trim_pf |
| 02 (12, 2.0, 2.5, 4.0) | 2.56% | 15.56% | 0.165 | 1.181 | 1.130 | 0.181 | 0.0038 | 373 | 3.88 | 102 | 25.00% | 2 | 0.649 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, trade_count, profitable_year_fraction, consecutive_losing_years, trim_pf, annual_stability, trim_net_usd |
| 03 (18, 1.5, 2.0, 3.0) | 19.69% | 13.94% | 1.412 | 1.355 | 1.294 | 0.954 | 0.1343 | 224 | 6.82 | 247 | 100.00% | 0 | 1.178 | Fail: annual_return, pf, stress_pf, sharpe, dsr, recovery_days, trade_count |
| 04 (18, 2.0, 2.5, 4.0) | -1.30% | 17.18% | -0.076 | 0.972 | 0.929 | -0.113 | 0.0009 | 851 | -0.63 | 78 | 50.00% | 1 | 0.459 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, trade_count, profitable_year_fraction, trim_pf, annual_stability, stress_net_usd, trim_net_usd |
| 05 (18, 2.5, 3.0, 5.0) | 0.53% | 8.59% | 0.062 | 1.267 | 1.197 | 0.127 | 0.0029 | 592 | 4.25 | 17 | 50.00% | 1 | 0.196 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_count, profitable_year_fraction, trim_pf, annual_stability, trim_net_usd |
| 06 (24, 1.5, 2.0, 3.0) | 14.00% | 16.70% | 0.838 | 1.347 | 1.285 | 0.847 | 0.0898 | 264 | 6.50 | 177 | 100.00% | 0 | 1.115 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_count, trim_pf |
| 07 (24, 2.0, 2.5, 4.0) | -0.98% | 11.31% | -0.087 | 0.922 | 0.877 | -0.121 | 0.0009 | 850 | -1.61 | 51 | 25.00% | 2 | 0.390 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, trade_count, profitable_year_fraction, consecutive_losing_years, trim_pf, annual_stability, stress_net_usd, trim_net_usd |
| 08 (24, 2.5, 3.0, 4.0) | 0.12% | 6.62% | 0.018 | 1.196 | 1.124 | 0.035 | 0.0020 | 592 | 2.93 | 15 | 50.00% | 1 | 0.237 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, trade_count, profitable_year_fraction, trim_pf, annual_stability, trim_net_usd |
| 09 (36, 2.0, 2.5, 4.0) | 0.78% | 9.94% | 0.079 | 1.099 | 1.046 | 0.100 | 0.0026 | 795 | 1.90 | 46 | 25.00% | 2 | 0.462 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, trade_count, profitable_year_fraction, consecutive_losing_years, trim_pf, annual_stability, trim_net_usd |
| 10 (36, 2.5, 3.0, 5.0) | -0.01% | 6.62% | -0.001 | 1.131 | 1.062 | -0.003 | 0.0016 | 592 | 1.96 | 15 | 50.00% | 1 | 0.172 | Fail: annual_return, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_cost_multiple, trade_count, profitable_year_fraction, trim_pf, annual_stability, trim_net_usd |

**淘汰 (Failed V1.2 IS Gate — OOS Sealed)** — 0/10 passed. No OOS, plateau, combined hard-gate, Tradeify 50K, or QuantConnect results were evaluated.
