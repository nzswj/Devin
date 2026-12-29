# Tradeify one-strategy-per-account portfolio

**No allocation cleared both live risk gates.** This rerun uses the real
V6_C3 V13 RAW trade ledger for MNQ. The MGC/MES sleeves remain synthetic
sensitivity cases; there is no V1.2 acceptance or live-trading claim.

## Real-ledger results

P95 EOD drawdown and bust columns use the positive-close-only 0.65×
haircut; pairs are **startup / steady**, 504 weekdays each. Bust means at
least one account breaches its floor during the window. Steady cash is
the mean portfolio withdrawal per weekday, after the 80/20 split and
$157/month overhead. Mixed rows have three MNQ accounts plus one MGC and
one MES account (one micro each). All rows are within six MNQ contracts.

| Separate allocation (MNQ lots by account) | Live P95 EOD DD | Live 2-year fleet bust | Steady $/day back / live |
|---|---:|---:|---:|
| 5×50K MNQ (1/1/1/1/1) | $1,714 / $1,962 | 2.00% / 5.83% | $37.90 / −$1.19 |
| 5×50K mixed A (1/1/1) | $9,293 / $14,080 | 99.83% / 100.00% | $45.50 / −$1.91 |
| 5×50K mixed B (1/1/1) | $11,094 / $17,942 | 100.00% / 100.00% | $36.76 / −$3.11 |
| 5×50K mixed A (2/2/2) | $9,293 / $14,080 | 100.00% / 100.00% | $71.61 / $3.86 |
| 5×50K mixed B (2/2/2) | $11,094 / $17,942 | 100.00% / 100.00% | $62.86 / $2.66 |
| 5×150K MNQ (2/1/1/1/1) | $3,428 / $3,925 | 2.17% / 17.50% | $49.23 / −$2.51 |
| 5×150K mixed A (1/1/1) | $9,293 / $14,080 | 75.00% / 89.67% | $47.28 / −$5.82 |
| 5×150K mixed B (1/1/1) | $11,094 / $17,942 | 92.17% / 99.00% | $38.29 / −$6.20 |
| 5×150K mixed A (2/2/2) | $9,293 / $14,080 | 76.00% / 92.00% | $72.22 / $2.89 |
| 5×150K mixed B (2/2/2) | $11,094 / $17,942 | 92.67% / 99.17% | $63.22 / $2.52 |

Intermediate mixed sizes (2/1/1 and 2/2/1) also failed. The one-lot 50K
control clears the 10% bust limit but not the $1,500 drawdown limit in either
window. Without the haircut, its P95 EOD drawdown was **$962 / $996** and
no busts were observed in either 600-path window.

### Prior reference figures

| Prior reported scenario | Reported P95 DD pair | Reported bust pair | Steady $/day back / live |
|---|---:|---:|---:|
| 5×50K identical V13, one MNQ/account | $938 / $1,119 | 0% / 0% | $21.51 / $7.65 |
| 5×50K identical V13, two MNQ/account (**10 MNQ**) | — | 9.3% / 15.5% | $59.80 / $33.24 |
| 5×50K identical V13, three MNQ/account (**15 MNQ**) | — | 41.7% / 62.7% | $84.18 / $44.90 |
| 5×50K, three same-account Tier B sleeves, ρ=0.2 | — | — | — / $22.55 |
| 5×50K, four same-account Tier B sleeves, ρ=0.2 | — | — | — / $25.05 |
| 5×100K, prior same-account sleeves | — | — | — / $37.44 |
| 5×150K, four same-account Tier B sleeves | — | — | — / $42.88 |

**Control reconciliation.** Running the pack's unmodified `v08/run8.py`
job for `b40, slip=6, scheme=1, K=5, elite=3` gave **$7.6461/day** in
year two and **0/214 historical funded starts busted**. Its mean number
of Elite Live busts per simulated path was 0.0167, not a zero Monte Carlo
fleet-bust rate. The `p2` job gave $7.6362/day with the same bust statistics.
These runs use B(2026)-scaled data with the 26 later trades, sequential
evaluations, possible Elite transition, no 0.65 haircut in `run8.py`,
and average the two block groups' year-two medians. The $7.65 figure
matches the `b40` log but is not the RAW, haircutted, funded-only mean
reported above. The reported prior P95 and multi-sleeve figures remain
reference values, not independently reproduced.

