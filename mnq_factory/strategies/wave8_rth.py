from collections.abc import Iterable, Mapping
from datetime import date
import math

import numpy as np
import pandas as pd

from ..backtest import BacktestResult, Costs, TICK_SIZE, backtest
from ..data import contract_switches, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy
from .vol_channel_breakout import _is_early_close


class Wave8UltraSelectiveRth(Strategy):
    """One opening-window entry per 15m RTH session, with an ATR resting stop."""

    name = "wave8_rth"
    default_params = dict(trend_sma_days=20, or_bars=2, min_or_move_atr=.25,
                          stop_atr_mult=.35, allow_short=True, max_or_range_atr=1.0)
    primary_params = ("min_or_move_atr", "stop_atr_mult")

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        return self.orders(bars, params)["side"]

    def run(self, bars: pd.DataFrame, params: Mapping, roll_sessions: Iterable[date] = (),
            costs: Costs = Costs()) -> BacktestResult:
        orders = self.orders(bars, params, roll_sessions)
        return backtest(bars, orders["side"], costs, stop_price=orders["stop"])

    def orders(self, bars: pd.DataFrame, params: Mapping, roll_sessions: Iterable[date] = ()) -> pd.DataFrame:
        validate_bars(bars)
        if (bars.attrs.get("timeframe") != "15m" or bars.index.tz is None
                or not {"session", "symbol", "volume"}.issubset(bars)):
            raise ValueError("Wave 8 requires 15m session bars with contract symbols and volume")

        p = dict(self.default_params, be_trigger_r=None)
        if unknown := params.keys() - p.keys():
            raise ValueError(f"unknown Wave 8 parameters: {sorted(unknown)}")
        p.update(params)
        trend_days, or_bars = p["trend_sma_days"], p["or_bars"]
        if type(trend_days) is not int or trend_days < 2 or type(or_bars) is not int or not 1 <= or_bars <= 6:
            raise ValueError("invalid Wave 8 trend or opening window length")
        for key in ("min_or_move_atr", "max_or_range_atr", "stop_atr_mult", "be_trigger_r"):
            value = p[key]
            if value is None and key == "be_trigger_r":
                continue
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{key} must be finite and positive")
        if type(p["allow_short"]) is not bool:
            raise ValueError("allow_short must be a boolean")

        clock = bars.index.tz_convert(EXCHANGE_TZ)
        minute = np.asarray(clock.hour * 60 + clock.minute)
        if (minute % 15 != 0).any():
            raise ValueError("Wave 8 requires 15m-aligned bars")
        rth = bars.iloc[np.flatnonzero((minute >= 570) & (minute < 960))]
        by_session = rth.groupby("session")
        daily = by_session.agg(high=("high", "max"), low=("low", "min"), close=("close", "last"),
                               first_symbol=("symbol", "first"), last_symbol=("symbol", "last"))
        prior_close = daily.close.shift().where(daily.first_symbol.eq(daily.last_symbol.shift()))
        true_range = pd.concat([daily.high - daily.low, (daily.high - prior_close).abs(),
                                (daily.low - prior_close).abs()], axis=1).max(axis=1)
        prev_close = daily.close.shift()
        trend = daily.close.rolling(trend_days).mean().shift()
        atr = true_range.rolling(14).mean().shift()

        blocked = set(pd.to_datetime(list(roll_sessions))) | set(bars.session[contract_switches(bars)])
        side = np.zeros(len(bars), dtype=int)
        stop = np.full(len(bars), np.nan)
        opening, high, low, close = (bars[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
        flat_minutes = np.arange(570, 946, 15)
        be = p["be_trigger_r"]
        for session, session_bars in by_session:
            if session in blocked or _is_early_close(session.date()):
                continue
            rows = bars.index.get_indexer(session_bars.index)
            if not np.array_equal(minute[rows[:or_bars]], flat_minutes[:or_bars]):
                continue
            daily_atr = atr[session]
            if not (daily_atr > 0 and math.isfinite(trend[session])):
                continue
            window = rows[:or_bars]
            signal = window[-1]
            if high[window].max() - low[window].min() > p["max_or_range_atr"] * daily_atr:
                continue
            volume = session_bars.volume.iloc[:or_bars].to_numpy(dtype=float)
            if volume.sum() <= 0:
                continue
            vwap = ((high[window] + low[window] + close[window]) * volume).sum() / (3 * volume.sum())
            move = close[signal] - opening[rows[0]]
            threshold = p["min_or_move_atr"] * daily_atr
            if prev_close[session] > trend[session] and close[signal] > vwap and move >= threshold:
                direction = 1
            elif p["allow_short"] and prev_close[session] < trend[session] and close[signal] < vwap and move <= -threshold:
                direction = -1
            else:
                continue

            if not np.array_equal(minute[rows], flat_minutes):
                raise ValueError(f"incomplete 15m execution bars on {session.date()}")
            entry = rows[or_bars]
            flat = rows[len(flat_minutes) - 1]
            round_ticks = math.floor if direction == 1 else math.ceil
            raw_stop = close[signal] - direction * p["stop_atr_mult"] * daily_atr
            level = round_ticks(raw_stop / TICK_SIZE) * TICK_SIZE
            manager = None
            if be is not None and direction * (opening[entry] - level) > 0:
                manager = StagedStopManager(StagedStopConfig(stage1_trigger_r=be, stage2_trigger_r=be,
                                                             stage2_lock_r=0.0))
                manager.open_position(direction, opening[entry], level)
            for active in range(entry, flat):
                side[active - 1] = direction
                stop[active] = level
                if (low[active] <= level if direction == 1 else high[active] >= level):
                    break
                if manager is not None:
                    update = manager.on_bar(high[active], low[active], close[active])
                    if update.stage:
                        level = round_ticks(update.next_stop / TICK_SIZE) * TICK_SIZE
                        manager = None

        return pd.DataFrame({"side": side, "stop": stop}, index=bars.index)
