# Wave 23 — fixed-target VWAP fade + opening drive, V1.2

Sealed IS: 2020-01-02 through 2023-12-29. **N_wave = 4; cumulative M = 437 → 441.**
The same four preregistered configurations were replayed after correcting fixed-target fills at the opening price. No new trials were registered; cumulative M remains 441.

One MNQ, 5m signals aggregated from raw 1m, resting 1m brackets, with targets already reached at the open filled at the opening price before intrabar checks; stop-first when intrabar touch order is ambiguous. 16:40 ET flat, 1 net loss halts both legs. Base costs: $0.62 commission and one tick slippage per side. Stops are capped at 1.5% of yearly B including modeled costs at the stop (gaps can exceed it).
B uses the prior year-end raw close (first available raw open for 2020), × $2/point × 20%; P&L and drawdown are stitched without compounding; Sharpe uses daily equity.

The 5-year V1.2 pass bar is not relaxed to fit four years of sealed IS. Plateau and OOS retention cannot be observed in the initial screen; both are required for full certification.

| Trial | Fade stretch | Drive body/range min | Fade fills | Drive fills |
|---:|---:|---:|---:|---:|
| 01 | 2.00 | 0.65 | 107 | 322 |
| 02 | 2.00 | 0.75 | 128 | 186 |
| 03 | 2.50 | 0.65 | 18 | 322 |
| 04 | 2.50 | 0.75 | 20 | 186 |

| V1.2 bar | Threshold | Trial 01 | Trial 02 | Trial 03 | Trial 04 |
|:---|:---|---:|---:|---:|---:|
| Annualized simple net return (monthly) | ≥22% (≥1.8%) | 12.589323% / 1.049110% (**fail**) | 5.899976% / 0.491665% (**fail**) | 13.196862% / 1.099738% (**fail**) | 4.524001% / 0.377000% (**fail**) |
| Maximum drawdown | ≤20% | 23.800466% (**fail**) | 20.582798% (**fail**) | 21.748074% (**fail**) | 20.157789% (**fail**) |
| Return / drawdown | ≥1.30 | 0.528953 (**fail**) | 0.286646 (**fail**) | 0.606806 (**fail**) | 0.224429 (**fail**) |
| Profit factor (base / 2×) | ≥1.60 / ≥1.35 | 1.171008 / 1.086647 (**fail**) | 1.073367 / 0.994521 (**fail**) | 1.235579 / 1.122080 (**fail**) | 1.105083 / 0.988331 (**fail**) |
| Daily-equity Sharpe | ≥1.00 | 0.734732 (**fail**) | 0.422271 (**fail**) | 0.825957 (**fail**) | 0.369471 (**fail**) |
| Deflated Sharpe | ≥0.80 | 0.057924 (**fail**) | 0.013820 (**fail**) | 0.081815 (**fail**) | 0.010253 (**fail**) |
| Longest recovery | ≤180 days | 325 (**fail**) | 507 (**fail**) | 324 (**fail**) | 589 (**fail**) |
| Mean trade net / round-trip cost | ≥4× | 2.553218 (**fail**) | 1.077883 (**fail**) | 3.598214 (**fail**) | 1.647148 (**fail**) |
| Sample (trades / years / 2020 and 2022) | ≥250 / ≥5 / yes | 429 / 3.991868 / True (**fail**) | 314 / 3.991868 / True (**fail**) | 340 / 3.991868 / True (**fail**) | 206 / 3.991868 / True (**fail**) |
| Annual stability (profitable / loss streak / ex-best) | ≥70% / <2 / >0 | 75.000000% / 1 / 16.928806% (pass) | 75.000000% / 1 / -0.904927% (**fail**) | 75.000000% / 1 / 24.808277% (pass) | 75.000000% / 1 / 2.785648% (pass) |
| Parameter plateau | ≥70% at PF ≥1.30; not isolated | Not run | Not run | Not run | Not run |
| OOS / forward | PF and annual return each ≥70% of IS | Not run | Not run | Not run | Not run |
| Redlines | None crossed | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, recovery_days, annual_stability | annual_return, return_drawdown, pf, dsr, recovery_days | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, recovery_days |
| Hard veto 1: cost doubling | PF ≥1.30 and net >$0 | PF 1.086647, net $1,197.62 (**fail**) | PF 0.994521, net $-55.02 (**fail**) | PF 1.122080, net $1,354.84 (**fail**) | PF 0.988331, net $-80.66 (**fail**) |
| Hard veto 2: trim top 2% (min. 5) | PF ≥1.10 and net >$0 | 9 removed; PF 1.045283, net $649.70 (**fail**) | 7 removed; PF 0.942548, net $-593.68 (**fail**) | 7 removed; PF 1.112793, net $1,312.08 (pass) | 5 removed; PF 0.967269, net $-236.74 (**fail**) |
| Hard veto 3: B normalization / daily Sharpe | Required | pass | pass | pass | pass |
| Hard veto 5: fixed one contract | Required | pass | pass | pass | pass |
| Hard veto 7: trial registration | Cumulative M | pass | pass | pass | pass |
| Hard veto 4: QuantConnect | Independent reproduction | Not run | Not run | Not run | Not run |
| Hard veto 6: parameter plateau | Non-isolated | Not run | Not run | Not run | Not run |
| Win rate | Wave target ≥50% | 36.829837% (**fail**) | 36.942675% (**fail**) | 37.352941% (**fail**) | 36.407767% (**fail**) |
| Winner-trim PF | Wave target ≥1.30 | 1.045283 (**fail**) | 0.942548 (**fail**) | 1.112793 (**fail**) | 0.967269 (**fail**) |
| Max DD | Wave target ≤15% | 23.800466% (**fail**) | 20.582798% (**fail**) | 21.748074% (**fail**) | 20.157789% (**fail**) |
| Recovery | Wave target ≤120 days | 325 (**fail**) | 507 (**fail**) | 324 (**fail**) | 589 (**fail**) |

| Year | B (USD) | Trial 01 | Trial 02 | Trial 03 | Trial 04 |
|---:|---:|---:|---:|---:|---:|
| 2020 | $3,509.20 | 33.326114% | 24.456856% | 25.903340% | 15.273567% |
| 2021 | $5,154.00 | 6.643384% | 2.406286% | 7.968180% | 3.919286% |
| 2022 | $6,533.40 | 23.023234% | -3.678942% | 27.871858% | 3.407720% |
| 2023 | $4,416.30 | -12.737812% | 0.367729% | -9.063243% | -4.541358% |

**淘汰 — 0/4 passed sealed IS. No 2024–2026 OOS data loaded or evaluated.** No plateau, active-day correlation, Tradeify 50K certification or QC reproduction. M remains 441.
