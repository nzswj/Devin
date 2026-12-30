# Pure G+I Opening Engine — V1.2 scorecard

**淘汰 (rejected).** Frozen trial 20, with 20 registered 2020–2023 IS trials,
was evaluated once on 2024–2026 OOS. There was no tuning after the holdout.
The OOS retention row passes relative to a weak IS baseline, but full-period
drawdown, recovery, PF and the cost and winner-removal gates reject the engine.

Real Databento MNQ 5m RTH bars: 136,901 bars, 1,782 sessions. One contract;
no compounding; yearly benchmark B and daily equity. Costs: $0.62 commission
and one tick per side ($2.24 round trip), using the repository's default
commission, not an independently verified broker statement. No trade was
held overnight or closed after 15:55 ET. The double-cost run repriced the
same fills without rerunning the holdout.

Frozen settings: gap-up continuation long at 0.25–1.00× prior daily ATR;
prior IBS ≤ 0.25 long; initial stop 0.60× ATR, breakeven at 1.0R, trail of
0.75R activates at 1.5R. Both engines submit only at the RTH open.

| V1.2 metric | IS: 2020-01-02–2023-12-29 | OOS: 2024-01-02–2026-11-26 | Full: 2020-01-02–2026-11-26 | Full status |
|---|---:|---:|---:|---|
| Annualized net return (simple) | 9.0608% (0.7551% monthly) | 29.4062% (2.4505% monthly) | 17.6046% (1.4671% monthly) | redline |
| Maximum drawdown | 86.7294% | 57.9427% | 87.9439% | redline |
| Return / drawdown | 0.104472 | 0.507505 | 0.200180 | redline |
| PF (2× cost PF) | 1.011166 (0.991520) | 1.137347 (1.121239) | 1.068214 (1.050085) | redline |
| Daily Sharpe | 0.147683 | 0.585642 | 0.309673 | redline |
| DSR (N=20) | 0.054194 | 0.178246 | 0.138582 | redline |
| Longest recovery | 946 d | 277 d | 1,442 d | redline |
| Mean net trade / cost | $1.27 / 0.565904× | $20.23 / 9.029354× | $8.64 / 3.856620× | borderline |
| Sample size and span | 459 trades / 3.9919 y | 292 trades / 2.9022 y | 751 trades / 6.9023 y; includes 2020 and 2022 | pass |
| Annual stability | 1/4 profitable; 3 consecutive losing years | 2/3 profitable; 1 consecutive losing year | 3/7 profitable; 3 consecutive losing years | redline |
| ±20% parameter plateau | Not tested for trial 20 | Not searched | No eligible trial-20 plateau | below |
| OOS retention | Reference | 112.4788% of IS PF; 324.5426% of IS return | 112.4788% PF; 324.5426% return | pass |

Recovery was unfinished at the end of every slice. Full-period worst year
was −57.7560%; cumulative normalized return without the best year was
17.6232%. Net P&L was $581.84 IS, $5,905.92 OOS and $6,487.76 full period.

| Python hard veto gate | Status | Evidence |
|---|---|---|
| 1. Double costs | fail | PF 1.050085; net +$4,805.52 |
| 2. Remove top 2% of trades (minimum 5 winners) | fail | 16 winners removed; PF 0.882972; net −$11,130.40 |
| 3. Normalization | pass | Annual B and daily equity throughout |
| 5. Single contract | pass | Fixed one contract or flat; no sizing |
| 6. Parameter plateau | fail | No trial-20 neighborhood within N=20. The 0/8 passing neighbors for trial 5 do not apply to trial 20. |
| 7. Registered trials | pass | N=20; no holdout variants |

Independent QuantConnect reproduction (gate 4) is pending and was not run.

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,555.50 | 103.8886% |
| 2021 | 5,075.30 | −4.8143% |
| 2022 | 6,595.80 | −5.1487% |
| 2023 | 4,377.00 | −57.7560% |
| 2024 | 6,688.40 | 72.4511% |
| 2025 | 8,467.80 | 14.7585% |
| 2026 | 10,154.10 | −1.8674% |

## Reproduction

`DATA_DIR` contains the GitHub release's 5m file and roll-date CSV.
`LEDGER` and `SCORE` are output paths outside the repository; `SCORE` must
not exist before scoring. Only the final command uses OOS prices.

```sh
python -m mnq_factory.calibrate_pure_gi --data-dir "$DATA_DIR" --output "$LEDGER"
python -m mnq_factory.calibrate_pure_gi --data-dir "$DATA_DIR" --output "$LEDGER" --append-wide-stops
python -m mnq_factory.score_pure_gi --data-dir "$DATA_DIR" --ledger "$LEDGER" --output "$SCORE"
```
