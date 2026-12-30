# Wave 17 — four-sleeve multi-timeframe MNQ arbiter, V1.2

Sealed IS: 2020-01-02–2023-12-29. Selection trials: 8. Cumulative M: 367 → 375.
Locked Wave 16 Trial 09 sleeves plus PR #17 RTH momentum. Raw 1m fills; one MNQ; $0.62 commission and one tick of slippage per side. Returns, drawdown and daily Sharpe use annual B.
Entry cutoff 16:25 ET (exclusive); flat 16:40 ET; roll sessions blacked out. Stop cap applies to initial distance, not realized gap losses or costs.
The five-year sample and OOS retention are not provable from four-year IS and are not credited at selection.

## Registered IS trials

Settings: priority; stop cap; session loss limit; PR #17 noise multiplier; PR #17 stop-range multiplier.

| Trial | Settings | Ann | Max DD | R/DD | PF | 2× PF | Sharpe | DSR(M) | Recovery (days) | Avg net / RT cost | Trades | Profitable years | Trim PF | Trim net (USD) | V1.2 IS verdict |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Gate | — | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180 | ≥4.00 | ≥250 | ≥70% | ≥1.10 | >0 | — |
| T01 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 2.00%; 1; 1.30; 0.15 | 76.863801% | 17.681560% | 4.347117 | 1.887215 | 1.784743 | 2.313258 | 0.985184 | 122 | 12.957158 | 550 | 100.000000% | 1.513522 | 9239.54 | Pass |
| T02 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 2.00%; 2; 1.30; 0.15 | 83.368484% | 16.575787% | 5.029534 | 1.882746 | 1.778582 | 2.416923 | 0.991920 | 122 | 12.648747 | 614 | 100.000000% | 1.503740 | 9927.38 | Pass |
| T03 | 5m Opening > 15m Momentum > 15m Breakout > 60m Macro; 2.00%; 1; 1.30; 0.15 | 76.863801% | 17.681560% | 4.347117 | 1.887215 | 1.784743 | 2.313258 | 0.985184 | 122 | 12.957158 | 550 | 100.000000% | 1.513522 | 9239.54 | Pass |
| T04 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 1.75%; 1; 1.30; 0.15 | 54.274239% | 33.645521% | 1.613119 | 1.784398 | 1.683329 | 1.841991 | 0.831490 | 196 | 11.183638 | 485 | 100.000000% | 1.388263 | 6013.99 | Fail: max_drawdown, recovery_days |
| T05 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 2.00%; 1; 1.50; 0.15 | 74.302186% | 17.969949% | 4.134802 | 1.902373 | 1.800448 | 2.250697 | 0.978534 | 189 | 13.384355 | 513 | 100.000000% | 1.504778 | 8603.55 | Fail: recovery_days |
| T06 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 2.00%; 2; 1.50; 0.15 | 80.632135% | 20.353418% | 3.961602 | 1.902731 | 1.799300 | 2.354659 | 0.988195 | 184 | 13.199159 | 566 | 100.000000% | 1.515008 | 9546.98 | Fail: max_drawdown, recovery_days |
| T07 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 2.00%; 1; 1.30; 0.12 | 62.227102% | 16.205489% | 3.839878 | 1.780335 | 1.674805 | 2.034824 | 0.921812 | 169 | 10.658714 | 561 | 100.000000% | 1.387991 | 6659.73 | Pass |
| T08 | 5m Opening > 15m Breakout > 15m Momentum > 60m Macro; 2.00%; 2; 1.45; 0.12 | 70.151306% | 18.310903% | 3.831122 | 1.854068 | 1.742521 | 2.211911 | 0.968801 | 102 | 11.363728 | 587 | 100.000000% | 1.462988 | 8099.98 | Pass |

## T02 — highest IS return/DD among passing trials

Wave 17 IS goals (separate from the V1.2 gate):
- Sharpe ≥1.90: **Pass**.
- DSR ≥0.85 (stretch ≥0.95): **Pass**.
- Recovery ≤150 days: **Pass**.
- DD ≤16%: **Miss**.
- PF ≥1.75: **Pass**.
- Trim PF ≥1.25: **Pass**.

Full-precision IS metrics:

