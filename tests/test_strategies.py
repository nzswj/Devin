import pandas as pd

from conftest import make_bars
from mnq_factory.strategies import BaselineDonchian


def test_donchian_signals_with_nullable_ohlc():
    dates = pd.date_range("2020-01-01", periods=6)
    prices = [100, 101, 102, 101, 98, 99]
    bars = make_bars(dates, prices, prices).astype(
        dict.fromkeys(("open", "high", "low", "close"), "Float64")
    )
    signals = BaselineDonchian().generate_signals(bars, {"breakout": 2, "exit": 1, "ema": 2})
    pd.testing.assert_series_equal(signals, pd.Series([0, 0, 1, 0, -1, 0], index=bars.index))
