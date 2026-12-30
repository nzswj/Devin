from datetime import date, timedelta
from gzip import open as gzip_open
from io import StringIO
from pathlib import Path

import pandas as pd

from .arbiter import RollBlackoutCalendar
from .data import validate_bars
from .intraday import EXCHANGE_TZ, OHLCV


def _read_through(path: Path, cutoff: str) -> pd.DataFrame:
    opener = gzip_open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as source:
        header = next(source, "")
        if not header.startswith("ts,"):
            raise ValueError(f"{path.name} must start with the ts column")
        # The release is chronological; don't parse a holdout row's market data.
        lines = [header]
        for line in source:
            if line.partition(",")[0] >= cutoff:
                break
            lines.append(line)
    return pd.read_csv(StringIO("".join(lines)))


def load_databento_rth(
    directory: Path | str, start: date, end: date,
) -> tuple[pd.DataFrame, RollBlackoutCalendar]:
    """Load inclusive ET session dates from the sorted Databento MNQ release."""
    if start > end:
        raise ValueError("start must not follow end")
    directory = Path(directory)
    next_day = end + timedelta(days=1)
    utc_cutoff = (pd.Timestamp(end) + pd.Timedelta(hours=16)).tz_localize(EXCHANGE_TZ).tz_convert("UTC")
    raw = _read_through(directory / "mnq_5m_2020_2026.csv.gz", str(utc_cutoff))
    declared = _read_through(directory / "mnq_roll_dates.csv", next_day.isoformat())
    if not {*OHLCV, "symbol"}.issubset(raw) or "symbol" not in declared:
        raise ValueError("the release must provide OHLCV and contract symbols")

    utc = pd.DatetimeIndex(pd.to_datetime(raw["ts"], utc=True))
    if utc.hasnans or not utc.is_unique or not utc.is_monotonic_increasing or not utc.equals(utc.floor("5min")):
        raise ValueError("expected unique ascending 5m bar-start timestamps")
    ts = utc.tz_convert(EXCHANGE_TZ)
    days = ts.tz_localize(None).normalize()
    minute = ts.hour * 60 + ts.minute
    rth = (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end)) & (days.dayofweek < 5)
    rth &= (minute >= 570) & (minute < 960)
    bars = raw.loc[rth, [*OHLCV, "symbol"]].set_axis(ts[rth].rename("timestamp"))
    bars["session"] = days[rth]
    if bars["symbol"].isna().any() or (bars["symbol"].str.strip() == "").any():
        raise ValueError("contract symbols must not be missing")
    validate_bars(bars)
    volume = pd.to_numeric(bars["volume"])
    if not (volume.ge(0) & volume.lt(float("inf"))).all():
        raise ValueError("volume must be finite and nonnegative")
    bars["volume"] = volume

    changed = bars["symbol"].ne(bars["symbol"].shift())
    changed.iloc[0] = False
    roll_dates = pd.to_datetime(declared["ts"], format="%Y-%m-%d")
    blackouts = RollBlackoutCalendar([*roll_dates, *bars.loc[changed, "session"]])
    bars.attrs.update(timeframe="5m", instrument_switches=int(changed.sum()))
    return bars, blackouts
