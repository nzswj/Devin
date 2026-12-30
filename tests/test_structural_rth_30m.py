import pandas as pd
import pytest

from mnq_factory.strategies.structural_rth_30m import resample_rth, roll_blackouts, simulate
from mnq_factory.structural_rth_experiment import run


def raw_day(day, periods=26, symbol="MNQH4", shift=0):
    idx = pd.date_range(f"{day} 09:30", periods=periods, freq="15min", tz="America/New_York")
    opening = [100 + shift + i * 2 for i in range(periods)]
    return pd.DataFrame({
        "open": opening, "high": [p + 2 for p in opening], "low": [p - 1 for p in opening],
        "close": [p + 1 for p in opening], "volume": 10, "symbol": symbol,
    }, index=idx.tz_convert("UTC"))


def test_rth_resample_uses_local_clock_and_drops_non_session_and_partial_holiday_bars():
    full = raw_day("2024-03-08", periods=27)
    dst = raw_day("2024-03-11")
    early = raw_day("2024-11-29", periods=15)
    bars = resample_rth(pd.concat([full, dst, early]))
    assert bars.groupby("session").size().tolist() == [13, 13, 7]
    assert bars.groupby("session").head(1).index.hour.tolist() == [14, 13, 14]
    assert bars.iloc[0][["open", "high", "low", "close", "volume"]].tolist() == [100, 104, 99, 103, 20]
    with pytest.raises(ValueError, match="incomplete RTH"):
        resample_rth(full.drop(full.index[5]))


def test_single_slot_flattens_at_session_deadline_and_skips_roll():
    raw = pd.concat([
        raw_day("2024-11-26"), raw_day("2024-11-27", symbol="MNQZ4", shift=30),
        raw_day("2024-11-28", periods=14, symbol="MNQZ4", shift=30),
        raw_day("2024-11-29", periods=14, symbol="MNQZ4", shift=30),
        raw_day("2024-12-02", symbol="MNQZ4", shift=30),
    ])
    bars = resample_rth(raw)
    rolls = pd.DataFrame({"ts": ["2024-11-27"], "symbol": ["MNQZ4"]})
    with pytest.raises(ValueError, match="unexpected RTH contract switch"):
        roll_blackouts(rolls.iloc[:0], bars)
    result, stress = simulate(
        bars, roll_blackouts(rolls, bars), {"breakout_atr": 0.1, "deviation_atr": 1.25},
    )
    entry, exit = [result.trades[col].dt.tz_convert("America/New_York") for col in ("entry_date", "exit_date")]
    assert entry.dt.normalize().equals(exit.dt.normalize())
    assert list(exit.dt.strftime("%m-%d %H:%M")) == ["11-28 12:30", "11-29 12:30", "12-02 15:30"]
    assert result.trades["side"].eq(1).all()
    assert stress.trades["cost"].tolist() == pytest.approx([4.48] * 3)
    assert stress.daily_pnl.sum() == pytest.approx(stress.trades["net_pnl"].sum())


def test_experiment_renders_v12_report_and_registers_is_grid(tmp_path):
    raw = pd.concat([raw_day(day) for day in ("2023-12-27", "2023-12-28", "2024-01-02", "2024-01-03")])
    data = tmp_path / "bars.csv.gz"
    rolls = tmp_path / "rolls.csv"
    raw.to_csv(data, index_label="ts")
    pd.DataFrame(columns=["ts", "symbol"]).to_csv(rolls, index=False)

    report = run(data, rolls)
    assert "IS (2020–2023) | OOS (2024–2026)" in report
    assert "N=9" in report
    assert "| 9 | 0.120 | 1.500 |" in report
    assert "| 4. Independent platform reproduction | pending |" in report
