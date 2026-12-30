import json

import pandas as pd
import pytest

from mnq_factory import cli


@pytest.mark.parametrize("timeframe", ["5m", "15m"])
def test_cli_scores_preaggregated_local_csv(timeframe, tmp_path):
    history = tmp_path / "history.csv"
    output = tmp_path / "score.json"
    timestamps = pd.date_range("2022-01-02 18:00", periods=80, freq=f"{timeframe[:-1]}min")
    opening = pd.Series(range(1000, 1240, 3))
    pd.DataFrame({
        "timestamp": timestamps, "open": opening, "high": opening + 2,
        "low": opening - 1, "close": opening + 1, "volume": 100,
    }).to_csv(history, index=False)

    cli.main([
        "--provider", "local", "--data-file", str(history),
        "--data-timeframe", timeframe, "--timeframe", timeframe,
        "--start", "2022-01-01", "--end", "2022-01-31", "--json-out", str(output),
    ])

    card = json.loads(output.read_text())
    assert (card["timeframe"], card["bars"], card["sessions"]) == (timeframe, 80, 1)
    assert card["metrics"]["trade_count"] > 0
