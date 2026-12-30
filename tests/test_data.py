from datetime import date

import pandas as pd
import pytest

from conftest import make_bars
from mnq_factory import data


def test_contract_switches_detect_either_identifier_without_double_counting(bars):
    contracts = bars.assign(symbol=["MNQ.v.0"] * 3 + ["MNQZ"] * 3,
                            instrument_id=[1, 1, 2, 2, 3, 3])
    assert data.contract_switches(contracts).tolist() == [False, False, True, True, True, False]
    contracts.loc[contracts.index[3], "instrument_id"] = 3
    assert data.contract_switches(contracts).tolist() == [False, False, True, True, False, False]


@pytest.mark.parametrize("column", ["symbol", "instrument_id"])
def test_contract_switches_ignores_blank_auxiliary_identifier(bars, column):
    other = "instrument_id" if column == "symbol" else "symbol"
    contracts = bars.assign(**{column: [None, "", "  "] * 2, other: [1, 1, 1, 2, 2, 2]})
    assert data.contract_switches(contracts).tolist() == [False, False, False, True, False, False]


def test_contract_switches_rejects_partial_and_all_blank_identifiers(bars):
    with pytest.raises(ValueError, match="instrument_id must identify the contract"):
        data.contract_switches(bars.assign(symbol="MNQH6", instrument_id=[1, None, "", 1, 1, 1]))
    with pytest.raises(ValueError, match="symbol or instrument_id must identify the contract"):
        data.contract_switches(bars.assign(symbol=" ", instrument_id=None))
    assert data.contract_switches(bars) is None


def test_proxy_cutoff_mnq_priority_gap_fill_and_csv_cache(tmp_path, monkeypatch):
    nq = make_bars(["2019-05-03", "2019-05-06", "2019-05-07"], [100, 103, 109], [100, 104, 110])
    mnq = make_bars(["2019-05-03", "2019-05-06"], [98, 106], [97, 108])
    feeds = {"NQ=F": nq, "MNQ=F": mnq}
    monkeypatch.setattr(data, "_download", lambda symbol, start, end: feeds[symbol])
    start, end = date(2019, 5, 1), date(2019, 5, 8)
    result = data.fetch_bars(start, end, tmp_path)
    assert result["close"].tolist() == [100, 108, 110]
    assert result["source"].tolist() == ["NQ=F (pre-launch)", "MNQ=F", "NQ=F (gap)"]
    feeds.clear()
    pd.testing.assert_frame_equal(data.fetch_bars(start, end, tmp_path), result)


def test_empty_or_bad_history_is_rejected(bars):
    with pytest.raises(ValueError, match="nonempty"):
        data.validate_bars(bars.iloc[:0])
    with pytest.raises(ValueError, match="within the low and high"):
        data.validate_bars(bars.assign(high=1))
    with pytest.raises(ValueError, match="start <= end"):
        data.fetch_bars(date(2020, 1, 3), date(2020, 1, 2))


@pytest.mark.parametrize("column", ["open", "high", "low", "close"])
def test_missing_nullable_ohlc_price_is_rejected(bars, column):
    bars = bars.astype(dict.fromkeys(("open", "high", "low", "close"), "Float64"))
    data.validate_bars(bars)
    bars.loc[bars.index[0], column] = pd.NA
    with pytest.raises(ValueError, match="finite and positive"):
        data.validate_bars(bars)
