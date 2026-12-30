from datetime import date
import gzip

import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import backtest
from mnq_factory.strategies.daily_regime_ibs_rsi2 import DailyRegimeIbsRsi2, load_rth_databento


TZ = "America/New_York"


def _bars(*days, end="15:45"):
    index = pd.DatetimeIndex([
        stamp
        for day in days
        for stamp in pd.date_range(f"{day} 09:30", f"{day} {end}", freq="15min", tz=TZ)
    ])
    bars = pd.DataFrame(
        dict(open=100.0, high=101.0, low=99.0, close=100.0, volume=10),
        index=index,
    )
    bars["session"] = index.tz_localize(None).normalize()
    bars.attrs["timeframe"] = "15m"
    return bars


def test_load_rth_maps_sunday_roll_and_stops_before_future_prices(tmp_path):
    bars_path = tmp_path / "bars.csv.gz"
    rolls_path = tmp_path / "rolls.csv"
    with gzip.open(bars_path, "wt") as stream:
        stream.write(
            "ts,open,high,low,close,volume,symbol\n"
            "2023-03-10 14:30:00+00:00,100,101,99,100,10,MNQH3\n"
            "2023-03-12 22:00:00+00:00,100,101,99,100,10,MNQM3\n"
            "2023-03-13 13:30:00+00:00,100,101,99,100,10,MNQM3\n"
            "2023-03-13 20:00:00+00:00,ignored\n"
            "2023-03-14 13:30:00+00:00,unread\n"
        )
    rolls_path.write_text("ts,symbol\n2023-01-01,MNQH3\n2023-03-12,MNQM3\n")
    bars, calendar = load_rth_databento(bars_path, rolls_path, date(2023, 3, 13), date(2023, 3, 13))
    assert bars.index.tolist() == [pd.Timestamp("2023-03-13 13:30:00Z")]
    assert bars.symbol.tolist() == ["MNQM3"]
    assert calendar.is_blackout(date(2023, 3, 13))
    assert not calendar.is_blackout(date(2023, 3, 12))
    with pytest.raises(ValueError, match="nonempty"):
        load_rth_databento(bars_path, rolls_path, date(2023, 3, 11), date(2023, 3, 12))


def test_regime_uses_only_prior_completed_session_and_flat_ibs_is_neutral():
    bars = _bars("2023-03-09", "2023-03-10", "2023-03-13", "2023-03-14")
    bars.loc["2023-03-10 15:45", ["high", "close"]] = 105.0
    bars.loc["2023-03-13 15:45", ["low", "close"]] = 95.0
    bars.loc["2023-03-13 10:30", ["high", "low"]] = 100.0
    strategy = DailyRegimeIbsRsi2()
    params = dict(strategy.default_params, regime_sma_len=2)
    indicators = strategy.indicators(bars, params)
    assert indicators.loc["2023-03-09":"2023-03-10", "regime"].eq(0).all()
    assert indicators.loc["2023-03-13", "regime"].eq(1).all()
    assert indicators.loc["2023-03-14", "regime"].eq(-1).all()
    assert indicators.loc["2023-03-13 10:30", "ibs"] == 0.5
    assert indicators.loc["2023-03-09 10:30", "rsi"] == 50
    assert indicators.loc["2023-03-09 12:45", "atr"] == pytest.approx(2)


@pytest.mark.parametrize("side", [1, -1])
def test_entry_stop_real_fill_and_one_trade_per_day(monkeypatch, side):
    bars = _bars("2023-03-13")
    indicators = pd.DataFrame(
        dict(regime=side, ibs=0.1 if side == 1 else 0.9, rsi=10 if side == 1 else 90, atr=2),
        index=bars.index,
    )
    bars.loc["2023-03-13 10:00", ["open", "high", "low", "close"]] = [100 + side, 101.5, 98.5, 100]
    bars.loc["2023-03-13 10:15", "low" if side == 1 else "high"] = 100 - 2 * side
    bars.loc["2023-03-13 10:30", ["open", "high", "low"]] = [100 - side, 102, 98]
    monkeypatch.setattr(DailyRegimeIbsRsi2, "indicators", lambda *args: indicators)
    strategy = DailyRegimeIbsRsi2()
    signals = strategy.generate_signals(bars, strategy.default_params)
    assert signals.iloc[:4].tolist() == [0, side, side, 0]
    assert signals.iloc[4:].eq(0).all()
    trade = backtest(bars, signals).trades.iloc[0]
    assert trade.entry_date == pd.Timestamp("2023-03-13 10:00", tz=TZ)
    assert trade.exit_date == pd.Timestamp("2023-03-13 10:30", tz=TZ)
    assert trade.entry_price == 100 + side
    assert trade.exit_price == 100 - side


def test_flatten_before_final_open_and_block_roll_sessions(monkeypatch):
    bars = _bars("2023-03-13", "2023-03-14")
    indicators = pd.DataFrame(dict(regime=1, ibs=0.1, rsi=10, atr=2), index=bars.index)
    monkeypatch.setattr(DailyRegimeIbsRsi2, "indicators", lambda *args: indicators)
    strategy = DailyRegimeIbsRsi2(RollBlackoutCalendar([date(2023, 3, 14)]))
    signals = strategy.generate_signals(bars, strategy.default_params)
    assert signals.loc["2023-03-13 15:30"] == 0
    assert signals.loc["2023-03-14"].eq(0).all()
    trades = backtest(bars, signals).trades
    assert len(trades) == 1
    assert trades.iloc[0].exit_date == pd.Timestamp("2023-03-13 15:45", tz=TZ)


@pytest.mark.parametrize("missing_time,prior_target", [("10:00", 1), ("15:45", 0)])
def test_missing_future_bar_does_not_change_earlier_targets(monkeypatch, missing_time, prior_target):
    bars = _bars("2023-03-13", "2023-03-14")
    indicators = pd.DataFrame(dict(regime=1, ibs=0.1, rsi=10, atr=2), index=bars.index)
    monkeypatch.setattr(DailyRegimeIbsRsi2, "indicators", lambda self, data, params: indicators.loc[data.index])
    strategy = DailyRegimeIbsRsi2()
    missing = pd.Timestamp(f"2023-03-13 {missing_time}", tz=TZ)
    full = strategy.generate_signals(bars, strategy.default_params)
    expected = full.loc[full.index < missing]
    assert expected.iloc[-1] == prior_target
    for subset in (bars.drop(missing), bars.loc[bars.index < missing]):
        actual = strategy.generate_signals(subset, strategy.default_params)
        pd.testing.assert_series_equal(actual.loc[actual.index < missing], expected)


def test_ibs_reversion_exits_at_next_open(monkeypatch):
    bars = _bars("2023-03-13")
    indicators = pd.DataFrame(dict(regime=1, ibs=0.1, rsi=10, atr=2), index=bars.index)
    indicators.loc["2023-03-13 10:15", "ibs"] = 0.75
    monkeypatch.setattr(DailyRegimeIbsRsi2, "indicators", lambda *args: indicators)
    strategy = DailyRegimeIbsRsi2()
    signals = strategy.generate_signals(bars, strategy.default_params)
    assert signals.iloc[:4].tolist() == [0, 1, 1, 0]
    assert backtest(bars, signals).trades.iloc[0].exit_date == pd.Timestamp("2023-03-13 10:30", tz=TZ)


def test_reject_non_rth_bars():
    bars = _bars("2023-03-13")
    bars.index -= pd.Timedelta(minutes=15)
    strategy = DailyRegimeIbsRsi2()
    with pytest.raises(ValueError, match="RTH 15m bars"):
        strategy.generate_signals(bars, strategy.default_params)
