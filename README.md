# MNQ strategy scoring

Score trend/swing strategies on one Micro E-mini Nasdaq-100 futures contract,
with no sizing or compounding. The [baseline scorecard](baseline-scorecard.md)
is the output of:

```sh
python -m pip install -e '.[dev]'
python -m mnq_factory.cli --strategy baseline_donchian --trials 1 --json-out scorecard.json
python -m pytest -v
```

The CLI fetches daily Yahoo Finance continuous-futures OHLCV for 2016–2025 by
default. Before the May 6, 2019 launch it uses NQ prices with MNQ's USD 2/point
multiplier (one-tenth of NQ's USD 20/point); after launch it uses MNQ and fills
missing MNQ sessions from NQ. Prices are quoted in the same index points; they
are **not** divided by ten a second time. The scorecard reports the source of
each bar in aggregate. These are vendor continuous series, not a contract-by-
contract roll simulation: roll discontinuities are not adjusted by the pipeline
and roll fills/costs are not modeled. Proxy volume is NQ volume, not MNQ volume.
Date-keyed CSVs are cached locally by default; use `--no-cache` to refresh without
reading or writing the cache.

For intraday backtests, use `--timeframe 1m`, `5m`, `15m`, `30m`, `60m`, or `4h` and choose
`--provider local` or `--provider databento`. See the
[intraday data guide](mnq_factory/DATA_SOURCES.md) for setup, file formats and
limitations. Future waves use the 1m magnifier: it is automatic with a 1m
source and `5m`, `15m`, or `30m` CLI signal bars. Pre-aggregated exports
and other timeframes remain available for historical comparisons only.

## Plug in a strategy

Subclass `mnq_factory.strategy.Strategy` in any importable module; no changes to
the factory are needed. Supply a name, the default parameter mapping, the primary
parameter names, and a method that returns aligned close-of-bar position targets.
Keep each target causal and do not mutate the bars. For example:

```python
from mnq_factory.strategy import Strategy


class MovingAverage(Strategy):
    name = "moving_average"
    default_params = {"span": 30}
    primary_params = ("span",)

    def generate_signals(self, bars, params):
        mean = bars["close"].rolling(params["span"]).mean()
        return (bars["close"] > mean).astype(int)
```

Save the example as `my_strategy.py`, then run
`python -m mnq_factory.cli --strategy-spec my_strategy:MovingAverage --trials 1`.
Python callers can also use `mnq_factory.scorecard.score` directly. Pass
session-date bars starting at the first trading session of a calendar year so
the initial benchmark B is valid; the CLI requires a January 1 start date.

## Combine intraday engines

Register engines in `mnq_factory.arbiter.SingleSlotArbiter` with `EngineSpec`
and pass their aligned close-of-bar targets to `arbitrate`. Lower priority
numbers win among available engines; registration order breaks equal
priorities. A filled engine keeps the slot until it exits. Direction changes
go flat first, so a loss or an entry cap can block the new trade. Daily caps
are keyed by entry-fill session; group halts use net realized P&L, after both
sides' costs, by exit session.

Pass `backtest(bars, result.signals, config.costs)` the same `ArbiterConfig`
costs used during arbitration. An optional `RollBlackoutCalendar` blocks
entries during selected sessions and can flatten at the first blackout open.
The quarterly helper is a third-Friday calendar rule, not a holiday-adjusted
exchange calendar or a continuous-price adjustment.

Engines can use `mnq_factory.stops.StagedStopManager` after a fill to track
R-based stop locks and an optional ATR runner. Call `on_bar` with the fill
bar and each subsequent completed bar. A tighter stop is first checked on the
next bar. A touch reports a trigger, not a fill price. To model resting orders
instead of emitting a flat target for the next open, pass aligned `stop_price`
and/or `target_price` series to `backtest`. Each price must be known at the
open of its indexed bar; use NaN for no order. Stops fill at the trigger or a
worse opening price, plus adverse slippage, and win over profit targets when both
are touched. Profit targets use the specified price without gap improvement;
their costs use the same commission and slippage debit as ordinary exits.

## Conventions and limits

- Targets execute at the next bar's open (its first observed minute for
  magnified execution). Positions are marked daily, and
  any residual position is liquidated at the last close. The default costs
  (USD 0.62 commission and one 0.25-point tick per side) can be overridden with
  the broker's actual costs; the stress run doubles both inputs.
- The prior year's last raw close × USD 2/point × 20% sets B. Use the first
  raw open for the first year only. No first trading session is omitted. Daily dollar P&L
  divided by that year's B is added without compounding. Annualization divides
  the cumulative normalized return by elapsed calendar years; monthly average
  is 1/12 of that. Sharpe uses 252 sessions/year. Recovery is measured from the
  peak date; an open drawdown is measured through the last session.
- Report all TV and previous Python trials plus the current baseline in
  `--trials`; the scorer adds every additional distinct grid trial run here.
  Use one persistent `TrialLedger` for the waves and carry forward its
  cumulative count; effective trial counts are supplementary to cumulative DSR.
  Without that input gate 7 fails. DSR uses daily skew/excess kurtosis and an
  iid zero-Sharpe null estimate of trial Sharpe dispersion, because the trial
  count alone does not supply observed dispersion. It does not correct for
  serial correlation.
- The grid excludes the baseline, deduplicates rounded integer windows and
  reports the proportion of neighbors at each PF threshold. An isolated point
  has no single-parameter neighbor with PF ≥ 1.30. A 王牌 plateau requires no
  such neighbor below 1.30.
- The default 70/30 chronological holdout runs each segment from flat, with
  both using the original year's B. Failing the IS redlines blocks OOS replay.
  Signals can warm up on earlier bars. The
  pipeline does not tune the baseline parameters, enforce plugin causality,
  or verify whether the caller used the OOS period in earlier tuning.
- QuantConnect status is pending without independent evidence. Pending QC
  allows a Python-only 达标 screening result; a failed QC check vetoes it and
  王牌 requires a pass. Supply independently measured values as fractions via
  `--qc COUNT_DIFF NET_DIFF SAME_DIR`. 王牌 is a backtest classification,
  not live approval: paper performance and account capital remain external.
