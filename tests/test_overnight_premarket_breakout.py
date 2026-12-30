import pandas as pd
import pytest

from mnq_factory.backtest import backtest
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.strategies.overnight_premarket_breakout import (
    OvernightPremarketBreakout,
    load_databento_15m_with_rolls,
)


OHLC = ["open", "high", "low", "close"]


def make_bars(day):
    start = pd.Timestamp(day) - pd.Timedelta(hours=6)
    end = pd.Timestamp(day) + pd.Timedelta(hours=10)
    index = pd.date_range(start, end, freq="15min", tz=EXCHANGE_TZ).tz_convert("UTC")
    return pd.DataFrame({
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1,
        "session": pd.Timestamp(day), "symbol": "MNQH3",
    }, index=index)


def stamp(day, clock):
    return pd.Timestamp(f"{day} {clock}", tz=EXCHANGE_TZ).tz_convert("UTC")


def set_bar(bars, day, clock, prices):
    bars.loc[stamp(day, clock), OHLC] = prices


def signals(bars, roll_days=()):
    strategy = OvernightPremarketBreakout(roll_days)
    return strategy.generate_signals(bars, strategy.default_params)


@pytest.mark.parametrize("day", ["2023-03-10", "2023-03-13"])
def test_entry_window_and_forced_flat_fill_across_dst(day):
    bars = make_bars(day)
    set_bar(bars, day, "02:00", [100, 100, 97, 98])
    set_bar(bars, day, "09:30", [100, 101, 95, 96])
    targets = signals(bars)
    assert targets.loc[stamp(day, "08:45")] == 1
    assert targets.loc[stamp(day, "09:00")] == 0
    trades = backtest(bars, targets).trades
    assert trades["entry_date"].tolist() == [stamp(day, "02:15")]
    assert trades["exit_date"].tolist() == [stamp(day, "09:15")]


def test_last_entry_can_fill_at_0830_but_not_after():
    day = "2023-03-13"
    bars = make_bars(day)
    set_bar(bars, day, "08:30", [100, 101, 96, 97])
    assert not signals(bars).any()
    set_bar(bars, day, "08:15", [100, 101, 96, 97])
    trades = backtest(bars, signals(bars)).trades
    assert trades["entry_date"].tolist() == [stamp(day, "08:30")]


def test_next_open_initializes_stop_and_stopout_does_not_allow_reentry():
    day, next_day = "2023-03-13", "2023-03-14"
    bars = pd.concat([make_bars(day), make_bars(next_day)])
    set_bar(bars, day, "02:00", [100, 101, 97, 98])
    set_bar(bars, day, "02:15", [106, 107, 98, 98])
    set_bar(bars, day, "02:45", [100, 101, 96, 97])
    set_bar(bars, next_day, "02:00", [100, 101, 96, 97])
    trades = backtest(bars, signals(bars)).trades
    assert trades["entry_date"].tolist() == [stamp(day, "02:15"), stamp(next_day, "02:15")]
    assert trades.iloc[0]["entry_price"] == 106
    assert trades.iloc[0]["exit_date"] == stamp(day, "02:30")


def test_roll_calendar_blocks_entries_and_exposure():
    day = "2023-03-13"
    bars = make_bars(day)
    set_bar(bars, day, "02:00", [100, 101, 96, 97])
    assert signals(bars).any()
    assert not signals(bars, [pd.Timestamp(day)]).any()


def test_future_bar_truncation_preserves_all_past_signals():
    day = "2023-03-13"
    bars = make_bars(day)
    set_bar(bars, day, "02:00", [100, 101, 96, 97])
    full = signals(bars)
    assert full.loc[stamp(day, "02:00")] == 1
    for clock in ("01:45", "02:00", "02:15", "09:00"):
        prefix = bars.loc[:stamp(day, clock)]
        pd.testing.assert_series_equal(signals(prefix), full.reindex(prefix.index))


def test_missing_timed_fill_is_rejected_without_coverage_metadata():
    day = "2023-03-13"
    bars = make_bars(day)
    set_bar(bars, day, "02:00", [100, 101, 96, 97])
    with pytest.raises(ValueError, match="missing scheduled 09:15 ET"):
        signals(bars.drop(stamp(day, "09:15")))


def test_gzip_loader_maps_utc_switch_to_globex_session_and_marks_unfillable_day(tmp_path):
    first, roll = "2023-03-10", "2023-03-13"
    first_bars, roll_bars = make_bars(first), make_bars(roll)
    set_bar(first_bars, first, "02:00", [100, 101, 96, 97])
    first_bars = first_bars.drop(stamp(first, "09:15"))
    raw = pd.concat([first_bars, roll_bars.assign(symbol="MNQM3")]).drop(columns="session")
    bars_path, rolls_path = tmp_path / "release.csv.gz", tmp_path / "rolls.csv"
    raw.to_csv(bars_path, index_label="ts")
    rolls_path.write_text("ts,symbol\n2023-03-09,MNQH3\n2023-03-12,MNQM3\n")
    bars, rolls = load_databento_15m_with_rolls(bars_path, rolls_path)
    assert rolls == (pd.Timestamp(roll),)
    assert bars.loc[roll_bars.index[0], "session"] == pd.Timestamp(roll)
    assert bars.attrs["unavailable_premarket_sessions"] == (pd.Timestamp(first),)
    assert not signals(bars, rolls).any()
    rolls_path.write_text("ts,symbol\n2023-03-09,MNQH3\n2023-03-13,MNQM3\n")
    with pytest.raises(ValueError, match="roll CSV must match"):
        load_databento_15m_with_rolls(bars_path, rolls_path)
