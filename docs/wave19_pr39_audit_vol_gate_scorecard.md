# Wave 19 — PR #39 drawdown audit and causal gates, V1.2

**Decision: reject under V1.2.** Trial 02 won sealed IS with the highest passing return/drawdown and was the only Wave 19 candidate evaluated OOS. It missed the absolute drawdown objective, both retention objectives, and Tradeify 50K. No second candidate was evaluated OOS.

Sealed IS sessions: 2020-01-02–2023-12-29; release holdout sessions: 2024-01-02–2026-11-27. The release does not cover December 2026. Cumulative M: 323 → 327 before selection.

The 1m Bar Magnifier fills one MNQ on raw prices; PR #15/17 signal on 15m and PR #36 on 5m. Costs: $0.62 and one tick per side. Yearly B and daily-equity Sharpe follow PR #39.

The vol pause compares prior-closed RTH 20-day annualized realized vol to the expanding p90 of strictly earlier valid observations, without carrying forward a missing RTH close. Until 60 prior observations exist, or if vol is missing or equals the threshold, entries remain eligible. The short gate uses the prior-closed 20-session adjusted RTH change divided by the raw starting close, so a future roll's additive adjustment cannot change the return. It blocks shorts on positive or zero return, allows them on negative or missing return, and leaves longs eligible. Both rules only mask new entries, not incumbent exits. The stop cap skips entries with initial stop distance strictly above 1.5% B; it does not move a stop.

The 12 sealed screening bars are exactly Wave 13’s (including ≥200 trades). The full V1.2 ≥250-trade/≥5-year sample bar, plateau and OOS retention are separate certification checks, not claims about the four-year IS slice.

| Trial | Rule | Ann | Max DD | R/DD | PF | 2× PF | Daily Sharpe | DSR | Recovery | Mean trade / cost | Trades | Profitable years | Consecutive losing years | IS verdict |
|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | — | ≥22% | ≤20% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥200 | ≥70% | <2 | — |
| 01 | Expanding p90 vol pause (60 prior observations) | 62.60% | 18.06% | 3.466 | 1.649 | 1.554 | 1.975 | 0.8940 | 117 | 9.15 | 641 | 100.00% | 0 | Pass |
| 02 | Shorts require negative prior 20-session RTH trend | 78.84% | 13.13% | 6.005 | 1.869 | 1.772 | 2.379 | 0.9892 | 117 | 12.95 | 565 | 100.00% | 0 | Pass |
| 03 | Initial stop cap of 1.5% B | 44.76% | 18.71% | 2.392 | 1.707 | 1.593 | 1.755 | 0.7808 | 206 | 8.66 | 505 | 100.00% | 0 | Fail: dsr, recovery_days |
| 04 | Expanding p90 vol pause + short downtrend | 68.92% | 13.13% | 5.249 | 1.772 | 1.678 | 2.182 | 0.9629 | 117 | 11.47 | 537 | 100.00% | 0 | Pass |

Locked **Trial 02**, highest IS R/DD among passing trials; one OOS evaluation.
Audited cumulative M: **339** including 12 axial robustness trials. The continuous replay carries IS equity state into OOS; slice metrics are scored independently.

## Combined MNQ scorecard: `three_engine_arbiter_1m` — **淘汰**

2020-01-02 to 2026-11-27 (2,440,423 1m bars across 1,787 sessions). Sources: `local OHLCV` × 2,440,423.
Data: 27 instrument switches. Roll gaps are excluded from execution P&L. Indicators use back-adjusted prices; execution and benchmark B use raw prices.

Fixed 1 contract; USD 0.62 commission and 1 tick(s) slippage per side; net P&L USD 22,132.10.
Parameters: `breakout_stop_atr=2.5`, `pullback_stop_atr=1.55`, `momentum_stop_atr=0.12`, `opening_min_efficiency=0.64`, `opening_stop_atr_mult=1.55`, `opening_trail_atr_mult=5.0`, `max_losses_per_day=None`, `max_stop_pct_of_b=None`, `chop_min_er20=None`, `vol_regime_max_ann_vol=None`, `dd_throttle_pct=None`, `vol_pause_expanding_pct=None`, `vol_pause_min_obs=60`, `short_require_downtrend=True`, `trend_lookback_sessions=20`.

