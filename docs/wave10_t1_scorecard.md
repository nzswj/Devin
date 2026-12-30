# Wave 10 Track 1 — V1.2 IS scorecard: **淘汰**

The 18 registered 2020–2023 IS configurations all failed the V1.2 IS gate. The
best selectable center was trial 1. **2024–2026 OOS was not evaluated.** No
full-period acceptance or independent QuantConnect reproduction is claimed.

## Protocol

- Base: PR #33's unified 1m magnifier at `fe7968c`. Sample: Jan 2, 2020 to
  Dec 29, 2023; 1,410,556 raw 1m bars over 1,034 Globex sessions. The 5m
  indicator bars were reconstructed from the same release 1m bars used for fills.
- Opening: normalized RTH gap and signed body efficiency. Midday: prior
  volatility compression breakout or a VWAP pullback with a prior vol-band
  filter. Afternoon: morning displacement, VWAP trend, and a local breakout.
  The three windows govern entries; any open position is flattened at 15:55 ET
  unless stopped earlier. The 15:55 minute exists on all 984 eligible RTH
  sessions. All 16 observed roll sessions were on the release blackout calendar;
  scheduled early-close sessions were also blocked.
- Indicators use roll-back-adjusted prices; fills, stop levels and yearly B
  use raw prices. There is one contract at most, with staged stops and a shared
  daily halt driven by actual 1m net losing fills. Costs are $0.62 commission
  and one tick per side; stress doubles both.
