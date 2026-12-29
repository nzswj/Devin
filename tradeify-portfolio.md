# Tradeify one-strategy-per-account portfolio

**Decision: no sizing recommendation.** The V6_C3 V13 trade export,
`sim7.py`, and the exact `v08` rules were not found in any local or remote
branch, Git history, or the fetched historical PR heads. The prior VM's
`/home/ubuntu/work/tradeify_study/` is not present. The comparison below
uses the prior numbers supplied by the requester and an explicitly calibrated
proxy; it does not reproduce the actual V13 fills or establish a V1.2 pass.
No V1.3 draft rules were used.

## Separate accounts vs. reported prior results

New rows use synthetic seed 13. P95 and bust columns are **live haircut**
results; each pair is **startup / steady**, each window 504 weekdays.
Payouts are portfolio USD per weekday after the split and overhead. Mixed
rows have three MNQ accounts plus one MGC and one MES account (one micro
each). Tier A or B denotes the profile in both non-MNQ accounts.

| Separate allocation (MNQ lots by account) | Live P95 EOD DD | Live 2-year fleet bust | Steady $/day back / live | Live gates |
|---|---:|---:|---:|---|
| 5×50K MNQ (1/1/1/1/1) | $1,453 / $1,466 | 8.5% / 15.3% | $29.66 / $0.42 | Fail: steady bust |
| 5×50K mixed A (1/1/1) | $8,991 / $8,891 | 100% / 100% | $37.65 / $1.59 | Fail |
| 5×50K mixed B (1/1/1) | $10,753 / $10,638 | 100% / 100% | $31.05 / −$0.02 | Fail |
| 5×50K mixed A (2/2/2) | $8,991 / $8,891 | 100% / 100% | $69.96 / $12.02 | Fail |
| 5×50K mixed B (2/2/2) | $10,753 / $10,638 | 100% / 100% | $63.36 / $10.41 | Fail |
| 5×150K MNQ (2/1/1/1/1) | $2,906 / $2,932 | 13.3% / 17.8% | $28.29 / −$3.78 | Fail |
| 5×150K mixed A (1/1/1) | $8,991 / $8,891 | 99.2% / 99.3% | $30.48 / −$5.65 | Fail |
| 5×150K mixed B (1/1/1) | $10,753 / $10,638 | 99.3% / 99.7% | $21.92 / −$6.63 | Fail |
| 5×150K mixed A (2/2/2) | $8,991 / $8,891 | 99.2% / 99.3% | $69.04 / $5.26 | Fail |
| 5×150K mixed B (2/2/2) | $10,753 / $10,638 | 99.5% / 99.8% | $60.48 / $4.28 | Fail |

Intermediate mixed sizes (2/1/1 and 2/2/1) also fail. A six-lot cap is
not a target: even the five-lot 50K control fails the steady bust gate on
seed 13. The 150K two-lot account doubles the trading drawdown of the
one-lot copies regardless of the wider funding loss limit. At seed 13
the haircut and extra slippage take the one-lot MNQ proxy from $2,964 to
$830 annual net trading P&L; the MGC/MES proxies turn negative
(approximately −$1,150/year for A and −$2,250/year for B). This depends on
the synthetic close distribution, not just its annual mean/Sharpe.

| Prior reported scenario (not reproduced) | Reported P95 DD pair | Reported bust pair | Steady $/day back / live |
|---|---:|---:|---:|
| 5×50K identical V13, one MNQ/account | $938 / $1,119 | 0% / 0% | $21.51 / $7.65 |
| 5×50K identical V13, two MNQ/account (**10 MNQ**) | — | 9.3% / 15.5% | $59.80 / $33.24 |
| 5×50K identical V13, three MNQ/account (**15 MNQ**) | — | 41.7% / 62.7% | $84.18 / $44.90 |
| 5×50K, three same-account Tier B sleeves, ρ=0.2 | — | — | — / $22.55 |
| 5×50K, four same-account Tier B sleeves, ρ=0.2 | — | — | — / $25.05 |
| 5×100K, prior same-account sleeves | — | — | — / $37.44 |
| 5×150K, four same-account Tier B sleeves | — | — | — / $42.88 |

Prior pairs are reproduced as reported; the missing original script prevents
independent confirmation of their definitions. The same-account rows are
counterfactual under Thomas's rules. Pooling can offset P&L before the funding
floor is tested; standalone accounts cannot borrow another sleeve's gains.
No modeled separate-account uplift or haircut to those prior numbers is
identified by this proxy.

## Calibration, rules, and limits

```sh
python -m mnq_factory.tradeify_v13
python -m mnq_factory.tradeify_v13 --seed 23
python -m mnq_factory.tradeify_v13 --seed 37
```

- MNQ: 1,758 weekdays, 2020-01-02–2026-09-28; 936 distinct simulated
  close days, Student-t innovations, and zero P&L on the rest. Each seed
  calibrates to exactly $26,295.09 net and $641.41 maximum EOD DD before
  incremental slippage. The true order, frequency of multiple trades on a
  day, daily risk, and winning-day distribution are unknown. The 5×50K
  baseline's raw backtest-side bootstrap P95 DD after extra slippage is
  $911 / $911 (0.2% / 0% bust on seed 13). Across all three calibration
  seeds, **live** steady P95 DD spans $834–$1,466, steady bust **0%–15.3%**,
  and live cash **−$5.31 to $0.42/day**. Seeds 23 and 37 pass both risk gates
  on this allocation but lose money after overhead. These are sensitivity
  examples, not a confidence interval.