## Acceptance metrics

| Metric | Result | 达标 | 王牌 | Status |
|---|---|---|---|---|
| Annualized net return (simple) | 54.96% (monthly 4.58%) | ≥ 22% (monthly ≥ 1.8%) | ≥ 35% (monthly ≥ 2.9%) | champion |
| Maximum drawdown | 25.62% | ≤ 20% | ≤ 15% | redline |
| Return / drawdown | 2.15 | ≥ 1.30 | ≥ 2.00 | champion |
| Profit factor | 1.55 (2× 1.48) | ≥ 1.60; 2× ≥ 1.35 | ≥ 1.80; 2× ≥ 1.50 | borderline |
| Daily-equity Sharpe | 1.86 | ≥ 1.00 | ≥ 1.30 | champion |
| Deflated Sharpe | 0.9908 (N=339) | ≥ 0.80 | ≥ 0.95 | champion |
| Longest recovery (calendar days) | 574 (open drawdown at end: yes) | ≤ 180 | ≤ 120 | redline |
| Mean trade net / round-trip cost | 10.31× (USD 23.10 net, USD 2.24 cost) | ≥ 4× | ≥ 6× | champion |
| Sample and regime coverage | 958 trades; 6.91 years; 2020 and 2022: yes; worst 6.47% | ≥ 250 trades, ≥ 5 years, includes 2020 and 2022 | ≥ 300 trades, worst year ≥ −15% | champion |
| Annual stability | 100.00% profitable; 0 consecutive loss years; 247.31% without best year | ≥ 70% profitable, no consecutive losses | ≥ 80% profitable; worst year flat or better¹ | champion |
| ±20% parameter plateau | 100.00% at PF ≥ 1.30; 100.00% at PF ≥ 1.40; 12 neighbors | ≥ 70% with PF ≥ 1.30 | ≥ 80% with PF ≥ 1.40; no axial cliff | champion |
| Out-of-sample retention | PF 68.06%; annualized return 28.28% | PF and annualized return each ≥ 70% of IS | Same plus QC replication | below |

¹ The rule does not quantify a 'small loss'; flat or positive is used for 王牌 annual stability.

## Hard gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Double costs | pass | PF 1.48; net USD 19,986.18. |
| 2. Remove top 2% of trades (minimum 5 winners) | pass | Removed 20 of 20 requested; PF 1.22; net USD 8,893.29. |
| 3. No normalization inflation | pass | Yearly benchmark B and daily-equity Sharpe used. |
| 4. Independent platform reproduction | pending | Independent QuantConnect reproduction not run; Python screening only. |
| 5. Single contract before money management | pass | ±1 or flat; no sizing or compounding. Live account capital not assessed. |
| 6. Parameter plateau | pass | Isolated: no; neighbor pass rate 100.00%. |
| 7. Register all trials | pass | Input including baseline: 327; additional grid trials: 12; DSR N: 339. |

## Chronological holdout

| Slice | Dates | Trades | PF | Annualized return |
|---|---|---:|---:|---:|
| IS | 2020-01-02 to 2023-12-29 | 565 | 1.87 | 78.84% |
| OOS | 2024-01-02 to 2026-11-27 | 393 | 1.27 | 22.29% |

## Yearly benchmarks

| Year | B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 74.47% |
| 2021 | 5,154.00 | 49.16% |
| 2022 | 6,533.40 | 132.16% |
| 2023 | 4,416.30 | 58.93% |
| 2024 | 6,801.60 | 21.68% |
| 2025 | 8,494.00 | 6.47% |
| 2026 | 10,173.80 | 36.61% |

This is a backtest classification, not live eligibility. Paper/live deviation and account capital are not tested.

