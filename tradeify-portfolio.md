# Tradeify one-strategy-per-account portfolio

**Decision: no V1.2-qualified forecast yet.** The previous same-account
multi-sleeve results (session `devin-0e313fc9bd46447e955b7d5f775fd0eb`) and their
source traces are not in this repo's available branches, PRs or history, and
the session output was not available here. There is no comparable historical
$/day or bust rate to report for that benchmark. Even if recovered, it is
counterfactual under Thomas's one-strategy-per-account rule. The committed
MNQ Donchian scorecard is **淘汰**, not a qualifying input; the other MNQ plugins
do not ship accepted P&L traces, and there are no MGC or MES traces. Synthetic
estimates below demonstrate model sensitivity; they do not evaluate a candidate,
claim a V1.2 pass, or authorize trading. No V1.3 rules were used.

## Illustrative results (synthetic data only)

All allocations are for **Select Flex Sim Funded**, standard accounts bought
after September 1, 2026. Each MNQ slot copies one strategy (identical market
path); the MGC/MES slots are different strategies, not statistically
independent draws. All index slots are assumed long-only for this comparison.

| Allocation | Payout $/session | ≥1 bust in a year | Busts/year | Payouts/year | Avg. payout |
|---|---:|---:|---:|---:|---:|
| 5 × 50K: MNQ 2/1/1/1/1 | $64.06 | 99.77% | 7.45 | 24.68 | $654 |
| 3 × 50K: MNQ 2/2/2 | $50.87 | 99.72% | 12.19 | 23.82 | $538 |
| 5 × 50K: MNQ 2/2/2 + MGC 1 + MES 1 | $62.98 | 99.84% | 12.69 | 26.94 | $589 |
| 5 × 150K: MNQ 2/1/1/1/1 | $43.33 | 81.06% | 1.65 | 7.15 | $1,526 |
| 3 × 150K: MNQ 2/2/2 | $65.46 | 81.05% | 4.95 | 17.06 | $967 |
| 5 × 150K: MNQ 2/2/2 + MGC 1 + MES 1 | $65.51 | 81.05% | 4.95 | 17.06 | $968 |

All rows deploy six MNQ contracts. The three-slot control separates the
effect of adding MGC/MES from redistributing MNQ exposure across accounts.
In this synthetic run, MGC/MES add $12.11/session at 50K but roughly
$0.04/session at 150K: the $250 winning-day minimum makes a payout at the
assumed one-micro MGC/MES size rare. It is not a recommendation to size up.
In the split cases, the two-MNQ account's one-year bust probability is
99.72% (50K) or 81.05% (150K). The 50K standalone MGC and MES slots are
34.10% and 24.93%; no busts were observed in their 150K counterparts in
the first measurement year. Copied MNQ slots do not diversify bust risk.
Pooling P&L could offset one sleeve's losses before the account drawdown is
tested, but in separate accounts losses and withdrawals cannot be offset
with another account's balance; one bust also does not close the others.
Correlated shocks can still bust several accounts together.

## Reproduce and interpret

```sh
python -m mnq_factory.tradeify --demo
python -m mnq_factory.tradeify --history /path/to/aligned-net-pnl.csv
```

- Input CSV: `session,mnq_pnl,mnq_low,mgc_pnl,mgc_low,mes_pnl,mes_low`.
  Supply one common, ordered row per trading session, including flat days.
  Each pair contains the one-micro, cost-adjusted session close P&L and the
  lowest cumulative intraday net liquidation P&L relative to the opening
  balance (including opening and close). Use one fixed contract, real
  commissions and at least one tick slippage per side. Never substitute the
  lowest realized trade P&L or the close for the intraday equity low.
  Use only documented V1.2-qualified strategies for a decision run and
  preserve their scorecards, trial counts and independent reproduction.
  The CSV format cannot attest trade direction, time, or V1.2 eligibility.
- The demo generates 2,520 synthetic correlated daily observations.
  Its one-micro generating means are $12/$10/$9 (MNQ/MGC/MES), SDs
  $160/$115/$125 and MNQ–MES correlation 0.55 (other pairs 0.05).
  Synthetic lows are below both open and close by an exponential excursion
  with means $55/$40/$45. Multiply both close P&L and lows by contract count
  and by 0.65, once; this compresses losses as well as gains, so this is
  not a downside stress test. Joint five-session blocks maintain the
  sampled cross-market co-movement and short-range serial dependence.
- [Select Flex parameters and payouts](https://help.tradeify.co/en/articles/12853966-select-flex-and-select-daily-payout-policies):
  50K/150K use $2,000/$4,500 EOD trailing drawdown, 20/30 starting micros,
  $150/$250 minimum winning days, five such days per payout, no daily loss
  limit or consistency rule, and 90% trader share. Gross withdrawals are
  limited to the smaller of 50% of account profit and $2,500/$4,500, with
  positive cycle P&L required after the first payout. The simulated trader
  takes the maximum only when it leaves equity strictly above the locked
  floor. The floor is [enforced intraday](https://help.tradeify.co/en/articles/10495897-rules-trailing-max-drawdowns)
  (a touch busts) and locks at nominal balance plus $100 at first payout or
  when the EOD trail reaches it. Five account slots is the funded limit.
- `simulate()` measures 1,260 market sessions after 252 warm-up sessions,
  on 10,000 seed-42 paths. $/session is average cash paid over all market
  sessions, including cooldowns and no-payout paths, after the firm split
  but before fees/tax. Bust probability is for at least one slot in the
  first 252 measurement sessions; bust count includes replacement accounts
  and can exceed five annually. This is a finite-run ongoing-payout proxy,
  not a guarantee of stationary earnings. Each busted account is assumed
  to be replaced after 20 full sessions; no evaluation probability, fees
  (configurable in Python), approval delay, payout denial, or discretionary
  [transition to Elite Live](https://help.tradeify.co/en/articles/12969284-tradeify-elite-program)
  is modeled. In particular a funded pool cannot be presumed to persist
  indefinitely once participants become eligible for a live transition.
- Input must already reflect Tradeify's [trading rules](https://help.tradeify.co/en/articles/12268167-essential-trading-rules-overview),
  including forced flat cutoffs, minimum activity and holding-time rules.
  The factory's existing session-close equity alone cannot establish the
  intraday breach or verify those rules. A matched comparison against the
  old result needs its account product/vintage, per-sleeve fills and intraday
  equity on aligned timestamps, prior portfolio assumptions, and source
  scorecards; adding standalone daily lows is not a valid pooled low.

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
