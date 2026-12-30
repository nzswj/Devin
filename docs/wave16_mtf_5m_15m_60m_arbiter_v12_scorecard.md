# Wave 16 — multi-timeframe MNQ arbiter, V1.2

Sealed IS: 2020-01-02–2023-12-29. Selection trials: 10. Cumulative M: 357 → 367.
Native 5m PR #36, 15m PR #15 compression breakout only, and 60m PR #41; raw 1m fills, one MNQ, $0.62 commission and one tick of slippage per side. Yearly B uses the repository's annual benchmark.
Global entry cutoff 16:25 ET (exclusive), flat 16:40 ET; roll sessions blacked out. The stop cap limits initial stop distance, not realized gap losses or costs.
Settings: priority; cap; loss limit; opening efficiency/stop, compression/breakout stop, macro lookback/stop/trail. Opening range 15m, opening trail 5× ATR and macro reward 3R are fixed.

## Registered IS trials

| Trial | Settings | annual_return | max_drawdown | return_drawdown | pf | stress_pf | sharpe | dsr | recovery_days | trade_cost_multiple | trade_count | profitable_year_fraction | consecutive_losing_years | trim_pf | Verdict |
|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| Gate | — | ≥22% | ≤18% | ≥1.30 | ≥1.60 | ≥1.35 | ≥1.00 | ≥0.80 | ≤180d | ≥4× | ≥250 | ≥70% | <2 | ≥1.10 | — |
| 01 | 5m > 15m > 60m; 2.00%; 1; 0.64/1.55/0.85/3/18/1.5/2 | 20.17% | 19.7806% | 1.020 | 1.629 | 1.538 | 1.022 | 0.1391 | 488 | 9.30 | 211 | 100.00% | 0 | 1.1617 | Fail: annual_return, max_drawdown, return_drawdown, dsr, recovery_days, trade_count |
| 02 | 60m > 5m > 15m; 2.00%; 1; 0.64/1.55/0.85/3/18/1.5/2 | 21.20% | 18.9005% | 1.121 | 1.660 | 1.567 | 1.065 | 0.1627 | 466 | 9.70 | 211 | 100.00% | 0 | 1.1898 | Fail: annual_return, max_drawdown, return_drawdown, dsr, recovery_days, trade_count |
| 03 | 15m > 5m > 60m; 2.00%; 2; 0.64/1.55/0.85/3/18/1.5/2 | 20.53% | 17.5723% | 1.168 | 1.624 | 1.534 | 1.032 | 0.1457 | 249 | 9.27 | 216 | 100.00% | 0 | 1.1697 | Fail: annual_return, return_drawdown, dsr, recovery_days, trade_count |
| 04 | 5m > 15m > 60m; 1.75%; 1; 0.64/1.55/0.85/3/18/1.5/2 | 17.98% | 18.3288% | 0.981 | 1.835 | 1.724 | 1.034 | 0.1329 | 226 | 11.21 | 159 | 100.00% | 0 | 1.1631 | Fail: annual_return, max_drawdown, return_drawdown, dsr, recovery_days, trade_count |
| 05 | 5m > 15m > 60m; 1.50%; 2; 0.64/1.55/0.85/3/18/1.5/2 | 14.02% | 9.7893% | 1.433 | 2.037 | 1.901 | 0.983 | 0.0922 | 586 | 12.28 | 110 | 75.00% | 1 | 1.1292 | Fail: annual_return, sharpe, dsr, recovery_days, trade_count |
| 06 | 5m > 60m > 15m; 2.00%; 2; 0.64/1.55/0.85/3/18/1.5/2 | 20.75% | 16.6922% | 1.243 | 1.635 | 1.543 | 1.044 | 0.1518 | 246 | 9.36 | 216 | 100.00% | 0 | 1.1771 | Fail: annual_return, return_drawdown, dsr, recovery_days, trade_count |
| 07 | 5m > 15m > 60m; 2.00%; 1; 0.6/1.4/0.85/3/18/1.5/2 | 12.70% | 28.8513% | 0.440 | 1.361 | 1.280 | 0.685 | 0.0371 | 565 | 5.32 | 226 | 75.00% | 1 | 0.9889 | Fail: annual_return, max_drawdown, return_drawdown, pf, stress_pf, sharpe, dsr, recovery_days, trade_count, trim_pf, trim_net_usd |
| 08 | 5m > 15m > 60m; 1.75%; 1; 0.64/1.55/0.9/2.7/18/1.5/2 | 18.38% | 17.7671% | 1.035 | 1.830 | 1.722 | 1.051 | 0.1428 | 238 | 11.30 | 161 | 100.00% | 0 | 1.1754 | Fail: annual_return, return_drawdown, dsr, recovery_days, trade_count |
| 09 | 5m > 15m > 60m; 2.00%; 1; 0.64/1.55/0.85/3/16/1.35/2.2 | 36.32% | 12.1662% | 2.985 | 1.821 | 1.722 | 1.564 | 0.6032 | 213 | 12.12 | 282 | 100.00% | 0 | 1.4351 | Fail: dsr, recovery_days |
| 10 | 60m > 15m > 5m; 1.50%; 2; 0.62/1.55/0.85/2.85/20/1.5/2 | 13.09% | 11.1184% | 1.177 | 1.864 | 1.745 | 0.912 | 0.0696 | 586 | 10.92 | 114 | 75.00% | 1 | 1.0430 | Fail: annual_return, return_drawdown, sharpe, dsr, recovery_days, trade_count, trim_pf |

