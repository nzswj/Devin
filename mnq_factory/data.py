from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd


MNQ_LAUNCH = pd.Timestamp("2019-05-06")
OHLC = ["open", "high", "low", "close"]


def session_dates(bars: pd.DataFrame) -> pd.DatetimeIndex:
    if "session" in bars:
        return pd.DatetimeIndex(bars["session"], name="date")
    return bars.index


def validate_bars(bars: pd.DataFrame) -> None:
    intraday = "session" in bars
    if (
        bars.empty
        or not isinstance(bars.index, pd.DatetimeIndex)
        or bars.index.hasnans
        or not bars.index.is_unique
        or not bars.index.is_monotonic_increasing
    ):
        kind = "intraday timestamps" if intraday else "daily dates"
        raise ValueError(f"expected nonempty bars with unique ascending {kind}")
    if intraday:
        sessions = session_dates(bars)
        if (
            bars.index.tz is None or sessions.tz is not None or sessions.hasnans
            or not sessions.equals(sessions.normalize()) or not sessions.is_monotonic_increasing
        ):
            raise ValueError("intraday bars require timezone-aware timestamps and ascending session dates")
    elif bars.index.tz is not None or not bars.index.equals(bars.index.normalize()):
        raise ValueError("expected nonempty bars with unique ascending daily dates")
    prices = bars[OHLC]
    if prices.isna().any().any() or not np.isfinite(prices).all().all() or (prices <= 0).any().any():
        raise ValueError("OHLC prices must be finite and positive")
    if (
        (prices["high"] < prices[["open", "close", "low"]].max(axis=1)).any()
        or (prices["low"] > prices[["open", "close"]].min(axis=1)).any()
    ):
        raise ValueError("OHLC prices must lie within the low and high")


def _download(symbol: str, start: date, end: date) -> pd.DataFrame:
    period1 = int(pd.Timestamp(start, tz="UTC").timestamp())
    period2 = int(pd.Timestamp(end + timedelta(days=1), tz="UTC").timestamp())
    errors = []
    for host in ("query1", "query2"):
        url = (
            f"https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}"
            f"?period1={period1}&period2={period2}&interval=1d"
        )
        try:
            request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=30) as response:
                chart = json.load(response)["chart"]
            if chart["error"]:
                raise ValueError(chart["error"]["description"])
            result = chart["result"][0]
            days = (
                pd.to_datetime(result["timestamp"], unit="s", utc=True)
                .tz_convert(result["meta"]["exchangeTimezoneName"])
                .tz_localize(None)
                .normalize()
            )
            frame = pd.DataFrame(result["indicators"]["quote"][0], index=days)
            return frame[OHLC + ["volume"]].dropna(subset=OHLC)
        except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
            errors.append(f"{host}: {exc}")
    raise RuntimeError(f"Yahoo Finance history unavailable for {symbol}: {'; '.join(errors)}")


def _stitch(nq: pd.DataFrame, mnq: pd.DataFrame) -> pd.DataFrame:
    proxy = nq.loc[nq.index < MNQ_LAUNCH].assign(source="NQ=F (pre-launch)")
    native = mnq.loc[mnq.index >= MNQ_LAUNCH].assign(source="MNQ=F")
    missing = nq.loc[(nq.index >= MNQ_LAUNCH) & ~nq.index.isin(native.index)]
    return pd.concat([proxy, native, missing.assign(source="NQ=F (gap)")]).sort_index()


def fetch_bars(start: date, end: date, cache_dir: Path | None = None) -> pd.DataFrame:
    """Fetch inclusive session dates; NQ prices use one-tenth of NQ's multiplier."""
    if start > end or end >= date.today():
        raise ValueError("expected start <= end and end before today (completed sessions only)")
    cache_path = cache_dir / f"yahoo-mnq-{start}-{end}.csv" if cache_dir is not None else None
    if cache_path is not None and cache_path.exists():
        bars = pd.read_csv(cache_path, index_col="date", parse_dates=["date"])
        validate_bars(bars)
        return bars

    nq = _download("NQ=F", start, end)
    mnq = (
        _download("MNQ=F", start, end)
        if end >= MNQ_LAUNCH.date()
        else nq.iloc[:0]
    )
    bars = _stitch(nq, mnq).loc[str(start):str(end)].rename_axis("date")
    validate_bars(bars)
    if cache_path is not None:
        _write_cache(bars, cache_path)
    return bars


def _write_cache(bars: pd.DataFrame, cache_path: Path) -> None:
    cache_path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=cache_path.parent, suffix=".csv", delete=False) as handle:
        temp_path = Path(handle.name)
    try:
        bars.to_csv(temp_path)
        temp_path.replace(cache_path)
    finally:
        temp_path.unlink(missing_ok=True)


def fetch_mgc_bars(start: date, end: date, cache_dir: Path | None = None) -> pd.DataFrame:
    """Fetch inclusive daily MGC sessions via Yahoo COMEX Gold (GC=F) proxy.

    GC and MGC share the exact USD/troy oz price quote and 0.10 tick grid; MGC P&L
    applies the $10/point MGC multiplier (1/10 of GC). Yahoo's native MGC=F feed
    has a 10x scale break before 2012-04-27 and frequent OHLC violations/flat bars,
    whereas GC=F is clean from 2012 onward (0 OHLC errors, 0.99994 close correlation
    with MGC=F over 2016-2025).
    """
    if start > end or end >= date.today():
        raise ValueError("expected start <= end and end before today (completed sessions only)")
    cache_path = cache_dir / f"yahoo-mgc-gc-proxy-{start}-{end}.csv" if cache_dir is not None else None
    if cache_path is not None and cache_path.exists():
        bars = pd.read_csv(cache_path, index_col="date", parse_dates=["date"])
        validate_bars(bars)
        return bars

    gc = _download("GC=F", start, end)
    bars = gc.loc[str(start):str(end)].assign(source="GC=F (MGC proxy)").rename_axis("date")
    validate_bars(bars)
    if cache_path is not None:
        _write_cache(bars, cache_path)
    return bars
