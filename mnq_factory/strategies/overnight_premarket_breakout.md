# Overnight / pre-market MNQ — locked Trial 20

This research strategy buys the first close below the completed 18:00–01:45 ET
Asian range low. One trade may fill per Globex session, from 02:00 through
08:30 ET. The stop distance is 3.5 times the mean of the preceding 14
15-minute true ranges, anchored to the actual next-open fill. A stop touch
becomes a flat target for the next open. Otherwise the 09:00–09:15 bar issues
the target to flatten at the 09:15 ET open.

Reproduce the locked evaluation with the two Databento release assets:

```sh
python -m mnq_factory.overnight_evaluation \
  /path/to/mnq_15m_2020_2026.csv.gz /path/to/mnq_roll_dates.csv
```

The runner uses 2020–2023 for the ±20% sensitivity grid and the locked
parameters for the 2024–2026 holdout; none of the grid variants runs on OOS.
The zero entry buffer has no distinct multiplicative neighbors. The 25
registered selection trials are fixed; the sensitivity checks cannot change
the selected parameters. A matched roll blackout is keyed to the Globex date
of the actual symbol change, not the UTC date written in the roll CSV. The
loader flags sessions with missing execution bars before scoring; they
contribute to the daily benchmark and equity series but do not trade.
This retrospective coverage check is not a live trading or fill guarantee.
