# Track A: 5-minute MNQ — 淘汰 (V1.2)

The fixed candidate failed V1.2 and the Tradeify 50K evaluation drawdown check. Do not advance it to QuantConnect, paper trading, a portfolio, or live trading. This is a negative result, not Ace certification.

Ran on the [Databento MNQ release](https://github.com/nzswj/Devin/releases/tag/data-mnq-2020-2026); both local SHA-256 digests matched the GitHub release digests. The requested range was 2020-01-01 to 2026-11-26; the first available CME session was 2020-01-02. The run used 136,901 cash-hours 5-minute bars and marked daily P&L on 1,786 Globex sessions. The [preregistered protocol](track-a-5m-trials.md) froze the candidate and holdout before any performance run. All **81** configurations (one center, 80 IS-only neighbors, zero TV) completed; no neighbor was used to select a different candidate.

## V1.2 acceptance metrics

Only the full column receives the strategy-level verdict. The two holdout-related rows are train-only or cross-window tests, not extra searches. [Exact unrounded output and all 80 neighbor results](track-a-5m-results.json).

| Metric | IS: 2020-01-02–2023-12-29 | OOS: 2024-01-02–2026-11-26 | Full | Full result |
|---|---:|---:|---:|---|
| Simple annualized net return (monthly) | −20.950318% (−1.745860%) | −10.919146% (−0.909929%) | −16.707599% (−1.392300%) | Redline |
| Max drawdown / annual B | 110.397204% | 68.635710% | 140.312995% | Redline |
| Annual return / max drawdown | −0.189772 | −0.159088 | −0.119074 | Redline |
| PF (double costs) | 0.966402 (0.914819) | 0.965032 (0.926750) | 0.965726 (0.920684) | Redline |
| Daily-equity Sharpe | −0.369959 | −0.254723 | −0.326223 | Redline |
| Deflated Sharpe (N = 81) | 0.000716421 | 0.001937932 | 0.000467333 | Redline |
| Longest drawdown recovery | 1,401 days | 996 days | 2,464 days | Redline; underwater at each end |
| Mean net trade / $2.24 round-trip cost | −0.619407× (−$1.387473) | −0.876022× (−$1.962290) | −0.726637× (−$1.627666) | Redline |
| Sample and regime coverage | 2,275 trades / 3.991868 years | 1,633 trades / 2.902181 years | 3,908 trades / 6.902264 years incl. 2020 and 2022; worst year −75.236624% | 达标 sample only, not Ace |
| Annual stability | 1/4 profitable; 2 consecutive losses | 1/3 profitable; 2 consecutive losses | 2/7 profitable; 2 consecutive losses; −120.436652% summed without best year | Redline |
| ±20% parameter plateau | 0/80 with PF ≥ 1.30; 0/80 with PF ≥ 1.40; PF range 0.951848–1.002434 | Not searched | IS-only evidence | Redline |
| Untouched OOS retention | Reference | PF 99.858240% of IS; return retention undefined (IS is negative) | Same | Redline: OOS PF < 1 and return < 0 |

Net P&L after baseline costs: **−$3,156.50 IS, −$3,204.42 OOS, −$6,360.92 full**.

## Python hard vetoes and independent replication

| Gate | Result | Evidence |
|---|---|---|
| Double commission and slippage | **Fail** | Full PF 0.920684, net −$15,114.84. IS −$8,252.50; OOS −$6,862.34. |
| Remove top 2% winners | **Fail** | 79 removed; full PF 0.763993, net −$43,800.46. IS: 46 removed, PF 0.772198, net −$21,401.96. OOS: 33 removed, PF 0.767556, net −$21,301.00. |
| Denominator integrity | Pass | First Globex-session close of each year × $2 × 20%; each day's equity P&L divided by that year's B, with no compounding; see annual table. |
| Fixed single contract | Pass | Arbiter produces flat or ±1; no overlap, sizing, contract-switch or overnight exposure; fill costs and daily dollars reconciled against ledger. |
| Parameter plateau | **Fail** | 0% at both tier thresholds; no axial neighbor reached PF 1.30. |
| Registered trials | Pass | 1 fixed center + 80 IS-only neighbors = 81 completed; no parameter changes after unlocking OOS. |
| Independent QC gate (not a Python gate) | Not run | Python vetoes stopped advancement; no trade or P&L replication claim. |

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | $3,560.50 | −75.236624% |
| 2021 | $5,075.50 | +3.534233% |
| 2022 | $6,597.80 | −6.077480% |
| 2023 | $4,377.00 | −5.851040% |
| 2024 | $6,692.60 | +5.116397% |
| 2025 | $8,473.20 | −11.381768% |
| 2026 | $10,157.50 | −25.423972% |

## Tradeify 50K EOD trailing drawdown

[Evaluation drawdown rule](https://help.tradeify.co/en/articles/10495897-rules-trailing-max-drawdowns): start at $50,000 with a $48,000 floor; raise the floor only off the prior EOD high-water mark, without a funded-account lock. Test adverse 5m highs/lows while held and actual exit opens against the floor. Standalone IS and OOS rows each reset to $50,000; full is continuous. This checks the trailing floor only, not profit targets, daily loss limits or payout eligibility.

| Period | Max EOD-to-EOD drawdown | Max against prior EOD peak, intraday included | First touch/breach | Result |
|---|---:|---:|---|---|
| IS | $4,791.46 | $4,851.58 | 2020-03-23 | Fail |
| OOS | $6,775.76 | $6,904.38 | 2024-05-15 | Fail |
| Full | $8,332.74 | $8,461.36 | 2020-03-23 | Fail |

Drawdown is measured over the full research path; a real evaluation account would stop at its first breach.

## Reproduction

```bash
gh release download data-mnq-2020-2026 --repo nzswj/Devin -p "mnq_5m_2020_2026.csv.gz" -p "mnq_roll_dates.csv"
python -m mnq_factory.track_a_5m mnq_5m_2020_2026.csv.gz mnq_roll_dates.csv --output track-a-result.json
python -m pytest -q
```

The engines use three distinct signal rules and mutually exclusive cash-session windows; statistical independence was not established. An OHLC touch of the standing stop triggers an exit at the following opening print (which can be worse or better than the stop), never a retroactive fill at a newly tightened stop. This is a next-open bar model, not a broker stop-market execution or order-book simulation. Session-end exits are scheduled ahead of the cutoff. The unadjusted contract price series is never carried across a roll.