```json
{
  "annual_return": 0.8336848352074449,
  "max_drawdown": 0.16575786504046733,
  "return_drawdown": 5.029534103880459,
  "pf": 1.882746120144828,
  "sharpe": 2.41692348387388,
  "recovery_days": 122,
  "underwater_at_end": true,
  "monthly_return": 0.06947373626728708,
  "stress_pf": 1.7785821395018069,
  "stress_net_usd": 16021.220091034158,
  "dsr": 0.9919202628296065,
  "total_trials": 375,
  "round_trip_usd": 2.24,
  "mean_trade_usd": 28.33319233067452,
  "trade_cost_multiple": 12.64874657619398,
  "net_usd": 17396.580091034157,
  "trade_count": 614,
  "years_elapsed": 3.991868416189244,
  "includes_2020_and_2022": true,
  "worst_year_return": 0.5319703063667126,
  "profitable_year_fraction": 1.0,
  "consecutive_losing_years": 0,
  "without_best_year": 2.0597641038635723,
  "annual": [
    {
      "year": 2020,
      "capital_usd": 3509.2000000000003,
      "return": 0.5319703063667126
    },
    {
      "year": 2021,
      "capital_usd": 5154.0,
      "return": 0.6736641088662547
    },
    {
      "year": 2022,
      "capital_usd": 6533.400000000001,
      "return": 1.2681960588569616
    },
    {
      "year": 2023,
      "capital_usd": 4416.3,
      "return": 0.8541296886306048
    }
  ],
  "trimmed": {
    "requested": 13,
    "removed": 13,
    "net_usd": 9927.382298950874,
    "pf": 1.5037402846844463
  }
}
```

### IS active-day B-normalized sleeve correlations

Realized arbiter fills; each pair uses days with nonzero P&L in either sleeve.
Filled trades: 5m Opening = 104, 15m Breakout = 9, 15m Momentum = 342, 60m Macro = 159.

| Pearson r | 5m Opening | 15m Breakout | 15m Momentum | 60m Macro |
| :--- | ---: | ---: | ---: | ---: |
| 5m Opening | 1.000000 | -0.010440 | -0.035640 | -0.014306 |
| 15m Breakout | -0.010440 | 1.000000 | -0.008522 | -0.027982 |
| 15m Momentum | -0.035640 | -0.008522 | 1.000000 | 0.020240 |
| 60m Macro | -0.014306 | -0.027982 | 0.020240 | 1.000000 |

| Active days | 5m Opening | 15m Breakout | 15m Momentum | 60m Macro |
| :--- | ---: | ---: | ---: | ---: |
| 5m Opening | 104 | 113 | 400 | 243 |
| 15m Breakout | 113 | 9 | 350 | 156 |
| 15m Momentum | 400 | 350 | 342 | 455 |
| 60m Macro | 243 | 156 | 455 | 148 |

**IS selection:** 5/8 passed; T02 locked.

## Locked IS plateau (±20%)

Audited cumulative M: 379; audited IS DSR: 0.991830.
Trial 09 sleeves, priority, loss limit and stop cap remain fixed.

| Axis | Factor | Value | PF |
|:---|---:|---:|---:|
| noise_mult | 0.8 | 1.04 | 1.694876 |
| noise_mult | 1.2 | 1.56 | 1.904291 |
| stop_range_mult | 0.8 | 0.12 | 1.780048 |
| stop_range_mult | 1.2 | 0.18 | 1.824929 |

PF ≥ 1.30: 100.00%; PF ≥ 1.40: 100.00%.

One locked OOS evaluation (2024-01-02–2026-11-27; baseline and 2× costs); both IS prefixes reproduced.
Python hard gates: 6/6. Independent QuantConnect reproduction is pending.

## Combined MNQ scorecard: `mtf_4sleeve_arbiter_1m` — **淘汰**

