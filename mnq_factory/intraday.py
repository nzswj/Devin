from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

import numpy as np
import pandas as pd

from .data import MNQ_LAUNCH, OHLC, contract_switches, validate_bars


EXCHANGE_TZ = "America/New_York"
MINUTES = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60, "4h": 240}
INTRADAY_TIMEFRAMES = tuple(MINUTES)
OHLCV = [*OHLC, "volume"]


def back_adjust_bars(bars: pd.DataFrame) -> pd.DataFrame:
    """Close each contract gap by shifting earlier OHLC to the latest contract's basis."""
    adjusted = bars.copy()
    switches = contract_switches(bars)
    if switches is not None and switches.any():
        gaps = (bars["open"] - bars["close"].shift()).where(switches, 0.0)
        offsets = gaps.shift(-1, fill_value=0.0).iloc[::-1].cumsum().iloc[::-1]
        adjusted[OHLC] = bars[OHLC].add(offsets, axis=0)
    return adjusted


def dual_price_bars(bars: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    return back_adjust_bars(bars), bars


class IntradayProvider(Protocol):
    timeframe: str
    timezone: str

    def load(self, start: date, end: date) -> pd.DataFrame:
        """Return start-stamped OHLCV with a timestamp column or datetime index."""


def _read_parquet(path: Path) -> pd.DataFrame:
    try:
        return pd.read_parquet(path, engine="pyarrow")
    except ImportError:
        raise ValueError("Parquet requires pyarrow; install mnq-factory[intraday]") from None


@dataclass(frozen=True)
class LocalFileProvider:
    path: Path
    timeframe: str = "1m"
    timezone: str = EXCHANGE_TZ

    def load(self, start: date, end: date) -> pd.DataFrame:
        if self.path.name.lower().endswith((".csv", ".csv.gz")):
            data = pd.read_csv(self.path)
        elif self.path.suffix.lower() in {".parquet", ".pq"}:
            data = _read_parquet(self.path)
        else:
            raise ValueError("local history must be a CSV, gzipped CSV or Parquet file")
        if not any(str(c).strip().lower() == "source" for c in data):
            data["source"] = "local OHLCV"
        return data


def _cme_time(day: date, hours: int) -> pd.Timestamp:
    return (pd.Timestamp(day) + pd.Timedelta(hours=hours)).tz_localize(EXCHANGE_TZ).tz_convert("UTC")


def _databento_client():
    key = os.environ.get("DATABENTO_API_KEY")
    if not key:
        raise ValueError("set DATABENTO_API_KEY to fetch Databento history")
    try:
        from databento import Historical
    except ImportError:
        raise ValueError("Databento requires mnq-factory[databento]") from None
    try:
        return Historical(key)
    except Exception:
        raise RuntimeError("could not initialize Databento; check DATABENTO_API_KEY") from None


@dataclass(frozen=True)
class DatabentoProvider:
    cache_dir: Path | None = None
    timeframe = "1m"
    timezone = "UTC"

    def load(self, start: date, end: date) -> pd.DataFrame:
        path = (self.cache_dir / f"databento-glbx-v0-1m-{start}-{end}.parquet"
                if self.cache_dir is not None else None)
        if path is not None and path.exists():
            return _read_parquet(path)
        client = _databento_client()
        first, last = _cme_time(start, -6), _cme_time(end, 17)
        cutoff = _cme_time(MNQ_LAUNCH.date(), -6)
        frames = []
        for symbol, left, right in (
            ("NQ.v.0", first, min(last, cutoff)),
            ("MNQ.v.0", max(first, cutoff), last),
        ):
            if left >= right:
                continue
            try:
                frame = client.timeseries.get_range(
                    dataset="GLBX.MDP3", schema="ohlcv-1m", stype_in="continuous",
                    symbols=[symbol], start=left, end=right,
                ).to_df()
            except Exception:
                raise RuntimeError(f"Databento GLBX.MDP3 download failed for {symbol}; "
                                   "check credentials, entitlements and requested dates") from None
            if frame.empty:
                raise ValueError(f"Databento returned no 1m bars for {symbol}")
            if "instrument_id" not in frame or frame["instrument_id"].isna().any():
                raise ValueError(f"Databento 1m bars for {symbol} lack instrument IDs")
            frames.append(frame.assign(source=f"Databento {symbol}").reset_index())
        raw = pd.concat(frames, ignore_index=True)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, suffix=".parquet", delete=False) as handle:
                temporary = Path(handle.name)
            try:
                raw.to_parquet(temporary, engine="pyarrow", index=False)
                temporary.replace(path)
            except ImportError:
                raise ValueError("Databento caching requires pyarrow; install mnq-factory[databento]") from None
            finally:
                temporary.unlink(missing_ok=True)
        return raw


