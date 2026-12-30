from datetime import date
from gzip import open as gzip_open

import pandas as pd
import pytest

from mnq_factory.databento_loader import load_databento_rth


def write_release(directory, rows, rolls=""):
    with gzip_open(directory / "mnq_5m_2020_2026.csv.gz", "wt") as source:
        source.write("ts,open,high,low,close,volume,symbol\n" + rows)
    (directory / "mnq_roll_dates.csv").write_text("ts,symbol\n" + rolls, encoding="utf-8")


def test_loader_filters_et_rth_and_combines_blackout_sources(tmp_path):
    write_release(tmp_path, (
        "2023-03-10 14:25:00+00:00,100,102,99,101,5,MNQH3\n"
        "2023-03-10 14:30:00+00:00,100,102,99,101,5,MNQH3\n"
        "2023-03-10 20:55:00+00:00,100,102,99,101,5,MNQH3\n"
        "2023-03-13 13:30:00+00:00,100,102,99,101,5,MNQM3\n"
        "2023-03-14 13:30:00+00:00,100,102,99,101,5,MNQM3\n"
        "2023-03-14 20:00:00+00:00,invalid,malformed,outside,cutoff,x,MNQM3\n"
        "2024-01-02 14:30:00+00:00,invalid,malformed,holdout,data,x,MNQH4\n"
    ), "2023-03-14,MNQM3\n")

    bars, calendar = load_databento_rth(tmp_path, date(2023, 3, 10), date(2023, 3, 14))
    assert str(bars.index.tz) == "America/New_York"
    assert bars.index.strftime("%H:%M %z").tolist() == ["09:30 -0500", "15:55 -0500", "09:30 -0400", "09:30 -0400"]
    assert bars["session"].tolist() == list(pd.to_datetime(["2023-03-10"] * 2 + ["2023-03-13", "2023-03-14"]))
    assert bars["symbol"].tolist() == ["MNQH3", "MNQH3", "MNQM3", "MNQM3"]
    assert bars.attrs == {"timeframe": "5m", "instrument_switches": 1}
    assert not calendar.is_blackout(date(2023, 3, 10))
    assert calendar.is_blackout(date(2023, 3, 13))
    assert calendar.is_blackout(date(2023, 3, 14))


def test_loader_rejects_invalid_or_empty_input(tmp_path):
    row = "2023-03-13 13:30:00+00:00,100,102,99,101,5,MNQH3\n"
    write_release(tmp_path, row * 2)
    with pytest.raises(ValueError, match="unique ascending"):
        load_databento_rth(tmp_path, date(2023, 3, 13), date(2023, 3, 13))
    with pytest.raises(ValueError, match="nonempty"):
        load_databento_rth(tmp_path, date(2023, 3, 10), date(2023, 3, 10))