2020-01-02 to 2026-11-27 (2,440,423 1m bars across 1,787 sessions). Sources: `local OHLCV` × 2,440,423.
Data: 27 instrument switches. Roll gaps are excluded from execution P&L. Indicators use back-adjusted prices; execution and benchmark B use raw prices.

Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 22,695.98.
Parameters: `priority=('opening_hour_eod_runner', 'compression_breakout', 'rth_intraday_momentum', 'macro_trend_60m')`, `max_stop_pct_of_B=0.02`, `max_losses_per_session=2`, `noise_mult=1.3`, `stop_range_mult=0.15`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 58.23% (monthly 4.85%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 25.29% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 2.30 | ≥ 1.30 | ≥ 2.00 | champion |
| Profit factor | 1.47 (2× 1.41) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | below |
| Daily-equity Sharpe | 1.83 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9877 (N=379) | ≥ 0.80 | ≥ 0.95 | champion |
| Longest recovery (calendar days) | 489 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 8.86× (USD 19.86 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 1143 trades; 6.91 years; 2020 and 2022: yes; worst -3.96% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | champion |
| Annual stability | 85.71% profitable; 1 consecutive loss years; 275.26% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | pass |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 100.00% at PF ≥ 1.40; 4 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 63.10%; annualized return 28.61% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.41; net USD 20,135.66. |
| 2. Remove top 2% of trades (minimum 5 winners) | pass | Removed 23 of 23 requested; PF 1.15; net USD 7,172.72. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 375; additional grid trials: 4; DSR N: 379. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 614 | 1.88 | 83.37% |
| OOS | 2024-01-02 to 2026-11-27 | 529 | 1.19 | 23.85% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 53.20% |
| 2021 | 5,154.00 | 67.37% |
| 2022 | 6,533.40 | 126.82% |
| 2023 | 4,416.30 | 85.41% |
| 2024 | 6,801.60 | 53.85% |
| 2025 | 8,494.00 | -3.96% |
| 2026 | 10,173.80 | 19.39% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.


## IS / OOS / combined comparison

| Metric | IS | OOS | Combined |
|:---|---:|---:|---:|
| Ann | 83.368484% | 23.850293% | 58.230139% |
| Max DD | 16.575787% | 25.288644% | 25.288644% |
| R/DD | 5.029534 | 0.943123 | 2.302620 |
| PF | 1.882746 | 1.188099 | 1.474009 |
| 2× PF | 1.778582 | 1.141988 | 1.406331 |
| Sharpe | 2.416923 | 0.859425 | 1.828994 |
| DSR(M) | 0.991830 | 0.055073 | 0.987740 |
| Recovery (days) | 122 | 489 | 489 |
| Avg net / RT cost | 12.648747 | 4.472220 | 8.864510 |
| Trades | 614 | 529 | 1143 |
| Profitable years | 100.000000% | 66.666667% | 85.714286% |
| Trim PF | 1.503740 | 0.897143 | 1.149804 |
| Trim net (USD) | 9927.38 | -2897.84 | 7172.72 |

PF retention: 63.104559%; annual-return retention: 28.608284%.

## Tradeify 50K — historical EOD check

**Fail**: max trailing EOD DD $2,222.39 on 2026-09-16 (limit $2,000); worst session $-368.10 on 2026-04-16; late or overnight exits: 0 (16:40 ET cutoff).
This does not model intraday liquidation or other Tradeify rules.

### Combined active-day B-normalized sleeve correlations

Realized arbiter fills; each pair uses days with nonzero P&L in either sleeve.
Filled trades: 5m Opening = 170, 15m Breakout = 23, 15m Momentum = 591, 60m Macro = 359.

| Pearson r | 5m Opening | 15m Breakout | 15m Momentum | 60m Macro |
| :--- | ---: | ---: | ---: | ---: |
| 5m Opening | 1.000000 | -0.007005 | -0.033318 | -0.008337 |
| 15m Breakout | -0.007005 | 1.000000 | -0.006726 | -0.018632 |
| 15m Momentum | -0.033318 | -0.006726 | 1.000000 | 0.012164 |
| 60m Macro | -0.008337 | -0.018632 | 0.012164 | 1.000000 |

| Active days | 5m Opening | 15m Breakout | 15m Momentum | 60m Macro |
| :--- | ---: | ---: | ---: | ---: |
| 5m Opening | 170 | 193 | 684 | 486 |
| 15m Breakout | 193 | 23 | 612 | 352 |
| 15m Momentum | 684 | 612 | 591 | 848 |
| 60m Macro | 486 | 352 | 848 | 331 |