@dataclass(frozen=True)
class ProviderOptions:
    cache_dir: Path | None = None
    data_file: Path | None = None
    data_timeframe: str | None = None
    data_timezone: str | None = None

    @property
    def has_file_options(self) -> bool:
        return any(value is not None for value in (self.data_file, self.data_timeframe, self.data_timezone))


def _databento_provider(options: ProviderOptions) -> IntradayProvider:
    if options.has_file_options:
        raise ValueError("file options require --provider local")
    return DatabentoProvider(options.cache_dir)


def _local_provider(options: ProviderOptions) -> IntradayProvider:
    if options.data_file is None:
        raise ValueError("--provider local requires --data-file")
    return LocalFileProvider(options.data_file, options.data_timeframe or "1m",
                             options.data_timezone or EXCHANGE_TZ)


INTRADAY_PROVIDERS: dict[str, Callable[[ProviderOptions], IntradayProvider]] = {
    "databento": _databento_provider,
    "local": _local_provider,
}


def _timestamps(values, timezone: str) -> pd.DatetimeIndex:
    if pd.api.types.is_numeric_dtype(values):
        raise ValueError("use ISO timestamps, not numeric epoch timestamps")
    try:
        if pd.api.types.is_datetime64_any_dtype(values):
            idx = pd.DatetimeIndex(values)
        else:
            strings = pd.Series(values, dtype="string").str.strip()
            aware = strings.str.contains(
                r"[T ]\d{2}(?::?\d{2}(?::?\d{2}(?:[.,]\d+)?)?)?\s*(?:Z|[+-]\d{2}(?::?\d{2})?)$",
                case=False, na=False,
            )
            if aware.any() and not aware.all():
                raise ValueError("timestamps cannot mix offset-aware and naive values")
            idx = pd.DatetimeIndex(pd.to_datetime(strings, format="mixed", utc=bool(aware.all())))
        return idx.tz_localize(timezone).tz_convert("UTC") if idx.tz is None else idx.tz_convert("UTC")
    except Exception as exc:
        raise ValueError("invalid timestamps; provide ISO bar starts with UTC/ET offsets "
                         "or specify the timezone of naive values") from exc


def _normalize(raw: pd.DataFrame, timezone: str) -> pd.DataFrame:
    bars = raw.rename(columns=lambda c: str(c).strip().lower())
    if not bars.columns.is_unique:
        raise ValueError("intraday columns must be unique")
    timestamp = next((c for c in ("timestamp", "ts_event", "datetime", "ts") if c in bars), None)
    if timestamp is not None:
        index = bars[timestamp]
    elif {"date", "time"}.issubset(bars.columns):
        index = bars["date"].astype(str) + " " + bars["time"].astype(str)
    elif isinstance(bars.index, pd.DatetimeIndex):
        index = bars.index
    else:
        raise ValueError("intraday history requires a timestamp, datetime, ts_event or date/time column")
    if not set(OHLCV).issubset(bars.columns):
        raise ValueError("intraday history requires open, high, low, close and volume columns")
    idx = _timestamps(index, timezone)
    if idx.hasnans or not idx.is_unique or not idx.equals(idx.floor("min")):
        raise ValueError("intraday timestamps must be unique, present and aligned to whole minutes")
    values = bars[OHLCV].apply(pd.to_numeric).astype(float)
    if not np.isfinite(values["volume"]).all() or (values["volume"] < 0).any():
        raise ValueError("volume must be finite and nonnegative")
    for column in ("source", "symbol", "instrument_id"):
        if column in bars:
            values[column] = bars[column].to_numpy()
    return values.set_axis(idx.rename("timestamp")).sort_index()