## IS / OOS / combined comparison

| Metric | IS | OOS | Combined |
|:---|---:|---:|---:|
| annual_return | 78.84% | 22.29% | 54.96% |
| max_drawdown | 13.13% | 25.62% | 25.62% |
| return_drawdown | 6.005 | 0.870 | 2.145 |
| pf | 1.869 | 1.272 | 1.554 |
| stress_pf | 1.772 | 1.225 | 1.485 |
| sharpe | 2.379 | 0.938 | 1.859 |
| dsr | 0.9888 | 0.0786 | 0.9908 |
| recovery_days | 117 | 574 | 574 |
| trade_cost_multiple | 12.95 | 6.53 | 10.31 |
| trade_count | 565 | 393 | 958 |
| profitable_year_fraction | 100.00% | 100.00% | 100.00% |
| consecutive_losing_years | 0 | 0 | 0 |

OOS objectives: DD **25.62%** (≤20%); PF retention **68.06%** and annual-return retention **28.28%** (both ≥70%). **Fail.**

## ±20% IS axial plateau

Axes: six continuous baseline engine parameters; locked structural filters are held fixed.

| Axis | Factor | Value | PF |
|:---|---:|---:|---:|
| breakout_stop_atr | 0.8 | 2 | 1.9005 |
| breakout_stop_atr | 1.2 | 3 | 1.8911 |
| pullback_stop_atr | 0.8 | 1.24 | 1.8937 |
| pullback_stop_atr | 1.2 | 1.86 | 1.8633 |
| momentum_stop_atr | 0.8 | 0.096 | 1.8106 |
| momentum_stop_atr | 1.2 | 0.144 | 1.8399 |
| opening_min_efficiency | 0.8 | 0.512 | 1.7604 |
| opening_min_efficiency | 1.2 | 0.768 | 1.9394 |
| opening_stop_atr_mult | 0.8 | 1.24 | 1.8943 |
| opening_stop_atr_mult | 1.2 | 1.86 | 1.8066 |
| opening_trail_atr_mult | 0.8 | 4 | 1.8241 |
| opening_trail_atr_mult | 1.2 | 6 | 1.8678 |

## Active-day B-normalized family correlation (combined)

Each pair uses sessions with nonzero P&L in either family; PR #15 combines breakout and pullback.

| Family | PR #15 | PR #17 | PR #36 |
|:---|---:|---:|---:|
| PR #15 | 1.000000 | -0.017647 | -0.010943 |
| PR #17 | -0.017647 | 1.000000 | -0.035338 |
| PR #36 | -0.010943 | -0.035338 | 1.000000 |

Pairwise sample sizes:

| Family | PR #15 | PR #17 | PR #36 |
|:---|---:|---:|---:|
| PR #15 | 425 | 791 | 560 |
| PR #17 | 791 | 380 | 472 |
| PR #36 | 560 | 472 | 153 |

## Tradeify 50K — historical EOD check

**Fail**: max EOD trailing drawdown $2,385.81 on 2026-07-30 vs $2,000; worst session $-341.25 on 2026-06-29; 0 late or overnight exits (16:40 ET cutoff). This does not model intraday liquidation or other Tradeify rules.

## Forensic audit — original PR #39 Trial 01 (M=323)

Independent replay of the already disclosed baseline, not a Wave 19 trial or holdout evaluation. The continuous replay reproduces the sealed IS trades, owners and daily P&L at normal and double costs.

| Slice | Ann | Max DD | PF | 2× PF | Daily Sharpe | DSR (M=323) | Recovery days | Trades |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| IS | 72.51315423% | 18.05923782% | 1.74096693 | 1.64254302 | 2.18112474 | 0.96131264 | 117 | 669 |
| OOS | 18.10086496% | 25.23042014% | 1.19789410 | 1.14881804 | 0.71894214 | 0.03768182 | 631 | 486 |
| Combined | 49.53576391% | 25.23042014% | 1.45068196 | 1.38025191 | 1.64475833 | 0.95203488 | 631 | 1155 |

