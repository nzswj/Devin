# Intraday NQ/MNQ history

Daily scoring still defaults to the existing Yahoo path. Intraday runs require
an explicit provider and use the same one-contract scorecard and costs. This
pipeline was tested on fixtures; licensed history has not yet been fetched or
validated end to end.

## Databento

Install `python -m pip install '.[databento]'` and inject the
`DATABENTO_API_KEY` secret into the process environment before running:

```sh
python -m mnq_factory.cli --provider databento --timeframe 60m --trials 1
```

The default run requests `GLBX.MDP3` `ohlcv-1m` from the January 2016 session
boundary through the December 2025 session close. Check
[Databento's cost estimate](https://databento.com/docs/api-historical/basics/metered-pricing)
and permissions before downloading. Raw 1-minute Parquet files are cached
by requested date range in `.cache` and reused at all three timeframes. Cache hits
do not require a key; `--no-cache` skips cache reads and writes. Keep licensed
files out of Git and follow the provider's data terms.

The provider requests Databento's volume-ranked continuous symbols
`NQ.v.0` before the May 6, 2019 trading session and `MNQ.v.0` thereafter.
They map to dated contracts and are **not back-adjusted**. The source switch
uses the Sunday evening open of the first MNQ session. Both are quoted in index
points; NQ proxy P&L uses the MNQ multiplier of $2/point (one-tenth of NQ's
multiplier), not a division of the price. NQ proxy volume is not MNQ volume.

Instrument IDs remain in the raw cache. The report counts instrument changes,
including any NQ-to-MNQ transition, and warns in Markdown when detected. Raw
roll gaps remain in OHLCV and P&L, and roll fills and costs are not simulated.
**Raw continuous-contract output is for screening only.** Validate the history
and roll treatment before using a score for acceptance. For research that needs
to remove roll gaps, prepare a vetted series outside the scorer and feed it
through the local provider; do not substitute an adjusted price level for the
actual first-session close when determining yearly B.

## Local CSV, compressed CSV or Parquet

Install `python -m pip install '.[intraday]'` (Parquet uses PyArrow).
Export one continuous NQ/MNQ series in index points from your licensed source,
such as a FinzData CSV export. If using dated-contract data, select a single
contract per timestamp and resolve and document the roll rule before import.
The loader expects case-insensitive column names: a bar-start `timestamp`,
`datetime`, `ts_event`, `ts`, or `date` and `time` pair (also supports a
Parquet datetime index), plus `open,high,low,close,volume`. An optional
`source` column supplies report labels. Timestamps may use UTC or ET
offsets; naive timestamps default to New York time, matching FinzData's
documented intraday timestamps. For naive UTC specify `--data-timezone UTC`.

```csv
datetime,open,high,low,close,volume
2016-01-03 18:00:00,4550.00,4551.00,4549.75,4550.25,137
```

```sh
python -m mnq_factory.cli --provider local --data-file /path/to/history.csv --timeframe 15m --trials 1
```

`compression_breakout_vwap_pullback_15m` requires native 15m bars with a
dated contract `symbol` and `--roll-dates /path/to/roll_dates.csv` (ISO dates
in the `ts` column). Supply a predeclared roll schedule; weekend dates map
to Monday, and both the roll session and preceding weekday are blacked out.
Indicators restart at each symbol switch. The ordinary CLI runs its grid on
the supplied sample, so do not point it at an untouched holdout.

The input interval defaults to one minute. Pass `--data-timeframe 15m`,
`60m` or `4h` for pre-aggregated data. The declared input interval must
divide the requested interval, and timestamps must align to the 18:00 ET
session grid. The loader never upsamples, fills gaps, or assumes exported
adjustments are correct. The protocol in `intraday.py` accepts a provider's
start-stamped OHLCV and input interval/timezone; add its factory to
`INTRADAY_PROVIDERS` to expose it in the CLI without changing scoring.

## Trading sessions and scoring

- Evening bars (18:00 ET onwards) belong to the next trading date. The
  loader filters 17:00–17:59 ET and weekend session dates and handles DST
  via `America/New_York`. A session is selected by its trading date, not the
  timestamp's UTC date. Holidays, early closes, halts and missing periods are
  represented only by the source's observed bars.
- Each interval is anchored at 18:00 ET and cannot cross sessions. OHLC is
  first open, highest high, lowest low, last close; volume is summed. A
  normal 4h session ends with a shorter 14:00–17:00 ET bucket. Empty buckets
  are omitted, so fills use the next **available** bar.
- Decisions are made at bar close and execute on the next bar's open. P&L is
  summed by session before applying yearly B, computing drawdown/recovery,
  or calculating daily Sharpe and DSR. B is the first observed session's
  final close of the year × $2/point × 20%; Yahoo's daily quote/settlement
  may differ from the last intraday trade. The holdout splits on whole sessions.
  Do not treat a partial first year or a clipped first session as a valid
  annual benchmark: confirm the input covers the year's first session and close.

## Why Syncster is not a provider

The public Hugging Face Syncster NQ 1m file (SHA-256
`35071bdad8b4abefabdf2543543d56b39c54dd56ee0ae7251ffed73107fb1681`)
covered May 2016 through 2025. A comparison to Yahoo `NQ=F` matched 2,412
dates (close correlation 0.99996; median absolute difference 0.068%, p95
0.678%). It nevertheless had 54 within-session gaps over an hour, including
scheduled halts and unscheduled holes, no Feb 28, 2020 session, and only 60
minutes for the March 2 session. Fourteen consecutive-minute jumps of
0.60%–1.37% clustered at midnight UTC in quarterly roll windows, with no
instrument IDs or roll map to reconcile them. The 2016–2025 OHLC values were
on the quarter-point grid to within floating-point tolerance. Matching daily
levels was not sufficient to trust the unlabelled intraday discontinuities.
