from datetime import date
import gzip

import pandas as pd
import pytest

from mnq_factory.backtest import Costs
from mnq_factory.wave9 import (
    ASSET, IS, N, PRIMITIVES, ROLL_ASSET, TradePlan, _Tape, _execute, _plans, cash_calendar, load_bars,
    load_roll_dates, scan_primitives,
)


def test_streaming_reader_drops_unparseable_prices_before_and_after_range(tmp_path):
    header = "ts,open,high,low,close,volume,symbol\n"
    with gzip.open(tmp_path / ASSET, "wt") as f:
        f.write(header + "2019-12-31 22:45:00+00:00,bad\n"
                "2020-01-01 23:00:00+00:00,1,2,1,2,5,MNQH0\n"
                "2023-12-29 21:45:00+00:00,2,3,1,2,6,MNZ3\n"
                "2024-01-01 23:00:00+00:00,unparseable\n"
                "not even a timestamp\n")
    (tmp_path / ROLL_ASSET).write_text("ts,symbol\n2020-01-01,MNQH0\n2023-12-11,MNZ3\n2024-03-01,bad\ninvalid\n")
    bars = load_bars(tmp_path, *IS)
    assert bars.session.dt.date.tolist() == [date(2020, 1, 2), date(2023, 12, 29)]
    assert bars.attrs["roll_jumps"] == 1
    assert load_roll_dates(tmp_path, *IS) == (date(2023, 12, 11),)
    with gzip.open(tmp_path / ASSET, "wt") as f:
        f.write("wrong header\n")
    with pytest.raises(ValueError, match="release header"):
        load_bars(tmp_path, *IS)


def test_calendar_uses_scheduled_holidays_and_month_boundaries():
    calendar = cash_calendar(date(2021, 12, 29), date(2022, 1, 6))
    assert calendar.index[calendar.tom].strftime("%m-%d").tolist() == ["12-30", "12-31", "01-03", "01-04", "01-05"]
    assert not calendar.loc["2021-12-31", "pre_holiday"]
    calendar = cash_calendar(date(2023, 6, 16), date(2023, 7, 5))
    assert pd.Timestamp("2023-06-19") not in calendar.index
    assert pd.Timestamp("2023-07-04") not in calendar.index
    assert calendar.loc["2023-06-16", "pre_holiday"]
    assert calendar.loc["2023-07-03", "pre_holiday"]
    assert calendar.loc["2023-07-03", "close_minute"] == 780


def _bars(first="2023-03-07", last="2023-03-07"):
    frames = []
    for day, schedule in cash_calendar(pd.Timestamp(first).date(), pd.Timestamp(last).date()).iterrows():
        index = pd.date_range(day + pd.Timedelta(hours=9, minutes=15),
                              day + pd.Timedelta(minutes=schedule.close_minute), freq="15min", tz="America/New_York")
        frames.append(pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=5.,
                                        symbol="MNQ", session=day), index=index))
    return pd.concat(frames)


def _ohlc(bars, day, minute, values):
    row = pd.Timestamp(f"{day} {minute}", tz="America/New_York")
    bars.loc[row, ["open", "high", "low", "close"]] = values


def test_opening_range_requires_the_1000_bar_close_and_enters_at_1015():
    bars = _bars()
    assert _plans(_Tape(bars))["P4_OR30_VWAP"] == []
    _ohlc(bars, "2023-03-07", "10:00", [100, 104, 100, 103])
    index = bars.index
    opening = index.get_loc(pd.Timestamp("2023-03-07 10:15", tz=index.tz))
    assert _plans(_Tape(bars))["P4_OR30_VWAP"] == [TradePlan(opening, len(bars) - 1, 1, 2.)]
    bars.loc[index[opening]:, "symbol"] = "MNQM3"
    assert _plans(_Tape(bars))["P4_OR30_VWAP"] == []


def test_staged_stop_is_next_bar_and_gap_fill_uses_audited_slippage():
    bars = _bars()
    _ohlc(bars, "2023-03-07", "09:30", [100, 103, 99, 102])
    _ohlc(bars, "2023-03-07", "09:45", [99, 101, 98, 100])
    result = _execute(_Tape(bars), [TradePlan(entry=1, exit=4, side=1, risk_points=2.)], Costs())
    trade = result.trades.iloc[0]
    assert trade.exit_date == bars.index[2]
    assert trade.exit_price == 98.75  # standing breakeven stop gaps through at 99, then pays one tick
    assert trade.net_pnl == pytest.approx(result.daily_pnl.sum())