OOS PF retention: **68.80625229%**; annualized return retention: **24.96218121%**. Both miss 70%. Tradeify 50K EOD check: **Pass**, $1,975.01 on 2026-07-30 vs $2,000; 0 late or overnight exits. Tradeify tracks dollar P&L, not B-normalized equity.

### IS — drawdown and attribution

Largest drawdown: **2020-11-05 → 2021-01-19**, +56.04679742% → +37.98755960% of slice B-normalized equity; **18.05923782%** depth and **$-692.46980** P&L. Peak to trough: 75 days. Recovered 2021-03-02, 117 days after the peak.
Continuous baseline equity on the same dates: +56.04679742% → +37.98755960%.

Attribution uses executed trades within the arbiter, not isolated sleeve replays. Contribution and clipped period P&L exclude the peak session and include the trough session.

| Partition | Trades | Win rate | Net USD | Net %B | PF | Own max DD %B | DD window USD | DD window pp | Share of loss |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Portfolio | 669 | 38.71450% | +15,729.16183 | +289.46297% | 1.74097 | 18.05924% | -692.46980 | -18.05924 | 100.00000% |
| PR #15 | 231 | 49.78355% | +5,861.06623 | +107.72309% | 1.68052 | 17.51226% | -568.85408 | -13.50876 | 74.80251% |
| PR #17 | 334 | 32.63473% | +6,916.52571 | +128.98550% | 1.76004 | 13.80124% | +0.60429 | -1.01064 | 5.59623% |
| PR #36 | 104 | 33.65385% | +2,951.56989 | +52.75438% | 1.83969 | 22.57157% | -124.22000 | -3.53984 | 19.60126% |
| Long | 464 | 43.31897% | +11,807.72488 | +229.47166% | 1.78355 | 18.05513% | -544.31265 | -14.22159 | 78.74968% |
| Short | 205 | 28.29268% | +3,921.43695 | +59.99131% | 1.63676 | 16.56113% | -148.15714 | -3.83765 | 21.25032% |
| PR #15 Long | 231 | 49.78355% | +5,861.06623 | +107.72309% | 1.68052 | 17.51226% | -568.85408 | -13.50876 | 74.80251% |
| PR #15 Short | 0 | — | +0.00000 | +0.00000% | — | 0.00000% | +0.00000 | +0.00000 | -0.00000% |
| PR #17 Long | 168 | 38.69048% | +5,117.88429 | +99.58739% | 2.13649 | 9.87536% | +148.76143 | +2.82701 | -15.65409% |
| PR #17 Short | 166 | 26.50602% | +1,798.64143 | +29.39811% | 1.39127 | 24.11692% | -148.15714 | -3.83765 | 21.25032% |
| PR #36 Long | 65 | 32.30769% | +828.77436 | +22.16118% | 1.42424 | 13.11442% | -124.22000 | -3.53984 | 19.60126% |
| PR #36 Short | 39 | 35.89744% | +2,122.79553 | +30.59320% | 2.35946 | 12.46424% | +0.00000 | +0.00000 | -0.00000% |

| Month | USD | Total pp | PR #15 pp | PR #17 pp | PR #36 pp | Long pp | Short pp |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2020-11 | -350.14222 | -9.97784 | -5.60325 | -0.89858 | -3.47601 | -8.05151 | -1.92632 |
| 2020-12 | -158.28070 | -4.51045 | -2.14162 | -2.30500 | -0.06383 | -3.41907 | -1.09138 |
| 2021-01 | -184.04688 | -3.57095 | -5.76390 | +2.19294 | +0.00000 | -2.75101 | -0.81995 |

| Quarter | USD | Total pp | PR #15 pp | PR #17 pp | PR #36 pp | Long pp | Short pp |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2020Q4 | -508.42292 | -14.48829 | -7.74487 | -3.20358 | -3.53984 | -11.47059 | -3.01770 |
| 2021Q1 | -184.04688 | -3.57095 | -5.76390 | +2.19294 | +0.00000 | -2.75101 | -0.81995 |