- MGC/MES: separate synthetic one-micro profiles with the same assumed
  close count and 0.2 raw daily correlation with MNQ. Tier B is the supplied
  35% of B and Sharpe 1.3. Tier A was not specified numerically; this
  run assumes 50% of B and Sharpe 1.8. Both use a $10,000 proxy B, not a
  year-specific contract benchmark or a V1.2 score. Directions are assumed
  compatible (long-only) for the MNQ/MES accounts; P&L alone cannot verify it.
- Costs and split: $6 incremental slippage per closed trade per contract,
  once, applied after scaling **positive closes only** by 0.65 in the live
  case. Losses and flat weekdays are not haircutted. Trader retains 80%, as
  requested for the study (not the 90% Flex share reported for `sim7.py`).
  Subtract $157/month once for the portfolio ($7.48 per weekday at 252/year).
- The exact `v08` schedule is unverified. The payout and drawdown mechanics
  use published [Select Flex](https://help.tradeify.co/en/articles/12853966-select-flex-and-select-daily-payout-policies)
  parameters as a stand-in, including for the 150K extrapolation: 50K/150K
  EOD trails $2,000/$4,500, five winning days of $150/$250, 50% of profits
  limited to $2,500/$4,500 payout caps, positive P&L in subsequent payout
  cycles, and floor lock at starting balance +$100 once reached or upon
  payout. Gross payouts must leave balance above the locked floor.
  This comparison only observes closes; Tradeify actually enforces
  the [drawdown floor intraday](https://help.tradeify.co/en/articles/10495897-rules-trailing-max-drawdowns).
- 600 synchronized, non-circular moving-block paths, 300 each at lengths
  60 and 120 weekdays. The first 504 days start at fresh funded balances;
  the following 504 days carry the simulated account state forward. A bust
  is any slot breaching the floor; it resumes 20 full weekdays later
  (assumption). No evaluation failure, replacement fee, approval lag, or
  [Elite Live transition](https://help.tradeify.co/en/articles/12969284-tradeify-elite-program)
  is modeled. P95 EOD DD is the per-path worst single-account trading drawdown
  (before withdrawals or resets), aggregated across both block lengths.
  Both model windows must meet the live gates: ≤10% fleet bust and ≤$1,500
  P95 EOD DD. The final 504-day cash average is a steady-state **proxy**.

**Why the old demo showed 99.77%:** it was not the one-lot V13 control.
Its generated MNQ series had $157.44 daily SD and $3,224.16 raw EOD DD,
over five times the V13 drawdown before adding synthetic intraday excursions.
The 50K demo also carried a two-lot copy, whose annual bust rate was 99.72%
by itself. It used five-day blocks, a one-year bust window, a 90% split,
and a haircut on both gains and losses. That number was a property of that
uncalibrated scenario, not an estimate of V13 or comparable with the prior
0% observation.

To replace the proxy, obtain the 936-trade V13 export (timestamps, quantities
and pre-extra-slippage net P&L), `v08`, prior stage/reset conventions, Tier A
parameters, and aligned V1.2-qualified MGC/MES traces. For operational risk,
also obtain intraday equity minima and verify Tradeify's flat cutoffs,
minimum activity, and holding-time rules. The existing
`python -m mnq_factory.tradeify --history <aligned.csv>` is a separate
published-rule intraday model, not the `v08` comparison above; it accepts
`session,mnq_pnl,mnq_low,mgc_pnl,mgc_low,mes_pnl,mes_low` one-micro net traces.

## Execution if the architecture is reconsidered

1. **No hedging on Tradeify under current rules.** The
   [Tradeify rule](https://help.tradeify.co/en/articles/10495868-rules-hedging-correlated-products)
   forbids simultaneous opposing positions in the same product group, even
   across accounts (MNQ and MES are both Equity Index). Use direction-compatible
   strategies or a portfolio-wide pre-trade interlock that blocks opposing
   requests until all conflicting fills are confirmed flat. Retest any strategy
   after gating changes its fills. MGC is in a different group; do not use it
   to engineer an offset prohibited by the funded agreement.
2. Only if Thomas changes his architecture and the venue permits it, replace
   strategy-level symbol-wide `close` with strategy/entry-owned exits keyed
   by immutable account, contract, and order/position IDs. On a netted venue,
   keep virtual lots and send bounded reduce-only quantities, never a generic
   symbol flatten for a sleeve. PickMyTrade documents
   [comment-tagged partial closes](https://docs.pickmytrade.trade/docs/reverse-order-close-tradingview-pickmytrade/)
   for indicator alerts only; verify the exact broker/route and mode rather
   than assuming it works for existing Pine strategy alerts.
3. Serialize orders per account and symbol, deduplicate alert IDs, reconcile
   fills (including partials/rejects), cancel or resize brackets, and stop on
   drift against the broker net position. Reserve full flatten for a dedicated
   account risk kill switch. Paper-test concurrent exits, alert replay or loss,
   disconnect/restart, reversals, and contract rolls before trusting the route.