@pytest.mark.parametrize(("side", "risk", "expected"), [(1, 2.1, 97.75), (-1, 2.1, 102.25), (1, .1, 99.5)])
def test_atr_stop_touch_fills_on_tick(side, risk, expected):
    bars = _bars()
    _ohlc(bars, "2023-03-07", "09:30", [100, 103, 97, 100])
    result = _execute(_Tape(bars), [TradePlan(1, 4, side, risk)], Costs())
    assert result.trades.exit_price.tolist() == [expected]
    assert result.trades.net_pnl.sum() == pytest.approx(result.daily_pnl.sum())


def test_roll_uses_old_close_with_no_splice_pnl_and_stop_beats_gap_target():
    bars = _bars()
    _ohlc(bars, "2023-03-07", "09:30", [100, 105, 97, 101])
    result = _execute(_Tape(bars), [TradePlan(1, 4, 1, 2., 104.)], Costs())
    assert result.trades.exit_price.tolist() == [97.75]
    bars.loc[bars.index[2]:, "symbol"] = "MNQM3"
    bars.loc[bars.index[2]:, ["open", "high", "low", "close"]] += 1000
    result = _execute(_Tape(bars), [TradePlan(1, 4, 1)], Costs())
    assert result.trades.exit_price.tolist() == [101.]
    assert result.daily_pnl.sum() == pytest.approx(2 - 2 * Costs().per_side)


def test_one_specification_each_and_empty_signal_results():
    output = scan_primitives(_bars())
    assert tuple(output) == PRIMITIVES and N == 7
    assert all(result.trades.empty and result.daily_pnl.eq(0).all() for pair in output.values() for result in pair)


def test_prior_session_gate_and_overnight_uses_today_only_after_close():
    bars = _bars("2023-02-01", "2023-03-15")
    day = "2023-03-13"
    _ohlc(bars, day, "15:45", [100, 101, 99, 99.25])
    plans = _plans(_Tape(bars))
    matching = lambda name: [p for p in plans[name] if bars.index[p.entry].date() == date(2023, 3, 14)]
    assert matching("P2_DOW_HOLIDAY") and matching("P3_IBS_VOL")
    overnight = matching("P7_OVERNIGHT_DRIFT")[0]
    assert bars.index[overnight.entry].strftime("%H:%M") == "16:00"
    assert bars.index[overnight.exit].strftime("%Y-%m-%d %H:%M") == "2023-03-15 09:30"


def test_ibs_entry_after_roll_uses_prior_contract_indicators_not_its_prices():
    bars = _bars("2023-02-01", "2023-03-15")
    _ohlc(bars, "2023-03-13", "15:45", [100, 101, 99, 99.25])
    opening = pd.Timestamp("2023-03-14 09:30", tz=bars.index.tz)
    closing = pd.Timestamp("2023-03-14 16:00", tz=bars.index.tz)
    rolled = bars.index >= opening - pd.Timedelta(minutes=15)
    bars.loc[rolled, "symbol"] = "MNQM3"
    bars.loc[rolled, ["open", "high", "low", "close"]] += 1000
    tape = _Tape(bars)
    result = _execute(tape, _plans(tape)["P3_IBS_VOL"], Costs())
    trades = result.trades.loc[result.trades.entry_date.eq(opening)]
    assert trades.exit_date.tolist() == [closing]
    assert trades.gross_pnl.tolist() == [0.]


def test_nr7_breakout_and_gap_fade_use_previous_completed_session():
    bars = _bars("2023-02-01", "2023-03-15")
    _ohlc(bars, "2023-03-13", "15:45", [100, 101, 99, 99.25])
    day = date(2023, 3, 14)
    _ohlc(bars, day, "09:30", [98.25, 98.75, 98, 98.5])
    plans = _plans(_Tape(bars))
    gap = next(p for p in plans["P6_GAP_FADE"] if bars.index[p.entry].date() == day)
    breakout = next(p for p in plans["P5_NR7_VOLCOMP"] if bars.index[p.entry].date() == day)
    assert bars.index[gap.entry].strftime("%H:%M") == bars.index[breakout.entry].strftime("%H:%M") == "09:45"
    assert gap.side == 1 and gap.target == 99.25 and breakout.side == -1
    _ohlc(bars, day, "09:30", [98.25, 99.25, 98, 99.1])
    assert all(bars.index[p.entry].date() != day for p in _plans(_Tape(bars))["P6_GAP_FADE"])
