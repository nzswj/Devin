from datetime import time

import numpy as np
import pandas as pd
import pytest

from mnq_factory.arbiter import ArbiterConfig, EngineOrders, EngineSpec, RollBlackoutCalendar, SingleSlotArbiter
from mnq_factory.backtest import backtest_magnified
from mnq_factory.intraday import EXCHANGE_TZ, aggregate_minutes
from mnq_factory.stops import StagedStopConfig
from mnq_factory.strategies.opening_drive_ibs_mr import IBS_MR, OPENING_DRIVE, OpeningDriveIbsMr


def _minutes(day="2020-01-08", start="09:30", count=25):
    index = pd.date_range(f"{day} {start}", periods=count, freq="min", tz=EXCHANGE_TZ).tz_convert("UTC")
    return pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=1,
                             session=pd.Timestamp(day), symbol="H0"), index=index)


def _run_orders(raw, *, drive, mr, flatten_at=time(15, 50), limit=100., roll_days=(), missing_risk=False):
    bars = aggregate_minutes(raw, "5m")
    arbiter = SingleSlotArbiter(
        (EngineSpec(IBS_MR, 1, group="rth"), EngineSpec(OPENING_DRIVE, 0, group="rth")),
        ArbiterConfig(group_loss_halt_dollars={"rth": {2020: limit}},
                      blackout_calendar=RollBlackoutCalendar(roll_days)),
    )
    orders = {}
    for name, decisions in ((OPENING_DRIVE, drive), (IBS_MR, mr)):
        signals = pd.Series(0, index=bars.index)
        for row, side in decisions.items():
            signals.iloc[row] = side
        risk = pd.Series(np.nan if missing_risk else 2., index=bars.index).where(signals.ne(0))
        orders[name] = EngineOrders(signals, risk, 2.)
    return backtest_magnified(raw, bars, arbiter=arbiter, engine_orders=orders,
                              staged_stop_config=StagedStopConfig(), flatten_at=flatten_at)


@pytest.mark.parametrize(("path", "exit_price"), [
    ([97, 105, 96, 100], 96.75), ([100, 105, 99, 100], 104.),
])
def test_priority_and_no_phantom_entry_after_intrabar_stop_or_target(path, exit_price):
    raw = _minutes()
    raw.loc[raw.index[6], ["open", "high", "low", "close"]] = path
    result = _run_orders(raw, drive={0: 1}, mr={0: -1})
    trade, = result.trades.itertuples()
    assert (trade.side, trade.entry_date, trade.exit_date, trade.exit_price) == (
        1, raw.index[5], raw.index[6], exit_price,
    )
    assert result.daily_pnl.sum() == pytest.approx(trade.net_pnl)


def test_slot_keeps_its_owner_and_does_not_queue_passed_requests():
    raw = _minutes()
    raw.loc[raw.index[11], "high"] = 105.
    result = _run_orders(raw, drive={0: 1}, mr={1: -1, 3: -1})
    drive, fresh_mr = result.trades.itertuples()
    assert (drive.side, drive.exit_date, drive.exit_price) == (1, raw.index[11], 104.)
    assert (fresh_mr.side, fresh_mr.entry_date) == (-1, raw.index[20])
    assert result.trade_engines == (OPENING_DRIVE, IBS_MR)


def test_daily_halt_uses_actual_magnified_stop_pnl_and_resets_next_session():
    first, second = _minutes(), _minutes("2020-01-09")
    first.loc[first.index[6], ["open", "high", "low", "close"]] = [97, 101, 96, 100]
    raw = pd.concat([first, second])
    blocked = _run_orders(raw, drive={0: 1}, mr={2: -1, 5: -1}, limit=7.)
    allowed = _run_orders(raw, drive={0: 1}, mr={2: -1, 5: -1}, limit=100.)
    assert blocked.trades.entry_date.tolist() == [first.index[5], second.index[5]]
    assert allowed.trades.entry_date.tolist() == [first.index[5], first.index[15], second.index[5]]
    assert blocked.trades.iloc[0].net_pnl == pytest.approx(-8.24)