### OOS — drawdown and attribution

Largest drawdown: **2024-07-24 → 2025-03-20**, +30.19659290% → +4.96617277% of slice B-normalized equity; **25.23042014%** depth and **$-1,921.16581** P&L. Peak to trough: 239 days. Recovered 2026-04-16, 631 days after the peak.
Continuous baseline equity on the same dates: +319.65956301% → +294.42914288%.

Attribution uses executed trades within the arbiter, not isolated sleeve replays. Contribution and clipped period P&L exclude the peak session and include the trough session.

| Partition | Trades | Win rate | Net USD | Net %B | PF | Own max DD %B | DD window USD | DD window pp | Share of loss |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Portfolio | 486 | 33.53909% | +4,824.00685 | +52.58155% | 1.19789 | 25.23042% | -1,921.16581 | -25.23042 | 100.00000% |
| PR #15 | 175 | 45.14286% | +956.00077 | +6.85186% | 1.08371 | 39.04064% | -999.39724 | -13.55872 | 53.73956% |
| PR #17 | 248 | 25.80645% | +1,894.44714 | +21.53794% | 1.19847 | 16.23286% | -806.94857 | -10.74428 | 42.58462% |
| PR #36 | 63 | 31.74603% | +1,973.55894 | +24.19175% | 1.57862 | 8.77208% | -114.82000 | -0.92742 | 3.67582% |
| Long | 315 | 38.73016% | +4,166.01592 | +46.16284% | 1.25366 | 31.98526% | -1,400.47009 | -18.61542 | 73.78166% |
| Short | 171 | 23.97661% | +657.99093 | +6.41871% | 1.08273 | 18.73058% | -520.69571 | -6.61500 | 26.21834% |
| PR #15 Long | 175 | 45.14286% | +956.00077 | +6.85186% | 1.08371 | 39.04064% | -999.39724 | -13.55872 | 53.73956% |
| PR #15 Short | 0 | — | +0.00000 | +0.00000% | — | 0.00000% | +0.00000 | +0.00000 | -0.00000% |
| PR #17 Long | 106 | 27.35849% | +852.00429 | +14.45744% | 1.20498 | 10.09088% | -119.41286 | -0.92218 | 3.65505% |
| PR #17 Short | 142 | 24.64789% | +1,042.44286 | +7.08050% | 1.19345 | 17.96832% | -687.53571 | -9.82210 | 38.92958% |
| PR #36 Long | 34 | 41.17647% | +2,358.01086 | +24.85354% | 3.78626 | 4.13452% | -281.66000 | -4.13452 | 16.38705% |
| PR #36 Short | 29 | 20.68966% | -384.45192 | -0.66179% | 0.85009 | 15.92640% | +166.84000 | +3.20710 | -12.71124% |

| Month | USD | Total pp | PR #15 pp | PR #17 pp | PR #36 pp | Long pp | Short pp |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2024-07 | -4.86000 | -0.07145 | +0.00000 | -0.07145 | +0.00000 | -1.14166 | +1.07021 |
| 2024-08 | -1244.22213 | -18.29308 | -6.44097 | -6.49719 | -5.35492 | -12.52053 | -5.77255 |
| 2024-09 | +693.07225 | +10.18984 | +0.88963 | -2.24502 | +11.54522 | +0.85670 | +9.33314 |
| 2024-10 | -160.81244 | -2.36433 | +0.51770 | -2.88203 | +0.00000 | +1.29042 | -3.65475 |
| 2024-11 | +64.69416 | +0.95116 | +2.31634 | -0.34719 | -1.01800 | +1.10161 | -0.15045 |
| 2024-12 | -239.69197 | -3.52405 | -6.28059 | +5.79906 | -3.04252 | -0.26509 | -3.25896 |
| 2025-01 | -513.88442 | -6.04997 | -0.38237 | -3.62521 | -2.04238 | -3.03022 | -3.01975 |
| 2025-02 | +304.48143 | +3.58466 | +0.68896 | +2.94845 | -0.05274 | +1.46551 | +2.11916 |
| 2025-03 | -819.94269 | -9.65320 | -4.86742 | -3.82369 | -0.96209 | -6.37214 | -3.28106 |