- Prior cumulative M = 225 (PR #33). Two selectable centers, each with eight
  predeclared ±20% neighbors on quality and initial ATR stop, give N_wave = 18
  and cumulative M = 243. Baseline and doubled-cost runs for each parameter
  set count as one trial. Neighbors were measured on IS only, never promoted to
  the center or evaluated on OOS.

## Verified IS gate — trial 1

| Metric | IS result | V1.2 redline | IS decision |
|---|---:|---:|---|
| Annualized net return, simple | 31.1016540065% | <18% | Meets 22% target |
| Max drawdown / B | 29.3569963572% | >22% | Redline; exceeds 20% target |
| Return / drawdown | 1.0594290243 | <1.0 | Below 1.30 target |
| Profit factor | 1.1630271983 | <1.45 | Redline; below 1.60 target |
| Daily-equity Sharpe | 0.9991480473 | <0.80 | Above redline |
| Deflated Sharpe, M=243 | 0.1925331588 | <0.50 | Redline |
| Longest recovery | 304 calendar days | >300 days | Redline; exceeds 180-day target |
| Net expectancy / actual round-trip cost | 2.0710182736× | <3× | Redline |
| Sample | 1,215 trades; 3.9918684162 years | <200 trades or <3 years | Above IS redline |
| Annual stability | 4/4 profitable; 0 consecutive losses; 80.1603975039% without best year | 2 consecutive losses or reliant on one year | Above redline |

Trial 1 also failed the IS diagnostics for doubled costs (PF 1.0667298920;
net +$2,381.283333) and winner trimming (25 removed; PF 0.8963374570; net
−$3,584.016667). None of its eight neighbors reached PF 1.30. These checks do
not substitute for the full-period Python hard gates, which were not reached.

| Year | Pre-known B (USD) | Net return / B |
|---|---:|---:|
| 2020 | 3,509.20 | 43.9933128158% |
| 2021 | 5,154.00 | 27.4177337990% |
| 2022 | 6,533.40 | 16.5455454536% |
| 2023 | 4,416.30 | 36.1971182513% |

The first available RAW session open seeds 2020 B; the prior year's final
Globex close seeds each subsequent year.

## All IS trials

| Trial | Center (* selectable) | Quality | ATR stop | Loss cap | Trades | Ann | DD | R/DD | PF | 2× PF | Sharpe | DSR | Recovery d |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1* | 1 | 2 | 1 | 1215 | 31.1017% | 29.3570% | 1.0594 | 1.1630 | 1.0667 | 0.9991 | 0.192533 | 304 |
| 2 | 1 | 0.8 | 1.6 | 1 | 1264 | 30.3545% | 27.1566% | 1.1178 | 1.1603 | 1.0546 | 0.9333 | 0.150853 | 270 |
| 3 | 1 | 0.8 | 2 | 1 | 1272 | 34.8332% | 24.5905% | 1.4165 | 1.1816 | 1.0723 | 1.0431 | 0.214079 | 268 |
| 4 | 1 | 0.8 | 2.4 | 1 | 1276 | 38.3148% | 24.6018% | 1.5574 | 1.2012 | 1.0804 | 1.1397 | 0.280876 | 268 |
| 5 | 1 | 1 | 1.6 | 1 | 1210 | 28.1411% | 25.1962% | 1.1169 | 1.1527 | 1.0580 | 0.9295 | 0.154247 | 301 |
| 6 | 1 | 1 | 2.4 | 1 | 1217 | 34.2654% | 24.7789% | 1.3828 | 1.1818 | 1.0729 | 1.0920 | 0.251588 | 304 |
| 7 | 1 | 1.2 | 1.6 | 1 | 1063 | 15.5044% | 44.0141% | 0.3523 | 1.0975 | 1.0203 | 0.5613 | 0.038176 | 469 |
| 8 | 1 | 1.2 | 2 | 1 | 1066 | 19.3505% | 39.0866% | 0.4951 | 1.1247 | 1.0565 | 0.6804 | 0.062924 | 400 |
| 9 | 1 | 1.2 | 2.4 | 1 | 1066 | 21.9114% | 36.1229% | 0.6066 | 1.1397 | 1.0645 | 0.7668 | 0.087975 | 378 |
| 10 | 2* | 1.1 | 3 | 2 | 1442 | 29.2845% | 43.0707% | 0.6799 | 1.1436 | 1.0607 | 0.8910 | 0.141042 | 372 |
| 11 | 2 | 0.88 | 2.4 | 2 | 1670 | 44.1050% | 32.1441% | 1.3721 | 1.1703 | 1.0680 | 1.1854 | 0.321601 | 314 |
| 12 | 2 | 0.88 | 3 | 2 | 1669 | 45.6723% | 33.8062% | 1.3510 | 1.1804 | 1.0758 | 1.2253 | 0.353298 | 314 |
| 13 | 2 | 0.88 | 3.6 | 2 | 1668 | 46.5429% | 31.9016% | 1.4590 | 1.1848 | 1.0773 | 1.2483 | 0.372035 | 314 |
| 14 | 2 | 1.1 | 2.4 | 2 | 1442 | 27.1859% | 43.9370% | 0.6187 | 1.1292 | 1.0463 | 0.8283 | 0.114014 | 424 |
| 15 | 2 | 1.1 | 3.6 | 2 | 1441 | 30.7062% | 41.6834% | 0.7367 | 1.1513 | 1.0647 | 0.9332 | 0.161630 | 365 |
| 16 | 2 | 1.32 | 2.4 | 2 | 1059 | 39.4031% | 29.0509% | 1.3563 | 1.2548 | 1.1662 | 1.3063 | 0.420350 | 414 |
| 17 | 2 | 1.32 | 3 | 2 | 1059 | 43.1093% | 24.9582% | 1.7273 | 1.2854 | 1.1921 | 1.4234 | 0.523356 | 243 |
| 18 | 2 | 1.32 | 3.6 | 2 | 1058 | 43.9838% | 23.2411% | 1.8925 | 1.2926 | 1.1943 | 1.4512 | 0.548044 | 240 |

## Reproduce

```sh
gh release download data-mnq-2020-2026 --repo nzswj/Devin --dir "$DATA" \
  -p mnq_1m_2020_2026.csv.gz -p mnq_5m_2020_2026.csv.gz -p mnq_roll_dates.csv
python -m scripts.wave10_t1 select "$DATA" "$WORK" --trial-ledger "$SHARED_LEDGER"
python -m pytest -q
```

Selection writes `is-trials.jsonl` (unrounded metrics), `locked-winner.json`, and
`is-report.md` under `$WORK`. The same shared ledger refuses a repeat Track 1
selection, and the failed IS decision does not authorize a holdout.