Best IS trial by return/DD; diagnostic only.

## Trial 09 breakdown — IS only

Settings: 5m > 15m > 60m; 2.00%; 1; 0.64/1.55/0.85/3/16/1.35/2.2.

Net: $7,653.00; 2× cost net: $7,021.32; mean trade: $27.138301.
Trimmed net: $4,056.67; return without best year: 82.054928%.

| Year | B (USD) | Net / B |
|---:|---:|---:|
| 2020 | 3509.20 | 20.803628% |
| 2021 | 5154.00 | 14.495051% |
| 2022 | 6533.40 | 62.922658% |
| 2023 | 4416.30 | 46.756249% |

Full-precision IS metrics:

```json
{
  "annual_return": 0.3631822770930521,
  "max_drawdown": 0.12166191119051073,
  "return_drawdown": 2.985176490646641,
  "pf": 1.82090060675915,
  "sharpe": 1.5644386084342425,
  "recovery_days": 213,
  "underwater_at_end": true,
  "monthly_return": 0.030265189757754343,
  "stress_pf": 1.7220870529905197,
  "stress_net_usd": 7021.321006859409,
  "dsr": 0.6031929554753077,
  "total_trials": 367,
  "round_trip_usd": 2.24,
  "mean_trade_usd": 27.138301442763858,
  "trade_cost_multiple": 12.115313144091006,
  "net_usd": 7653.001006859408,
  "trade_count": 282,
  "years_elapsed": 3.991868416189244,
  "includes_2020_and_2022": true,
  "worst_year_return": 0.14495051463505448,
  "profitable_year_fraction": 1.0,
  "consecutive_losing_years": 0,
  "without_best_year": 0.8205492844803155,
  "annual": [
    {
      "year": 2020,
      "capital_usd": 3509.2000000000003,
      "return": 0.20803627988937576
    },
    {
      "year": 2021,
      "capital_usd": 5154.0,
      "return": 0.14495051463505448
    },
    {
      "year": 2022,
      "capital_usd": 6533.400000000001,
      "return": 0.6292265767671296
    },
    {
      "year": 2023,
      "capital_usd": 4416.3,
      "return": 0.46756248995588523
    }
  ],
  "trimmed": {
    "requested": 6,
    "removed": 6,
    "net_usd": 4056.671211332261,
    "pf": 1.4351396080857999
  }
}
```

### Active-day B-normalized sleeve correlations

Realized arbiter fills; each pair uses days with nonzero P&L in either sleeve. Not standalone returns.
Filled trades: 5m PR #36 = 107, 15m PR #15 = 9, 60m PR #41 = 166.

| Pearson r | 5m PR #36 | 15m PR #15 | 60m PR #41 |
|:---|---:|---:|---:|
| 5m PR #36 | 1.000000 | -0.010258 | -0.023005 |
| 15m PR #15 | -0.010258 | 1.000000 | -0.007103 |
| 60m PR #41 | -0.023005 | -0.007103 | 1.000000 |

| Active days | 5m PR #36 | 15m PR #15 | 60m PR #41 |
|:---|---:|---:|---:|
| 5m PR #36 | 107 | 116 | 261 |
| 15m PR #15 | 116 | 9 | 169 |
| 60m PR #41 | 261 | 169 | 160 |

**淘汰 (Failed V1.2 IS Gate — OOS Sealed)** — 0/10 passed. No OOS, plateau, combined hard-gate, Tradeify 50K, or QuantConnect results were evaluated.
