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

For intraday backtests, use `--timeframe 15m`, `60m`, or `4h` and choose
`--provider local` or `--provider databento`. See the
[intraday data guide](mnq_factory/DATA_SOURCES.md) for setup, file formats and
limitations on using raw continuous-contract scores for acceptance.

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
next bar. A touch reports a stop trigger, not a fill price; in the factory,
emit a flat target for the next open.

### Track 3: RTH dual-regime research

Append missing final trials 29–30 to the existing Track 3 IS ledger
on the Databento release:

```sh
python -m mnq_factory.dual_regime_research \
  --bars /home/ubuntu/data/mnq/mnq_5m_2020_2026.csv.gz \
  --rolls /home/ubuntu/data/mnq/mnq_roll_dates.csv \
  --ledger /home/ubuntu/data/mnq/track3-is.jsonl
```

Research is limited to 2020–2023; the runner does not compute a holdout,
plateau verdict, or V1.2 certification. It emits the exact parameters, V1.2
yearly-B returns (including individual years), worst daily-equity drawdown
dates, and after-cost P&L by the engine that owned each fill. A completed
opening range at or above the daily-ATR-normalized width threshold is
breakout-only; below it, only mean reversion can enter. Both engines skip
setups when the initial stop distance exceeds the configured fraction of
the signal-close benchmark proxy. This gate does not cap realized losses
when prices gap or an exit fills beyond the stop.
The final two trials inherit Trial 25's settings and costs, changing only
the entry risk cap to 3.5% and 4.0%. The runner doubles commission and
slippage for stress and stops at the 30-trial cap. Additional distinct
plateau combinations also count toward the registered V1.2 trial total.

To evaluate the frozen Trial 29 once, use a new report path:

```sh
python -m mnq_factory.dual_regime_certification \
  --bars /home/ubuntu/data/mnq/mnq_5m_2020_2026.csv.gz \
  --rolls /home/ubuntu/data/mnq/mnq_roll_dates.csv \
  --ledger /home/ubuntu/data/mnq/track3-is.jsonl \
  --report /home/ubuntu/data/mnq/track3-trial29-certification.json
```

The report checkpoints the freeze and IS plateau before the holdout is
opened. A plateau veto leaves OOS untouched. The final scorecard reuses
the one holdout run and registers all distinct trials; the 30-trial DSR
is shown only as a sensitivity check. QuantConnect remains independent.

The replay uses weekday 09:30–15:55 ET bar starts and treats the last
available RTH bar as a scheduled exit open: the preceding bar always
requests flat, even on a shortened session or a missing late bar. Live
use would require a known exchange schedule and a separate missing-feed
fallback, not inference from future bars. Explicit vendor roll dates and
the next weekday for weekend dates are blacked out.

## Conventions and limits

- Targets execute at the next session's open. Positions are marked daily, and
  any residual position is liquidated at the last close. The default costs
  (USD 0.62 commission and one 0.25-point tick per side) can be overridden with
  the broker's actual costs; the stress run doubles both inputs.
- The year’s first session close × USD 2/point × 20% sets B. Daily dollar P&L
  divided by that year's B is added without compounding. Annualization divides
  the cumulative normalized return by elapsed calendar years; monthly average
  is 1/12 of that. Sharpe uses 252 sessions/year. Recovery is measured from the
  peak date; an open drawdown is measured through the last session.
- Report all TV and previous Python trials plus the current baseline in
  `--trials`; the scorer adds every additional distinct grid trial run here.
  Without that input gate 7 fails. DSR uses daily skew/excess kurtosis and an
  iid zero-Sharpe null estimate of trial Sharpe dispersion, because the trial
  count alone does not supply observed dispersion. It does not correct for
  serial correlation.
- The grid excludes the baseline, deduplicates rounded integer windows and
  reports the proportion of neighbors at each PF threshold. An isolated point
  has no single-parameter neighbor with PF ≥ 1.30. A 王牌 plateau requires no
  such neighbor below 1.30.
- The default 70/30 chronological holdout runs each segment from flat, with
  both using the original year's B. Signals can warm up on earlier bars. The
  pipeline does not tune the baseline parameters, enforce plugin causality,
  or verify whether the caller used the OOS period in earlier tuning.
- QuantConnect status is pending without independent evidence. Pending QC
  allows a Python-only 达标 screening result; a failed QC check vetoes it and
  王牌 requires a pass. Supply independently measured values as fractions via
  `--qc COUNT_DIFF NET_DIFF SAME_DIR`. 王牌 is a backtest classification,
  not live approval: paper performance and account capital remain external.
