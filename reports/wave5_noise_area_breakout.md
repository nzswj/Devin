# Wave 5 Track 1: MNQ Noise-Area Breakout

**V1.2 verdict: 淘汰 (eliminated in the in-sample screen).** All 12
configurations exceeded the 22% maximum-drawdown redline. No configuration
was locked for certification, and 2024–2026 remained untouched.

## Reproduce the in-sample screen

```sh
gh release download data-mnq-2020-2026 --repo nzswj/Devin \
  -p "mnq_5m_2020_2026.csv.gz" -p "mnq_15m_2020_2026.csv.gz" \
  -p "mnq_roll_dates.csv" --dir "$HOME/data/mnq_databento"
python -m pip install -e '.[dev]'
python scripts/run_noise_area_breakout.py --data-dir "$HOME/data/mnq_databento"
python -m pytest -v
```

The IS window was January 1, 2020 through December 31, 2023 (ET). The run
used 282,301 five-minute bars, with trading sessions from January 2, 2020
through December 29, 2023. The 15-minute data and roll CSV cross-checked the
contract transitions; there were no 15-minute trials. All configurations used
one fixed MNQ contract, one entry per day, $0.62 commission and one tick of
slippage per side, and daily P&L normalized by each year's benchmark capital.

| Trial | TF | Exit | k | Lookback | Trades | Ann. Return | Max DD | Ret/DD | PF | Daily Sharpe | 2x PF | Trim PF |
|---:|:---|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 5m | vwap | 0.8 | 14 | 813 | 27.65% | 55.38% | 0.499 | 1.178 | 0.617 | 1.126 | 0.903 |
| 2 | 5m | vwap | 1.0 | 14 | 741 | 18.73% | 43.82% | 0.427 | 1.128 | 0.430 | 1.082 | 0.884 |
| 3 | 5m | vwap | 1.2 | 14 | 643 | 39.60% | 46.66% | 0.849 | 1.286 | 0.932 | 1.234 | 1.031 |
| 4 | 5m | vwap | 1.5 | 14 | 499 | 51.83% | 51.11% | 1.014 | 1.492 | 1.335 | 1.433 | 1.245 |
| 5 | 5m | vwap_band | 0.8 | 14 | 813 | 14.21% | 77.36% | 0.184 | 1.169 | 0.400 | 1.095 | 0.809 |
| 6 | 5m | vwap_band | 1.0 | 14 | 741 | 4.38% | 94.58% | 0.046 | 1.122 | 0.135 | 1.050 | 0.779 |
| 7 | 5m | vwap_band | 1.2 | 14 | 643 | 5.50% | 58.00% | 0.095 | 1.125 | 0.187 | 1.049 | 0.783 |
| 8 | 5m | vwap_band | 1.5 | 14 | 499 | 14.71% | 80.65% | 0.182 | 1.304 | 0.561 | 1.214 | 0.926 |
| 9 | 5m | staged_stop | 0.8 | 14 | 813 | 37.69% | 44.35% | 0.850 | 1.290 | 1.041 | 1.221 | 0.998 |
| 10 | 5m | staged_stop | 1.0 | 14 | 741 | 15.03% | 47.54% | 0.316 | 1.129 | 0.450 | 1.070 | 0.883 |
| 11 | 5m | staged_stop | 1.2 | 14 | 643 | 39.96% | 33.24% | 1.202 | 1.347 | 1.219 | 1.277 | 1.068 |
| 12 | 5m | staged_stop | 1.5 | 14 | 499 | 46.21% | 44.76% | 1.032 | 1.640 | 1.628 | 1.552 | 1.351 |

Trial 11 had the lowest drawdown (33.24%). Trial 12 had the highest profit
factor and daily Sharpe, and the highest return/drawdown among trials with
PF ≥ 1.45. Its drawdown (44.76%) and return/drawdown (1.032) nevertheless
missed the acceptance targets (≤20% and ≥1.30).

Exactly **N = 12** IS configurations were evaluated. The eight proposed
additional trials, the ±20% parameter plateau, the 2024–2026 OOS evaluation,
the full 2020–2026 scorecard and gate evaluation, and DSR were not run.
There is no certified candidate.
