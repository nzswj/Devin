import pandas as pd
import pytest

from conftest import FixedSignals, make_bars
from mnq_factory.backtest import Costs, backtest


def test_next_open_execution_dollars_and_doubled_costs(bars):
    signals = FixedSignals().generate_signals(bars, {})
    result = backtest(bars, signals)
    trades = result.trades
    assert trades["entry_date"].tolist() == list(bars.index[[1, 4]])
    assert trades["exit_date"].tolist() == list(bars.index[[2, 5]])
    assert trades["entry_price"].tolist() == [101, 200]
    assert trades["exit_price"].tolist() == [103, 200]
    assert trades["side"].tolist() == [1, -1]
    assert trades["gross_pnl"].tolist() == [4.0, 0.0]
    assert trades["cost"].tolist() == pytest.approx([2.24, 2.24])
    assert trades["net_pnl"].tolist() == pytest.approx([1.76, -2.24])
    assert result.daily_pnl.tolist() == pytest.approx([0, 0.88, 0.88, 0, -1.12, -1.12])
    stress = backtest(bars, signals, Costs().doubled())
    assert stress.trades["cost"].tolist() == pytest.approx([4.48, 4.48])
    assert stress.daily_pnl.sum() == pytest.approx(-4.96)


def test_reversal_attributes_gap_to_old_contract_and_liquidates_at_final_close():
    bars = make_bars(pd.date_range("2020-01-01", periods=3), [100, 100, 107], [100, 105, 104])
    result = backtest(bars, pd.Series([1, -1, 1], index=bars.index))
    assert result.trades["gross_pnl"].tolist() == pytest.approx([14, 6])
    assert result.daily_pnl.tolist() == pytest.approx([0, 8.88, 6.64])
    assert result.trades["net_pnl"].sum() == pytest.approx(result.daily_pnl.sum())


def test_flat_signals_and_invalid_signals(bars):
    result = backtest(bars, pd.Series(0, index=bars.index))
    assert result.trades.empty
    assert result.daily_pnl.eq(0).all()
    with pytest.raises(ValueError, match="aligned"):
        backtest(bars, pd.Series([0]))
    with pytest.raises(ValueError, match="must be -1"):
        backtest(bars, pd.Series(2, index=bars.index))
    with pytest.raises(ValueError, match="at least one tick"):
        Costs(slippage_ticks_per_side=0)
