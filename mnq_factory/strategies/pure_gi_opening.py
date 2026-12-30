from collections.abc import Mapping
import math

import numpy as np
import pandas as pd

from ..arbiter import ArbiterConfig, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from ..backtest import Costs
from ..data import session_dates, validate_bars
from ..intraday import EXCHANGE_TZ
from ..stops import StagedStopConfig, StagedStopManager
from ..strategy import Strategy


class PureGIOpeningStrategy(Strategy):
    name = "pure_gi_opening"
    default_params = {
        "gap_min": 0.20, "gap_max": 0.85, "gap_short": 0,
        "ibs_threshold": 0.20, "ibs_short": 0,
        "stop_atr": 0.10, "breakeven_r": 1.0, "trail_r": 1.0,
    }
    primary_params = ("gap_min", "ibs_threshold")

    def __init__(
        self, blackout_calendar: RollBlackoutCalendar | None = None, costs: Costs = Costs(),
    ) -> None:
        self._blackouts = blackout_calendar
        self._costs = costs

    def generate_signals(self, bars: pd.DataFrame, params: Mapping[str, int | float]) -> pd.Series:
        if not {"session", "symbol"}.issubset(bars) or bars.attrs.get("timeframe") != "5m":
            raise ValueError("pure G+I requires 5m RTH bars with sessions and contract symbols")
        validate_bars(bars)
        required = self.default_params.keys()
        if (
            not required <= params.keys()
            or params.keys() - required - {"gap_continuation", "trail_activate_r"}
            or not all(map(math.isfinite, params.values()))
        ):
            raise ValueError("provide every pure G+I parameter with a finite value")
        gap_min, gap_max, ibs_limit, stop_atr, breakeven_r, trail_r = (
            params[k] for k in ("gap_min", "gap_max", "ibs_threshold", "stop_atr", "breakeven_r", "trail_r")
        )
        continuation = params.get("gap_continuation", 0)
        trail_activate_r = params.get("trail_activate_r", 2 * breakeven_r)
        if (
            not 0 < gap_min < gap_max or not 0 < ibs_limit < 0.5
            or min(stop_atr, breakeven_r, trail_r, trail_activate_r) <= 0
            or any(params[k] not in (0, 1) for k in ("gap_short", "ibs_short"))
            or continuation not in (0, 1) or (continuation and params["gap_short"])
        ):
            raise ValueError("invalid pure G+I thresholds, stop, or direction flags")

        sessions = session_dates(bars)
        et = bars.index.tz_convert(EXCHANGE_TZ)
        minutes = (et.hour * 60 + et.minute).to_numpy()
        if (
            not sessions.equals(et.tz_localize(None).normalize().rename("date"))
            or ((minutes < 570) | (minutes > 955) | (minutes % 5 != 0)).any()
        ):
            raise ValueError("pure G+I requires aligned ET RTH sessions")
        daily = bars.groupby(sessions).agg(
            opening=("open", "first"), high=("high", "max"), low=("low", "min"),
            close=("close", "last"), first_symbol=("symbol", "first"),
            last_symbol=("symbol", "last"), symbols=("symbol", "nunique"),
        )
        single_symbol = daily["symbols"].eq(1)
        same_contract = (
            single_symbol & single_symbol.shift(fill_value=False)
            & daily["first_symbol"].eq(daily["last_symbol"].shift())
        )
        prev_close = daily["close"].shift().where(same_contract)
        ranges = daily["high"] - daily["low"]
        tr = pd.concat(
            [ranges, (daily["high"] - prev_close).abs(), (daily["low"] - prev_close).abs()], axis=1,
        ).max(axis=1).where(single_symbol)
        prior_atr = tr.rolling(14, min_periods=14).mean().shift().where(lambda a: a > 0)
        gap = ((daily["opening"] - prev_close) / prior_atr).to_numpy()
        ibs = ((daily["close"] - daily["low"]) / ranges.where(ranges > 0)).shift().to_numpy()
        risk_scale = prior_atr.to_numpy()

        roll_sessions = daily.index[1:][~same_contract.to_numpy()[1:]]
        declared = [d for d in daily.index if self._blackouts is not None and self._blackouts.is_blackout(d)]
        arbiter = SingleSlotArbiter(
            [EngineSpec("G", 0, max_trades_per_day=1), EngineSpec("I", 1, max_trades_per_day=1)],
            ArbiterConfig(blackout_calendar=RollBlackoutCalendar([*declared, *roll_sessions]), costs=self._costs),
        )
        bounds = np.r_[0, np.flatnonzero(sessions[1:] != sessions[:-1]) + 1, len(bars)]
        requests = {engine: np.zeros(len(bars), dtype=np.int8) for engine in ("G", "I")}
        for day, (start, end) in enumerate(zip(bounds[:-1], bounds[1:])):
            if end - start < 3 or minutes[start] != 570 or minutes[start + 1] != 575:
                continue
            if not math.isfinite(risk_scale[day]):
                continue
            if gap_min <= gap[day] <= gap_max:
                requests["G"][start] = 1 if continuation else -int(params["gap_short"])
            elif not continuation and -gap_max <= gap[day] <= -gap_min:
                requests["G"][start] = 1
            if ibs[day] <= ibs_limit:
                requests["I"][start] = 1
            elif params["ibs_short"] and ibs[day] >= 1 - ibs_limit:
                requests["I"][start] = -1

        # Only opening pulses contend for the slot; only their winner can create a hold.
        opening = arbiter.arbitrate(
            bars, {key: pd.Series(value, index=bars.index) for key, value in requests.items()},
        )
        active = opening.active_engine.to_numpy()
        sides = opening.signals.to_numpy()
        targets = sides.copy()
        prices = bars[["open", "high", "low", "close"]].to_numpy(dtype=float)
        stops = StagedStopManager(StagedStopConfig(
            stage1_trigger_r=breakeven_r, stage2_trigger_r=2 * breakeven_r,
            stage2_lock_r=0.75, atr_trail_mult=trail_r * stop_atr, atr_trail_activate_r=trail_activate_r,
        ))
        for day, (start, end) in enumerate(zip(bounds[:-1], bounds[1:])):
            if active[start] is None:
                continue
            side = int(sides[start])
            entry = prices[start + 1, 0]
            risk = stop_atr * risk_scale[day]
            stops.reset()
            stops.open_position(side, entry, entry - side * risk)
            for i in range(start + 1, end - 2):
                _, high, low, close = prices[i]
                if stops.on_bar(high, low, close, atr=risk_scale[day]).stopped:
                    break
                targets[i] = side
        return pd.Series(targets, index=bars.index, name="signals")
