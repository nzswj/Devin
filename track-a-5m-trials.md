# Track A — fixed protocol and trial registry

- Data: the two assets from `nzswj/Devin` release `data-mnq-2020-2026`.
- Split by CME session date: train 2020-01-01 through 2023-12-31; untouched holdout 2024-01-01 through 2026-11-26, inclusive. Indicators reset on the session; no holdout prices are available to IS trials.
- One fixed center, chosen before examining strategy returns. It is the only candidate eligible for holdout evaluation; no other strategy, timeframe, filters, or configurations are compared or selected. The disjoint engines express an opening range breakout, a midday reversion away from session VWAP, and an afternoon trend pullback/reclaim.
- Registry: 0 TV configurations, 1 Python center + 80 IS-only neighbors = **N = 81** if all planned configurations complete. Neighbors are every non-center combination of multiplying each of the four axes below by 0.8, 1.0, and 1.2. The optimizer budget is zero; neighbors diagnose robustness, not selection. Report actual completion before using N for DSR. Repricing the center's fixed trade path at 2× cost, winner removal, and the one-time holdout run do not introduce any additional parameter configurations.

| Primary axis | Center |
|---|---:|
| Opening range breakout buffer (ATR) | 0.25 |
| Midday close distance from session VWAP (ATR) | 1.5 |
| Afternoon EMA trend separation (ATR) | 0.5 |
| Common initial stop distance (ATR) | 1.5 |

- Fixed indicators: ET cash-session VWAP, 14-bar simple ATR, 8- and 21-bar EMA. Opening range: first three 5m bars, then trade up/down breaks (until 11:25 ET); midday: fade VWAP extensions with a reversal close (until 13:35 ET); afternoon: enter on EMA8 reclaim in the direction of the EMA trend (until 15:45 ET). One entry per engine per session. Manage stops at 1R and 2R with 0R and 1R locks; exits are triggered by a touch of the standing stop and filled at the next open, not the stop price. A close-triggered exit can fill better or worse than the touched stop.
- No new entries in a window's last decision bar. Flatten before the end of each engine window, and on the conservative US holiday cutoff (12:30 ET); no overnight positions. Black out the listed roll date and its following weekday session; also prohibit exposure across any observed symbol switch. Charge $0.62 + one MNQ tick per side.
- Use V1.2 as implemented in the repository: daily P&L divided by first complete Globex-session close of each year × $2 × 20%, simple elapsed-time annualization, IS-only plateau, one OOS retention calculation, and all six Python gates. No independent QC result is assumed. Run a separate $50,000 EOD trailing drawdown check with a $2,000 trailing buffer.

## PR #14 bug-fix rerun

The opening engine now waits for three observed cash-session bars even when scheduled bars are missing. The staged stop rounds a floating-point value within four ULPs of a whole tick to that tick before otherwise rounding outward. Neither fix changes the split, candidate, trial grid, or costs. The rerun repeats the same 81 IS configurations and evaluates the same fixed center once on OOS; no trial configuration was added or selected using OOS, so **N remains 81**. The holdout had already been opened once for the original implementation and is not a fresh independent holdout for the rerun.