def test_roll_blackout_blocks_entries_and_flattening_uses_first_cutoff_minute():
    raw = _minutes(start="15:40")
    raw.loc[raw.index[10], ["open", "high", "low", "close"]] = [101, 102, 101, 102]
    raw = raw.drop(raw.index[9])
    result = _run_orders(raw, drive={0: 1}, mr={1: -1, 2: -1})
    trade, = result.trades.itertuples()
    assert (trade.entry_date, trade.exit_date, trade.exit_price) == (raw.index[5], raw.index[9], 101.)
    assert trade.exit_date.tz_convert(EXCHANGE_TZ).time() == time(15, 50)
    blackout = _run_orders(raw, drive={0: 1}, mr={1: -1}, roll_days=["2020-01-08"])
    assert blackout.trades.empty and blackout.daily_pnl.tolist() == [0.]


def test_requests_require_valid_risk_and_do_not_carry_across_missing_buckets():
    raw = _minutes()
    with pytest.raises(ValueError, match="risk_points required"):
        _run_orders(raw, drive={0: 1}, mr={}, missing_risk=True)
    result = _run_orders(raw.drop(raw.index[5:10]), drive={0: 1}, mr={})
    assert result.trades.empty and result.daily_pnl.tolist() == [0.]


def _signal_bars():
    frames = []
    for day, price in (("2020-01-06", 100.), ("2020-01-07", 102.),
                       ("2020-01-08", 108.), ("2020-01-09", 108.)):
        raw = _minutes(day, count=390)
        raw[["open", "high", "low", "close"]] += price - 100
        bars = aggregate_minutes(raw, "5m")
        frames.append(bars)
    _, prior, drive, mr = frames
    prior.loc[prior.index[25], ["high", "low"]] = [106., 98.]
    drive.loc[drive.index[:2], ["open", "high", "low", "close"]] = [
        [103., 105., 102.75, 104.5], [104.5, 108., 104.25, 107.75],
    ]
    mr.loc[mr.index[:6], ["open", "high", "low", "close"]] = [
        [108., 108., 104., 104.], *([[104., 104.5, 104., 104.]] * 4), [104., 108.5, 104., 108.5],
    ]
    return pd.concat(frames), drive.index[1], mr.index[5]


def test_opening_drive_and_balanced_ibs_signals_are_causal_and_adjusted():
    bars, drive_at, mr_at = _signal_bars()
    strategy = OpeningDriveIbsMr(trend_ema=2, atr_period=2, daily_atr_period=1,
                                 stretch_atr=.75, max_session_range_atr=1.)
    orders, atr = strategy.orders(bars)
    assert orders[OPENING_DRIVE].entries.loc[drive_at] == 1
    assert orders[IBS_MR].entries.loc[mr_at] == -1
    assert orders[IBS_MR].entries.loc[mr_at - pd.Timedelta(minutes=5)] == 0
    for decision in (drive_at, mr_at):
        changed = bars.copy()
        future = changed.index > decision
        changed.loc[future, ["open", "high", "low", "close"]] += 1000
        changed.loc[future, "symbol"] = "M0"
        prefix, prefix_atr = strategy.orders(bars.loc[:decision])
        rolled, rolled_atr = strategy.orders(changed)
        for name in orders:
            pd.testing.assert_series_equal(rolled[name].entries.loc[:decision], prefix[name].entries)
            pd.testing.assert_series_equal(rolled[name].risk_points.loc[:decision], prefix[name].risk_points)
        pd.testing.assert_series_equal(rolled_atr.loc[:decision], prefix_atr)
        pd.testing.assert_series_equal(atr.loc[:decision], prefix_atr)
    bars.loc[mr_at - pd.Timedelta(minutes=25), "high"] = 120.
    assert strategy.orders(bars)[0][IBS_MR].entries.loc[mr_at] == 0


def test_strategy_runs_with_no_eligible_entries_and_rejects_invalid_params():
    raw = _minutes()
    result = OpeningDriveIbsMr().run(raw, ())
    assert result.trades.empty and result.daily_pnl.tolist() == [0.]
    with pytest.raises(ValueError, match="drive_bars"):
        OpeningDriveIbsMr(drive_bars=4)
