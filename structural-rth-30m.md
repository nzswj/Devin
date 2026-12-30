# Wave 4 Track 2: MNQ 30-minute RTH structure

## Reproduce

From the repository root, with Python and this project's dependencies installed:

```sh
data="$HOME/mnq-wave4-track2"
mkdir -p "$data"
gh release download data-mnq-2020-2026 --repo nzswj/Devin \
  -p "mnq_15m_2020_2026.csv.gz" -p "mnq_roll_dates.csv" --dir "$data"
python -m mnq_factory.structural_rth_experiment \
  "$data/mnq_15m_2020_2026.csv.gz" "$data/mnq_roll_dates.csv" \
  --output "$data/results.md"
```

The [recorded results](structural-rth-30m-results.md) use the release's unadjusted
front-month MNQ data from January 2020 through November 26, 2026. Every bar
combines two complete start-stamped 15-minute bars on the America/New_York
clock. The normal session is 09:30–16:00 ET. Scheduled holiday partial
sessions retain complete buckets up to 13:00 ET. Within a session, missing
15-minute bars or symbol changes abort evaluation. The first observed RTH
session on or after each roll is a blackout; position sizing is always one or
zero contracts, so roll and overnight gaps never enter position P&L.

The trend engine has priority when both engines ask for the slot. It enters a
breakout of the previous three intraday bars (two during session warm-up)
buffered by 0.10 ATR, on the matching side of session VWAP. It holds while the
close stays on the breakout side of the trailing range midpoint. The
mean-reversion engine fades a 1.25 ATR stretch from VWAP only after the signal
bar closes in the reversal-side 35% of its range, and exits on a close back at
or through VWAP. ATR is a 14-bar Wilder-style estimate with no overnight gap
in true range and is reset at contract switches. VWAP uses volume-weighted
30-minute typical prices, not trade-level VWAP.

Entries and ordinary signal exits use the next 30-minute open. All surviving
positions are flat by 15:30 ET (12:30 ET on the shortened schedule) rather than
attempting to synthesize a 15:55 price from OHLC. Initial stop distance is 1.25
signal-bar ATR for trend and 1.0 for mean reversion, placed relative to the
actual entry fill. Stage 1 locks 0R at 1R; stage 2 locks 1R at 2R. A 1.5 ATR
trailing stop can tighten at 1R or beyond. A standing stop touched in the bar
fills at the stop rounded adversely to a tick or at the open if gapped past
it, whichever is worse, before the modeled costs. A bar cannot both tighten
and trigger the tighter stop. This avoids the ordinary close-of-bar stop
trigger's next-open bias without assuming a favorable intrabar price path.
The ledger deducts USD 0.62 commission and one tick (USD 0.50) per side; the 2×
stress doubles both on the same fills, as neither engine gates on P&L.

The two primary thresholds were fixed before scoring and evaluated with their
full ±20% Cartesian neighborhood on 2020–2023 only. The center was not selected
from the grid. The exact split starts OOS flat with fresh indicators in 2024,
uses the frozen center once, and combines the two ledgers for the full-window
V1.2 evaluation. The six Python hard gates and twelve metrics are separate from
independent QC reproduction and live eligibility. Neither QC nor paper trading
was performed.

The initial run halted before scoring on an array conversion error. The
first completed IS and OOS simulations then halted in report construction
before printing metrics. The report was regenerated after a reporting-only fix
with the same nine IS configurations and the same frozen OOS strategy. No
parameters or fill rules were changed after OOS execution; only one distinct
OOS configuration was evaluated. Annualized return retention is not meaningful
when the IS annualized return is negative; the OOS metric does not pass.
