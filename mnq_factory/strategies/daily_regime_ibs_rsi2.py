"""RTH-only 15m pullbacks in the prior completed RTH session's daily regime."""
import csv
from collections.abc import Mapping
from datetime import date, datetime
import gzip
from pathlib import Path

import numpy as np
import pandas as pd

from ..arbiter import RollBlackoutCalendar
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ, OHLCV
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy, register_strategy
from .rsi2_ibs_vwap_pullback import _wilder


def load_rth_databento(
    bars_path: Path, rolls_path: Path, start: date, end: date,
) -> tuple[pd.DataFrame, RollBlackoutCalendar]:
    """Read start-stamped release data through the inclusive RTH end date."""
    if start > end:
        raise ValueError("start must be on or before end")
    zone = pd.Timestamp(start, tz=EXCHANGE_TZ).tz
    rows, timestamps, sessions = [], [], []
    prior_session = None
    with gzip.open(bars_path, "rt", newline="") as source:
        for row in csv.DictReader(source):
            stamp = datetime.fromisoformat(row["ts"])
            if stamp.utcoffset() is None:
                raise ValueError("Databento timestamps must have a UTC offset")
            local = stamp.astimezone(zone)
            day = local.date()
            if day > end:
                break
            minute = local.hour * 60 + local.minute
            if local.weekday() < 5 and 570 <= minute < 960:
                if day < start:
                    prior_session = day
                    continue
                if minute % 15 or local.second or local.microsecond:
                    raise ValueError("RTH bars must be aligned to 15 minutes")
                rows.append([float(row[col]) for col in OHLCV] + [row["symbol"]])
                timestamps.append(stamp)
                sessions.append(day)
    bars = pd.DataFrame(
        rows, columns=[*OHLCV, "symbol"],
        index=pd.DatetimeIndex(pd.to_datetime(timestamps, utc=True), name="timestamp"),
    )
    bars["session"] = pd.to_datetime(sessions)
    bars["source"] = "Databento MNQ"
    bars.attrs["timeframe"] = "15m"
    validate_bars(bars)

    session_days = session_dates(bars).unique()
    if prior_session is not None:
        session_days = session_days.insert(0, pd.Timestamp(prior_session))
    blackout_days = []
    with rolls_path.open(newline="") as source:
        rows = csv.DictReader(source)
        next(rows, None)  # The first row seeds the initial contract, not a roll.
        for row in rows:
            day = date.fromisoformat(row["ts"])
            if day > end:
                break
            index = session_days.searchsorted(pd.Timestamp(day))
            if index < len(session_days) and session_days[index].date() >= start:
                blackout_days.append(session_days[index])
    return bars, RollBlackoutCalendar(blackout_days)


@register_strategy
class DailyRegimeIbsRsi2(Strategy):
    """Stop touches and mean-reversion exits both target flat at the next open."""

    name = "daily_regime_ibs_rsi2"
    default_params = {
        "regime_sma_len": 50, "ibs_thresh": 0.20, "rsi_thresh": 15,
        "atr_stop_mult": 1.5, "exit_ibs": 0.75,
    }
    primary_params = ("regime_sma_len", "ibs_thresh", "rsi_thresh", "atr_stop_mult")

    def __init__(self, blackout_calendar: RollBlackoutCalendar | None = None) -> None:
        self._blackouts = blackout_calendar or RollBlackoutCalendar()

    def indicators(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.DataFrame:
        high, low, close = (bars[col].astype(float) for col in ("high", "low", "close"))
        sessions = session_dates(bars)
        daily_close = close.groupby(sessions).last()
        spread = (daily_close - daily_close.rolling(int(params["regime_sma_len"])).mean()).shift()
        change = close.diff()
        gain = _wilder(change.clip(lower=0), 2)
        loss = _wilder(-change.clip(upper=0), 2)
        total = gain + loss
        previous = close.shift()
        true_range = pd.concat(
            [high - low, (high - previous).abs(), (low - previous).abs()], axis=1,
        ).max(axis=1)
        return pd.DataFrame({
            "regime": np.sign(spread.reindex(sessions).fillna(0).to_numpy()),
            "ibs": ((close - low) / (high - low)).where(high.ne(low), 0.5),
            "rsi": (100 * gain / total).mask(total.eq(0), 50),
            "atr": _wilder(true_range, 14),
        }, index=bars.index)

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if "session" not in bars or bars.attrs.get("timeframe") != "15m":
            raise ValueError(f"{self.name} requires RTH 15m bars")
        validate_bars(bars)
        local = bars.index.tz_convert(EXCHANGE_TZ)
        minutes = np.asarray(local.hour * 60 + local.minute)
        sessions = session_dates(bars)
        if (
            not local.tz_localize(None).normalize().equals(sessions)
            or not ((local.dayofweek < 5) & (minutes >= 570) & (minutes < 960) & (minutes % 15 == 0)).all()
            or (local != local.floor("min")).any()
        ):
            raise ValueError(f"{self.name} requires RTH 15m bars with ET session dates")

        regime, ibs, rsi, atr = self.indicators(bars, params).to_numpy().T
        opens, highs, lows, closes = bars[["open", "high", "low", "close"]].to_numpy(dtype=float).T
        days = pd.factorize(sessions)[0]
        blackouts = {day for day in sessions.unique() if self._blackouts.is_blackout(day)}
        manager = StagedStopManager(StagedStopConfig(atr_trail_mult=2.0, atr_trail_activate_r=1.0))
        targets = np.zeros(len(bars), dtype=int)
        traded = False
        ibs_thresh, rsi_thresh = params["ibs_thresh"], params["rsi_thresh"]
        exit_ibs = params["exit_ibs"]
        for i, (day, minute) in enumerate(zip(sessions, minutes)):
            if i == 0 or days[i] != days[i - 1]:
                traded = False
            prior_target = targets[i - 1] if i else 0
            if prior_target and not manager.is_active:
                risk = params["atr_stop_mult"] * atr[i - 1]
                manager.open_position(prior_target, opens[i], opens[i] - prior_target * risk)
                traded = True

            # Use only the timestamp schedule for short sessions and no overnight fills.
            can_hold = i + 2 < len(days) and days[i + 2] == days[i]
            if day in blackouts or minute >= 930 or not can_hold:
                manager.reset()
                continue
            if manager.is_active:
                stopped = manager.on_bar(highs[i], lows[i], closes[i], atr[i]).stopped
                if prior_target == 1:
                    mean_reverted = ibs[i] >= exit_ibs or closes[i] > highs[i - 1]
                else:
                    mean_reverted = ibs[i] <= 1 - exit_ibs or closes[i] < lows[i - 1]
                if stopped or mean_reverted:
                    manager.reset()
                else:
                    targets[i] = prior_target
                continue

            if (
                traded or not 585 <= minute <= 885
                or minutes[i + 1] != minute + 15 or not atr[i] > 0
            ):
                continue
            if regime[i] == 1 and ibs[i] <= ibs_thresh and rsi[i] <= rsi_thresh:
                targets[i] = 1
            elif regime[i] == -1 and ibs[i] >= 1 - ibs_thresh and rsi[i] >= 100 - rsi_thresh:
                targets[i] = -1
        return pd.Series(targets, index=bars.index)
