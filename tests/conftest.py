import pandas as pd
import pytest

from mnq_factory.strategy import Strategy


def make_bars(dates, opens, closes):
    bars = pd.DataFrame(
        {"open": opens, "close": closes, "volume": 100},
        index=pd.DatetimeIndex(dates, name="date"),
    )
    bars["high"] = bars[["open", "close"]].max(axis=1)
    bars["low"] = bars[["open", "close"]].min(axis=1)
    return bars


class FixedSignals(Strategy):
    name = "fixed"
    default_params = {}
    primary_params = ()

    def generate_signals(self, bars, params):
        return pd.Series([1, 0, 0, -1, 0, 1], index=bars.index)


@pytest.fixture
def bars():
    return make_bars(
        ["2020-01-02", "2020-01-03", "2020-01-06", "2021-01-04", "2021-01-05", "2021-01-06"],
        [100, 101, 103, 199, 200, 200],
        [100, 102, 103, 200, 200, 201],
    )
