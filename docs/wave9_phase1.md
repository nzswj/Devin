# Wave 9 Phase 1: canonical 15-minute MNQ structural scan

The unit of trial registration is a signal specification, not a replay at 2× costs or an annual slice. This scan registers **N = 7**. Annual diagnostics reuse the fixed specifications with causal warm-up (no annual refit). It neither selects a combination nor opens the holdout. The stock V1.2 engine marks one MNQ contract per primitive, with annual B from the first Globex session close × $2 × 20%, $0.62 commission plus one tick of slippage per side, and no compounding. Annual PF and trade counts assign trades by exit Globex session; annual return and correlations mark P&L by session, including zero-P&L days. The 7×7 matrix is Pearson on daily net dollars.

Run `python -m scripts.wave9_scan data` after downloading the two assets from `data-mnq-2020-2026`. IS ends before the first 2024 Globex session: the bounded reader stops on the next timestamp and passes only IS OHLCV records to pandas. The roll file corroborates the count; actual dated symbols trigger the audited old-close liquidation, not a blanket skip based on a future observed switch. ATR never compares prices across a roll. No data-dependent cutoff is applied to OOS.

## Canonical definitions and research lineage

These are fixed MNQ adaptations, not replications of the cited underlying markets or parameter estimates. RTH means the scheduled U.S. cash-equity session on CME equity-index futures (09:30–16:00 ET, 13:00 early cash close where applicable; no cash RTH on exchange holidays). Entries and scheduled exits use the audited next-bar open, including the opening price of the 16:00 bar for a 16:00 boundary fill. VWAP is bar-typical-price times volume, and ATR uses the simple mean of RTH true ranges (high–low if previous close is unavailable or from another contract). Staged stops use repository defaults (move to breakeven after 1R, to +1R after 2R, effective next bar). There is no ATR trailing option enabled.