def fetch_intraday(
    provider: IntradayProvider, start: date, end: date, timeframe: str,
) -> pd.DataFrame:
    if start > end or end >= date.today():
        raise ValueError("expected start <= end and end before today (completed sessions only)")
    if timeframe not in INTRADAY_TIMEFRAMES or provider.timeframe not in MINUTES:
        raise ValueError("unsupported intraday timeframe")
    if MINUTES[timeframe] % MINUTES[provider.timeframe]:
        raise ValueError("input timeframe must divide the requested timeframe; cannot upsample")
    raw = _normalize(provider.load(start, end), provider.timezone)
    et = raw.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    sessions = (et + pd.Timedelta(hours=6)).normalize()
    in_range = (sessions >= pd.Timestamp(start)) & (sessions <= pd.Timestamp(end))
    trading = (sessions.dayofweek < 5) & (et.hour != 17)
    mask = in_range & trading
    raw = raw.loc[mask].copy()
    if raw.empty:
        raise ValueError("no intraday bars in the requested Globex sessions")
    et, sessions = et[mask], sessions[mask]
    elapsed = (et - (sessions - pd.Timedelta(hours=6))) // pd.Timedelta(minutes=1)
    if (elapsed % MINUTES[provider.timeframe] != 0).any():
        raise ValueError("input bars must be aligned to their timeframe from the 18:00 ET session open")
    raw["session"] = sessions
    validate_bars(raw)
    raw.attrs["filtered_out_of_session"] = int((in_range & ~trading).sum())
    return _aggregate(raw, timeframe, sessions, elapsed)


def aggregate_minutes(bars: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """Aggregate normalized 1m bars without combining contracts inside a bucket."""
    validate_bars(bars)
    if timeframe not in MINUTES or "session" not in bars or bars.attrs.get("timeframe", "1m") != "1m":
        raise ValueError("aggregation requires normalized 1m bars and a supported timeframe")
    sessions = pd.DatetimeIndex(bars["session"])
    et = bars.index.tz_convert(EXCHANGE_TZ).tz_localize(None)
    elapsed = (et - (sessions - pd.Timedelta(hours=6))) // pd.Timedelta(minutes=1)
    return _aggregate(bars.copy(), timeframe, sessions, elapsed)


def _aggregate(raw, timeframe, sessions, elapsed):
    bucket_size = pd.Timedelta(minutes=MINUTES[timeframe])
    bucket = (sessions - pd.Timedelta(hours=6)
              + (elapsed // MINUTES[timeframe]) * bucket_size)
    raw["bucket"] = bucket.tz_localize(EXCHANGE_TZ).tz_convert("UTC").rename("timestamp")
    switches = contract_switches(raw)
    if switches is not None and switches.any():
        inside_bucket = switches & raw["bucket"].eq(raw["bucket"].shift())
        if inside_bucket.any():
            split_starts = pd.Series(raw.index, index=raw.index).where(inside_bucket)
            raw["bucket"] = split_starts.groupby(raw["bucket"]).ffill().fillna(raw["bucket"])
    aggregation = {
        "open": "first", "high": "max", "low": "min", "close": "last",
        "volume": "sum", "session": "first",
    }
    for column in ("source", "symbol", "instrument_id"):
        if column in raw:
            aggregation[column] = "first"
    output = raw.groupby("bucket").agg(aggregation).rename_axis("timestamp")
    output.attrs.update(timeframe=timeframe, filtered_out_of_session=raw.attrs.get("filtered_out_of_session", 0))
    if switches is not None:
        output.attrs["roll_jumps"] = output.attrs["instrument_switches"] = int(switches.sum())
    return output