| Quarter | USD | Total pp | PR #15 pp | PR #17 pp | PR #36 pp | Long pp | Short pp |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2024Q3 | -556.00988 | -8.17469 | -5.55134 | -8.81366 | +6.19031 | -12.80549 | +4.63080 |
| 2024Q4 | -335.81025 | -4.93722 | -3.44655 | +2.56984 | -4.06052 | +2.12693 | -7.06416 |
| 2025Q1 | -1029.34568 | -12.11850 | -4.56083 | -4.50045 | -3.05722 | -7.93686 | -4.18164 |

Largest OOS episodes (plus the unrecovered episode, if separate; 20 total):

| Peak | Trough | Depth | Recovered | Days to recovery or cutoff |
| --- | --- | --- | --- | --- |
| 2024-07-24 | 2025-03-20 | 25.23042014% | 2026-04-16 | 631 |
| 2026-05-13 | 2026-07-30 | 19.41275484% | 2026-08-14 | 93 |
| 2026-08-21 | 2026-09-18 | 7.51607952% | 2026-09-23 | 33 |
| 2024-01-23 | 2024-02-07 | 6.93987586% | 2024-04-15 | 83 |
| 2026-10-15 | 2026-10-27 | 5.32047304% | 2026-11-05 | 21 |
| 2026-11-13 | 2026-11-17 | 3.90910265% | Open | 14 |

### IS-only gate diagnostics

| Feature | N | p10 | p25 | p50 | p75 | p90 | p95 | p99 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Prior 20-day annualized vol | 1011 | 11.82058% | 16.42291% | 21.53111% | 29.52026% | 35.69958% | 41.78987% | 91.32732% |
| Prior 20-session signed RTH return | 1013 | -7.74156% | -3.22853% | 2.43811% | 5.94907% | 8.87581% | 10.88951% | 15.32725% |
| Initial stop %B (executed entries) | 669 | 0.82318% | 0.99272% | 1.24838% | 1.68585% | 2.33812% | 2.64218% | 3.47492% |

Expanding p90 marked 51/951 eligible sessions and 28/669 executed entries. 116/204 shorts with known trend entered in positive trend. 219/669 executed initial stops exceeded 1.5% B; this is a diagnostic, not the number of trades removed by a replay.

Excluding the two carried observations changed the pause flag on 2022-06-03, when no engine submitted an entry request. Trials 01 and 04 retain their recorded IS results. Trial 02 does not use the vol pause; its single OOS certification was not replayed.

## Reproduction

Use the four assets from GitHub release `data-mnq-2020-2026` in `nzswj/Devin`. The unified run reads raw 1m bars and roll dates and aggregates native 5m/15m signals from those same bars; it does not use separate 5m/15m files for execution.
The baseline audit is separate from certification and never modifies the trial ledger.

```bash
python scripts/wave19_pr39_audit_vol_gate.py \
  --data /home/ubuntu/data/mnq_databento \
  --trial-ledger /home/ubuntu/data/wave19_trial_ledger.json \
  --report /home/ubuntu/data/wave19_certification.md
python scripts/wave19_pr39_audit_vol_gate.py --audit-baseline \
  --data /home/ubuntu/data/mnq_databento \
  --report /home/ubuntu/data/wave19_baseline_audit.md
```

Start certification with the intact M=323 ledger, or with an absent ledger on a fresh reproduction; the script seeds PR #39 history in that case. It refuses to replay against a ledger that already contains Wave 19. The recorded run finished with M=339 (four screening trials and 12 IS neighbors) and one exclusive OOS lock for Trial 02. Do not reset the recorded ledger to retry or select on OOS.
