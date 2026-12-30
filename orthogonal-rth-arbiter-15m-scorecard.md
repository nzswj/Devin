# Wave 4 Track 1 — 15-minute RTH arbiter, V1.2 certification

**Verdict: 淘汰. Do not paper trade or deploy.** The frozen holdout failed
the doubled-cost and winner-trim vetoes, retained only 16.58% of the Train
annual return, and breached the drawdown, recovery, and PF redlines. The
full-period annualized return (36.24%) does not override these failures.

## Locked IS selection

None of the 25 configurations met both Train risk targets (drawdown ≤18%,
recovery ≤150 calendar days). **Trial #10** was locked before evaluating the
holdout: it was the only configuration to avoid the available IS redlines
and cost veto (23 trials breached the 22% drawdown redline; of the other two,
#15 breached the PF redline and G1). No selection was made using OOS. Trial
#10 still missed the V1.2 Train target levels for drawdown, recovery, and PF.

| Parameter | Locked value |
|---|---:|
| `compression_stop_atr` | 1.75 |
| `momentum_stop_atr` | 0.15 |
| `stage_r` | 1.25 |
| `lock_r` | 0.0 |
| `max_losses` | 2 |
| `loss_dollars` | 45.0 |
| `vol_cap` | 1.6 |
| `momentum_first` | 0 |
| `long_momentum_only` | 0 |

## Protocol

- Databento `data-mnq-2020-2026`, using `mnq_15m_2020_2026.csv.gz` and
  `mnq_roll_dates.csv`. Selection used 94,146 input bars, 26,454 RTH bars and
  1,034 sessions from January 2, 2020 through December 29, 2023. The holdout
  was January 2, 2024 through November 26, 2026, the last supplied session.
  The 2026 annual return is partial-year.
- One fixed MNQ contract. Both primitives share the arbiter and loss halt.
  Entries fill at the next 15-minute open; stops fill at the standing level or
  at the adverse gap open. Survivors exit at 15:45 ET. Short and holiday
  sessions, roll sessions and their prior business day are excluded from trading.
- Baseline costs: $0.62 commission and 1 tick of slippage per side. The 2×
  scenario reruns execution because the realized-net-P&L halt can change
  which trades are taken. Annualized return, drawdown and daily Sharpe use
  annual benchmark B = first observed session close × $2/point × 20%.
- The holdout was executed once for the locked baseline and once for its
  required doubled-cost scenario. Features carried forward causal Train
  history, not positions. Full-period figures combine the corresponding
  Train and holdout executions; there was no additional holdout run or retune.
- Reference parameters: compression stop 1.75× 15-minute ATR for the VWAP
  pullback and 1.5× that distance for a breakout; momentum stop 0.15× prior
  mean RTH range; stage 1 at 1.25R with a breakeven lock, stage 2 at twice the
  trigger with a 1R lock; halt at 2 losses or $100 net daily loss; cap the
  prior 14-session normalized range / prior 60-session median ratio at 1.6;
  compression priority and long/short momentum.

```sh
python -m mnq_factory.orthogonal_rth_is \
  --data-file /home/ubuntu/data/mnq_databento/mnq_15m_2020_2026.csv.gz \
  --roll-dates /home/ubuntu/data/mnq_databento/mnq_roll_dates.csv
```

## Registered IS selection trials (N_IS = 25)

| Trial | Variation (over reference) | Ann. return | Max DD | Ret/DD | PF | 2× PF | Sharpe | Recovery (d) | Trades |
|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | Reference | 56.72% | 27.08% | 2.09 | 1.427 | 1.360 | 1.540 | 134 | 644 |
| 2 | Tighter compression: compression_stop_atr=1.25 | 52.77% | 25.14% | 2.10 | 1.422 | 1.356 | 1.484 | 135 | 648 |
| 3 | Wider compression: compression_stop_atr=2.25 | 52.24% | 30.52% | 1.71 | 1.375 | 1.314 | 1.342 | 245 | 641 |
| 4 | Tighter momentum: momentum_stop_atr=0.12 | 42.75% | 30.16% | 1.42 | 1.314 | 1.258 | 1.212 | 154 | 656 |
| 5 | Wider momentum: momentum_stop_atr=0.19 | 71.07% | 24.04% | 2.96 | 1.529 | 1.467 | 1.832 | 120 | 632 |
| 6 | Earlier protection: stage_r=0.85 | 44.87% | 23.54% | 1.91 | 1.326 | 1.258 | 1.286 | 222 | 656 |
| 7 | Later protection: stage_r=1.65 | 66.79% | 27.13% | 2.46 | 1.472 | 1.408 | 1.690 | 140 | 639 |
| 8 | Lock some profit at stage 1: lock_r=0.25 | 57.12% | 26.89% | 2.12 | 1.422 | 1.357 | 1.568 | 118 | 646 |
| 9 | Halt after one loss: max_losses=1 | 56.87% | 22.57% | 2.52 | 1.485 | 1.416 | 1.608 | 214 | 603 |
| 10 | Tighter group dollar halt: loss_dollars=45.0 | 55.92% | 21.11% | 2.65 | 1.462 | 1.386 | 1.570 | 203 | 615 |
| 11 | Avoid elevated volatility: vol_cap=1.25 | 40.06% | 27.08% | 1.48 | 1.347 | 1.283 | 1.192 | 147 | 548 |
| 12 | Admit elevated volatility: vol_cap=2.0 | 54.68% | 27.08% | 2.02 | 1.400 | 1.335 | 1.474 | 137 | 657 |
| 13 | Momentum priority: momentum_first=1 | 55.06% | 27.08% | 2.03 | 1.409 | 1.343 | 1.493 | 134 | 648 |
| 14 | Long-only momentum: long_momentum_only=1 | 38.42% | 23.01% | 1.67 | 1.352 | 1.292 | 1.221 | 232 | 467 |
| 15 | Tighter risk and earlier lock: compression_stop_atr=1.25, momentum_stop_atr=0.12, stage_r=0.85, max_losses=1, vol_cap=1.25 | 29.71% | 16.26% | 1.83 | 1.338 | 1.255 | 1.061 | 241 | 520 |
| 16 | Wider risk and earlier lock: compression_stop_atr=2.25, momentum_stop_atr=0.19, stage_r=0.85, loss_dollars=45.0 | 50.34% | 25.35% | 1.99 | 1.388 | 1.325 | 1.379 | 217 | 624 |
| 17 | Wider momentum, one loss: momentum_stop_atr=0.19, max_losses=1 | 70.74% | 28.82% | 2.45 | 1.563 | 1.497 | 1.864 | 175 | 601 |
| 18 | Wider momentum, tighter dollar halt: momentum_stop_atr=0.19, loss_dollars=45.0 | 70.61% | 28.82% | 2.45 | 1.556 | 1.490 | 1.856 | 175 | 607 |
| 19 | Wider momentum, tighter compression, one loss: momentum_stop_atr=0.19, compression_stop_atr=1.25, max_losses=1 | 64.92% | 26.94% | 2.41 | 1.537 | 1.469 | 1.758 | 154 | 603 |
| 20 | Wider momentum, tighter compression, tighter dollar halt: momentum_stop_atr=0.19, compression_stop_atr=1.25, loss_dollars=45.0 | 64.64% | 26.94% | 2.40 | 1.531 | 1.464 | 1.748 | 154 | 608 |
| 21 | Wider momentum, tighter compression, both halts: momentum_stop_atr=0.19, compression_stop_atr=1.25, max_losses=1, loss_dollars=45.0 | 64.92% | 26.94% | 2.41 | 1.537 | 1.469 | 1.758 | 154 | 603 |
| 22 | Wider momentum, tighter compression, one loss, later stage: momentum_stop_atr=0.19, compression_stop_atr=1.25, max_losses=1, stage_r=1.65 | 67.04% | 31.23% | 2.15 | 1.533 | 1.470 | 1.749 | 154 | 599 |
| 23 | Wider momentum, tighter compression, one loss, profit lock: momentum_stop_atr=0.19, compression_stop_atr=1.25, max_losses=1, lock_r=0.25 | 66.12% | 25.86% | 2.56 | 1.550 | 1.485 | 1.805 | 150 | 610 |
| 24 | Widest momentum, tighter compression, one loss, later stage: momentum_stop_atr=0.22, compression_stop_atr=1.25, max_losses=1, stage_r=1.65 | 68.61% | 37.13% | 1.85 | 1.509 | 1.450 | 1.746 | 199 | 598 |
| 25 | Wider momentum, tighter compression, both halts, later stage, profit lock: momentum_stop_atr=0.19, compression_stop_atr=1.25, max_losses=1, loss_dollars=45.0, stage_r=1.65, lock_r=0.25 | 67.20% | 34.76% | 1.93 | 1.539 | 1.477 | 1.767 | 259 | 605 |

## V1.2 scorecard

Slice-level sample coverage is diagnostic: only Full can satisfy the
five-year bar. The plateau comes from Train only; retention is the frozen
OOS-to-Train comparison. All three slices ended underwater.

| Metric | 达标 line | Train 2020–2023 | Untouched OOS 2024–2026 | Full 2020–2026 |
|:---|:---|---:|---:|---:|
| Annualized net return (simple; monthly average) | ≥22%; ≥1.8% | 55.92%; 4.66% | 9.27%; 0.77% | 36.24%; 3.02% |
| Maximum drawdown | ≤20% (track target ≤18%) | 21.11% | 23.43% | 23.43% |
| Return / drawdown | ≥1.30 | 2.65 | 0.40 | 1.55 |
| PF; doubled-cost PF | ≥1.60; ≥1.35 | 1.462; 1.386 | 1.087; 1.039 | 1.283; 1.221 |
| Daily equity Sharpe | ≥1.00 | 1.570 | 0.393 | 1.165 |
| DSR (N=33) | ≥0.80 | 0.877 | 0.070 | 0.855 |
| Longest recovery, calendar days | ≤180 (track target ≤150) | 203 | 548 | 548 |
| Average net trade / $2.24 round-trip cost | ≥4× | 8.26× ($18.49) | 2.07× ($4.64) | 5.74× ($12.86) |
| Sample and regime coverage | ≥250 trades, ≥5 years, includes 2020 and 2022 | 615; 3.99 years; yes | 421; 2.90 years; no | 1,036; 6.90 years; yes |
| Annual stability | ≥70% profitable years; no two consecutive losses | 4/4; loss streak 0; worst +29.94% | 2/3; loss streak 1; worst −4.77% | 6/7; loss streak 1; worst −4.77% |
| ±20% plateau | ≥70% of neighbors at PF ≥1.30; not isolated | 7/8 (87.50%); pass | Not fitted | Train pass |
| OOS retention | PF and annual return each ≥70% of Train | Comparison base | PF 74.35%; return 16.58%; fail | Fail |

Net USD P&L was **$11,373.52 Train**, **$1,954.59 OOS**, and **$13,328.11
Full**. The Full redlines were maximum drawdown over 22%, PF under 1.45,
and recovery beyond 300 days.

## Six Python hard veto gates

| Gate | Train | Untouched OOS | Full |
|:---|:---|:---|:---|
| G1 Double both costs; PF ≥1.30 and net positive | Pass: 1.386 / $9,813.40 | **Fail:** 1.039 / $897.03 | **Fail:** 1.221 / $10,710.43 |
| G2 Trim top 2% of trades (min. 5); PF ≥1.10 and net positive | Pass: 13 removed, 1.192 / $4,719.14 | **Fail:** 9 removed, 0.838 / −$3,644.75 | **Fail:** 21 removed, 1.031 / $1,440.65 |
| G3 Annual B and daily equity | Pass | Pass | Pass |
| G5 Single contract; no roll or overnight exposure | Pass | Pass | Pass |
| G6 Train ±20% parameter plateau | Pass: 7/8 at PF ≥1.30 | Train result carried forward | Train result carried forward |
| G7 Registered trial count for DSR | Pass: 25 selection + 8 Train plateau = 33 | Pass: N=33 | Pass: N=33 |

Daily P&L was reconciled to realized trades, including commission and
slippage; annual B was checked against each first session close. In baseline
and doubled-cost executions, the fill audit found zero overnight,
out-of-RTH, roll-blackout, schedule-ineligible, overlapping, or
non-single-contract trades. Full baseline fills: 603 momentum and 433
compression/VWAP; 600 stops and 436 scheduled closes.
G4 (independent QuantConnect reproduction) was not run.

## Train-only ±20% plateau

Only the two registered primary stop parameters varied; all others remained
locked. The center (1.75, 0.15) is excluded from eight neighbors. Seven of
eight cleared PF 1.30 and five of eight cleared PF 1.40. All four axial
neighbors cleared 1.30, so there was no isolated center or axial cliff.

| Compression stop × ATR | Momentum stop × ATR | Net PF |
|---:|---:|---:|
| 1.40 | 0.12 | 1.366 |
| 1.40 | 0.15 | 1.496 |
| 1.40 | 0.18 | 1.532 |
| 1.75 | 0.12 | 1.327 |
| 1.75 | 0.18 | 1.502 |
| 2.10 | 0.12 | 1.286 |
| 2.10 | 0.15 | 1.414 |
| 2.10 | 0.18 | 1.447 |

## Annual benchmark and return

| Year | B (USD) | Net return / B |
|---:|---:|---:|
| 2020 | 3,560.50 | 29.94% |
| 2021 | 5,075.50 | 46.06% |
| 2022 | 6,597.80 | 68.70% |
| 2023 | 4,377.00 | 78.53% |
| 2024 | 6,692.60 | 24.79% |
| 2025 | 8,473.20 | −4.77% |
| 2026 (through Nov 26) | 10,157.50 | 6.88% |
