# Wave 18 — clean-sheet G + I + N MNQ arbiter, V1.2

Sealed IS: 2020-01-02–2023-12-29. N_wave = 8; cumulative M = 379 → 387.
Back-adjusted 5m signals; unified raw 1m magnifier; fixed one MNQ; $0.62 commission plus one tick per side.
Annual B normalizes returns, drawdown and daily Sharpe. The 2% B cap limits initial stop distance, not gap losses.
One shared loss halt; no new entries at or after 14:30 ET; 16:40 ET flat deadline.
The five-year sample and OOS retention requirements cannot be established on four-year IS, so neither is credited at selection.

## Registered IS trials

| Trial | Settings vs T01 | Ann | DD | R/DD | PF | 2× PF | Sharpe | DSR | Recovery d | Avg net/cost | Trades | Winning years | Trim PF | Trim USD | IS gate |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Gate | — | ≥22.0000% | ≤20.0000% | ≥1.3000 | ≥1.6000 | ≥1.3500 | ≥1.0000 | ≥0.800000 | ≤180 | ≥4.0000 | ≥250 | ≥70.00% | ≥1.10 | >0 | — |
| T01 | Base | 20.2664% | 37.8660% | 0.5352 | 1.1675 | 1.0820 | 0.6787 | 0.045050 | 374 | 2.0734 | 1052 | 75.00% | 0.8714 | -3751.97 | return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, annual_return, stress_pf, trim |
| T02 | g_stop_atr=1.1, i_stop_atr=1.1, n_stop_atr=1.1 | -2.3190% | 35.8936% | -0.0646 | 0.9998 | 0.9117 | -0.0967 | 0.000832 | 830 | -0.0020 | 1077 | 50.00% | 0.7215 | -7121.39 | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, annual_stability, stress_pf, profitable_year_fraction, stress_net_usd, trim |
| T03 | g_stop_atr=1.65, i_stop_atr=1.65, n_stop_atr=1.65 | 10.6780% | 44.2622% | 0.2412 | 1.0870 | 1.0169 | 0.3605 | 0.010739 | 306 | 1.2553 | 988 | 75.00% | 0.8531 | -4693.57 | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, stress_pf, trim |
| T04 | trail_atr_mult=1.5 | 17.4494% | 28.5760% | 0.6106 | 1.1357 | 1.0517 | 0.6135 | 0.034573 | 409 | 1.6748 | 1056 | 75.00% | 0.8888 | -3247.33 | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, stress_pf, trim |
| T05 | priority=('engine_i', 'engine_n', 'engine_g') | 20.2664% | 37.8660% | 0.5352 | 1.1675 | 1.0820 | 0.6787 | 0.045050 | 374 | 2.0734 | 1052 | 75.00% | 0.8714 | -3751.97 | return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, annual_return, stress_pf, trim |
| T06 | g_drive_atr=1.45, g_eff_min=0.7 | 22.0826% | 29.3798% | 0.7516 | 1.1627 | 1.0814 | 0.7440 | 0.060014 | 350 | 2.1157 | 1019 | 75.00% | 0.8886 | -3307.27 | return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, stress_pf, trim |
| T07 | i_nr_ratio=0.48, i_exp_mult=1.35 | 23.7333% | 36.7330% | 0.6461 | 1.2027 | 1.1134 | 0.8061 | 0.075497 | 211 | 2.4530 | 1038 | 75.00% | 0.9049 | -2676.23 | return_drawdown, pf, trade_cost_multiple, dsr, max_drawdown, stress_pf, sharpe, recovery_days, trim |
| T08 | n_trend_atr=0.75, n_pb_atr=0.4 | 12.8532% | 25.5461% | 0.5031 | 1.1026 | 1.0204 | 0.4457 | 0.015591 | 567 | 1.2670 | 1034 | 75.00% | 0.8170 | -5233.42 | annual_return, return_drawdown, pf, sharpe, trade_cost_multiple, dsr, max_drawdown, recovery_days, stress_pf, trim |

## T06 — highest return/DD (diagnostic only)

0/8 passed measurable pre-plateau IS bars and veto checks.

Full-precision settings and metrics:

```json
{
  "parameters": {
    "priority": [
      "engine_g",
      "engine_i",
      "engine_n"
    ],
    "max_stop_pct_of_B": 0.02,
    "g_gap_min": 0.2,
    "g_drive_atr": 1.45,
    "g_eff_min": 0.7,
    "g_stop_atr": 1.35,
    "i_nr_ratio": 0.55,
    "i_exp_mult": 1.2,
    "i_stop_atr": 1.35,
    "n_trend_atr": 0.55,
    "n_pb_atr": 0.3,
    "n_stop_atr": 1.35,
    "trail_atr_mult": 2.0
  },
  "metrics": {
    "annual_return": 0.22082554888495298,
    "max_drawdown": 0.29379844711743597,
    "return_drawdown": 0.7516225870202965,
    "pf": 1.1627395629861317,
    "sharpe": 0.744000608500328,
    "recovery_days": 350,
    "underwater_at_end": true,
    "monthly_return": 0.018402129073746082,
    "stress_pf": 1.0813770509510234,
    "stress_net_usd": 2546.734464277369,
    "dsr": 0.06001367814839335,
    "total_trials": 387,
    "round_trip_usd": 2.24,
    "mean_trade_usd": 4.739248738250608,
    "trade_cost_multiple": 2.1157360438618786,
    "net_usd": 4829.294464277369,
    "trade_count": 1019,
    "years_elapsed": 3.991868416189244,
    "includes_2020_and_2022": true,
    "worst_year_return": -0.11333839814376824,
    "profitable_year_fraction": 0.75,
    "consecutive_losing_years": 1,
    "without_best_year": 0.4543272745596253,
    "annual": [
      {
        "year": 2020,
        "capital_usd": 3509.2000000000003,
        "return": 0.2351963881771632
      },
      {
        "year": 2021,
        "capital_usd": 5154.0,
        "return": 0.3324692845262303
      },
      {
        "year": 2022,
        "capital_usd": 6533.400000000001,
        "return": 0.42717925952187263
      },
      {
        "year": 2023,
        "capital_usd": 4416.3,
        "return": -0.11333839814376824
      }
    ],
    "trimmed": {
      "requested": 21,
      "removed": 21,
      "net_usd": -3307.2670299781594,
      "pf": 0.888550347236359
    }
  },
  "redlines": [
    "return_drawdown",
    "pf",
    "sharpe",
    "trade_cost_multiple",
    "dsr",
    "max_drawdown",
    "recovery_days"
  ],
  "is_gate_failures": [
    "return_drawdown",
    "pf",
    "sharpe",
    "trade_cost_multiple",
    "dsr",
    "max_drawdown",
    "recovery_days",
    "stress_pf",
    "trim"
  ]
}
```

**淘汰 — V1.2 IS gate failed. OOS remained sealed.**
No plateau, OOS, combined veto, correlation, Tradeify 50K, or QC evaluation was run.