The earlier 99.77% demo was not the control either: its uncalibrated MNQ
history had $3,224.16 raw EOD drawdown, added synthetic intraday excursions,
and included a two-lot copy with 99.72% one-year bust on its own.

## Data, rules, and reproduction

```sh
python -m mnq_factory.tradeify_v13
```

- **Exact source:** `scripts/v08/Grok_九分接力_Pine2MultiSection_V6_C3_RAW基线交易明细_V13强平_2026-12-30.csv`
  in the sync pack; all source rows match the through-2026-09-28 subset of
  `scripts/v08/V6_C3_RAW_P2V13_ext_至2026-12-17.csv`. The repo keeps only
  exit date, exit time, net P&L and MAE, in
  [mnq_factory/tradeify-v13-raw.csv](mnq_factory/tradeify-v13-raw.csv). Verified:
  936 trades, 808 trade dates, 1,758 weekdays from 2020-01-02 to
  2026-09-28, $26,295.091351 raw net, and $641.405 raw EOD drawdown
  ($641.41 rounded half up). The B(2026)-scaled P2V13 file yields
  $44,086.09 over the same 936 trades; the v06 early-close RAW ledger
  yields $26,284.30. Neither is the requested exact RAW series.
- **Trade accounting:** haircut only positive trade closes, then subtract
  $6 per actual closed trade per contract (including a breakeven trade).
  The adverse excursion uses the `v08/lib7.py` convention: minimum of
  negative MAE minus $3 and the raw close or zero, then subtract $6.
  Prefix trade closes in exit-time order give the session's minimum. This
  replicates the supplied MAE approximation, not continuous net liquidation.
- **50K Flex:** as in `v08/sim7.py` and `v08/run8.py`, $2,000 EOD trail,
  lock at +$100 after EOD profit reaches $2,100, first payout only at
  or above $2,100, five winning days of at least $150, positive net
  cycle P&L after the first payout. Gross withdrawal is the least of
  half of account profit, the $2,500 cap, and balance above the locked
  floor plus a $1,500 reserve; a request must be at least $250. The same
  thresholds are generalized to 150K with the published
  [Select Flex](https://help.tradeify.co/en/articles/12853966-select-flex-and-select-daily-payout-policies)
  $4,500 trail, $250 winning day, and $4,500 gross cap. The 80% trader
  split is specified for this comparison; the attachment's original
  chain code applies 90% to Flex and 80% to Elite.
- **Sampling and metrics:** 600 synchronized moving-block paths, 300
  each at lengths 60 and 120 weekdays, seed 3 per block group. Begin
  fully funded; carry account state from the first 504 days into the
  second 504 days. Failed slots return after 20 full weekdays. No
  evaluations, replacement fee, payout approval lag, or Elite transition.
  P95 EOD drawdown is the per-path worst individual account trading
  drawdown before withdrawals or resets, not the bust calculation. The
  trading equity peak carries from startup into steady. Both measurement
  windows must meet ≤10% fleet bust and ≤$1,500 P95 EOD DD.
- **Mixed sensitivity only:** synthetic one-micro MGC and MES assume 936
  close days, 0.2 raw daily correlation with MNQ, and no intraday adverse
  excursion beyond the close. Tier B targets 35% of a $10,000 proxy B
  and Sharpe 1.3; Tier A parameters were not supplied, so it assumes
  50% and 1.8. MNQ takes both directions (589 long, 347 short); the
  synthetic series do not specify fill timestamps or directions for MES.
  Economic results do not verify direction compatibility, and a real
  guard would change the trades. Do not treat these rows as deployable.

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