| Primitive | Fixed implementation | Research lineage |
| --- | --- | --- |
| P1_TOM | Long RTH on the last two and first three scheduled cash trading days of each month. | McConnell and Xu (2008), *Equity Returns at the Turn of the Month*; the requested window is an adaptation. |
| P2_DOW_HOLIDAY | Long RTH on the cash session before an observed cash-market holiday, or on Tuesday after a negative Monday RTH return. A date satisfying both generates one trade. | Ariel (1990), *High Stock Returns before Holidays*; French (1980), *Stock Returns and the Weekend Effect*. The conditional Tuesday rule tests a reversal hypothesis rather than replicating French. |
| P3_IBS_VOL | Previous completed RTH IBS <0.20 and ATR5/ATR20 <1.5; long next RTH, flat by its close. These filters do not require the same contract as the prior session. Daily IBS >0.80 can only be confirmed at a daily close, so it never extends or shortens that same close deadline. | Pagonidis, [*The IBS Effect: Mean Reversion in Equity ETFs*](https://www.naaim.org/wp-content/uploads/2014/04/00V_Alexander_Pagonidis_The-IBS-Effect-Mean-Reversion-in-Equity-ETFs-1.pdf); vol gate is a predeclared adaptation. |
| P4_OR30_VWAP | Compare the **10:00-stamped bar’s close (known at 10:15)** to the 09:30 and 09:45 bars’ range and three-bar cumulative VWAP. Enter next open, initial stop one opening-range width from entry, flat at RTH close. The 10:00 boundary close belongs to the opening range itself and cannot break it. | Gao, Han, Li, and Zhou (2018), *Market Intraday Momentum*; Crabel (1990), *Day Trading with Short Term Price Patterns and Opening Range Breakout*. |
| P5_NR7_VOLCOMP | Prior RTH is tied for narrowest range of seven or ATR5/ATR20 <0.80. First intraday close outside the prior RTH range triggers next-open entry; initial stop one prior ATR14, flat at RTH close. | Crabel (1990), *Day Trading with Short Term Price Patterns and Opening Range Breakout*; ATR filter is an adaptation. |
| P6_GAP_FADE | Compare the 09:30 open to the prior RTH close, conditional on the requested inclusive ATR14 bounds and prior IBS. Enter 09:45 only if the 09:30 bar did not already fill the gap; exit by resting limit at prior close, initial one-ATR14 staged stop, or RTH close. | Caporale and Plastun (2017), [*Price Gaps: Another Market Anomaly?*](https://doi.org/10.1080/10293523.2017.1333563); conditional fade is a hypothesis, not a result established by the paper. |
| P7_OVERNIGHT_DRIFT | Long at 16:00 ET when the completed RTH ATR5/ATR20 is below 1.5; exit at the next scheduled cash open. No 16:00 entry on early-close dates or without an in-period exit. | Berkman, Koch, Tuttle, and Zhang (2012), *Paying Attention: Overnight Returns and the Hidden Cost of Buying at the Open*. |

## Phase 1 results

**Do not advance.** P3 was the only primitive positive in all four years, so there are not two eligible primitives to combine. P3 also missed the V1.2 IS bars on drawdown (43.75% vs ≤20%), profit factor (1.306 vs ≥1.60), and recovery (453 vs ≤180 days). None of the seven clears the IS bars; the holdout remains sealed.

Initial stop distances are rounded down to whole MNQ ticks, with a one-tick minimum. The fixed staged locks use this tick-aligned initial risk.

The two downloaded assets matched the release SHA-256 checksums. The scan used 94,146 bars, 1,034 Globex sessions from 2020-01-02 through 2023-12-29, and 16 dated-symbol switches.

### Full IS

| Primitive | Trades | Ann | Max DD | Return/DD | PF | Daily Sharpe | Recovery d | Avg trade / cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P1_TOM | 240 | 43.97% | 70.67% | 0.622 | 1.282 | 0.868 | 701 | 13.828 |
| P2_DOW_HOLIDAY | 102 | 10.31% | 53.47% | 0.193 | 1.101 | 0.316 | 627 | 5.574 |
| P3_IBS_VOL | 199 | 44.06% | 43.75% | 1.007 | 1.306 | 0.963 | 453 | 15.858 |
| P4_OR30_VWAP | 373 | 4.25% | 117.68% | 0.036 | 1.111 | 0.098 | 1217 | 3.980 |
| P5_NR7_VOLCOMP | 254 | 17.83% | 54.17% | 0.329 | 1.202 | 0.419 | 566 | 7.956 |
| P6_GAP_FADE | 135 | 10.48% | 61.98% | 0.169 | 1.086 | 0.384 | 1190 | 3.390 |
| P7_OVERNIGHT_DRIFT | 942 | 42.63% | 162.92% | 0.262 | 1.051 | 0.591 | 767 | 1.750 |

### Annual IS (Net / PF / Trades; PF and trades assigned by exit session)

| Primitive | 2020 | 2021 | 2022 | 2023 | Positive every year |
| --- | --- | --- | --- | --- | --- |
| P1_TOM | 111.08% / 1.950 / 60 | -49.98% / 0.685 / 60 | 45.37% / 1.301 / 60 | 69.06% / 1.711 / 60 | No |
| P2_DOW_HOLIDAY | 5.43% / 1.079 / 23 | 31.55% / 1.835 / 27 | -31.71% / 0.682 / 33 | 35.88% / 1.972 / 19 | No |
| P3_IBS_VOL | 114.66% / 2.950 / 38 | 29.60% / 1.415 / 43 | 4.52% / 1.024 / 66 | 27.10% / 1.230 / 52 | Yes |
| P4_OR30_VWAP | -104.23% / 0.530 / 81 | 35.02% / 1.326 / 91 | 66.98% / 1.452 / 105 | 19.17% / 1.122 / 96 | No |
| P5_NR7_VOLCOMP | 18.11% / 1.116 / 73 | -1.92% / 0.983 / 73 | 70.84% / 1.874 / 50 | -15.88% / 0.882 / 58 | No |
| P6_GAP_FADE | 50.01% / 1.771 / 43 | -20.19% / 0.690 / 32 | -11.54% / 0.847 / 34 | 23.55% / 1.756 / 26 | No |
| P7_OVERNIGHT_DRIFT | 207.03% / 1.610 / 207 | 36.25% / 1.124 / 238 | -104.44% / 0.760 / 249 | 31.35% / 1.087 / 248 | No |

### Daily USD P&L Pearson correlation (flat sessions included)

| Primitive | P1 | P2 | P3 | P4 | P5 | P6 | P7 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | 1.000 | 0.116 | 0.157 | -0.020 | -0.012 | -0.042 | 0.027 |
| P2 | 0.116 | 1.000 | 0.210 | -0.008 | 0.031 | 0.005 | -0.055 |
| P3 | 0.157 | 0.210 | 1.000 | 0.092 | -0.060 | 0.059 | -0.052 |
| P4 | -0.020 | -0.008 | 0.092 | 1.000 | 0.125 | -0.050 | 0.026 |
| P5 | -0.012 | 0.031 | -0.060 | 0.125 | 1.000 | -0.139 | 0.076 |
| P6 | -0.042 | 0.005 | 0.059 | -0.050 | -0.139 | 1.000 | -0.034 |
| P7 | 0.027 | -0.055 | -0.052 | 0.026 | 0.076 | -0.034 | 1.000 |
