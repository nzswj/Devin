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


@pytest.mark.parametrize("contract_column", ["symbol", "instrument_id"])
@pytest.mark.parametrize("pending", [0, 1, -1])
def test_roll_closes_at_old_close_and_books_exit_on_old_session(contract_column, pending):
    bars = make_bars(
        pd.to_datetime(["2026-06-12 20:30Z", "2026-06-12 20:45Z", "2026-06-14 22:00Z"]),
        [29685.00, 29680.50, 30100.00], [29680.25, 29677.00, 30100.00],
    )
    bars["session"] = pd.to_datetime(["2026-06-12", "2026-06-12", "2026-06-15"])
    bars[contract_column] = [1, 1, 2] if contract_column == "instrument_id" else ["MNQM6", "MNQM6", "MNQU6"]
    result = backtest(bars, pd.Series([1, pending, 0], index=bars.index))
    old_trade = result.trades.iloc[0]
    assert old_trade.exit_date == bars.index[1]
    assert old_trade.exit_price == 29677.00
    assert old_trade.gross_pnl == -7.00  # The +423-point splice contributes zero.
    assert old_trade.cost == pytest.approx(2.24)
    assert result.daily_pnl.tolist() == pytest.approx([-9.24, -2.24 if pending else 0])
    if pending:
        assert result.trades.iloc[1].entry_price == 30100.00
        assert result.trades.iloc[1].side == pending
    else:
        assert len(result.trades) == 1
    assert result.trades.net_pnl.sum() == pytest.approx(result.daily_pnl.sum())


@pytest.mark.parametrize(("side", "opening", "high", "low", "stop", "limit", "exit_price", "exit_at_stop"), [
    (1, 100, 102, 95, 95, 110, 94.75, True),
    (-1, 100, 105, 98, 105, 90, 105.25, True),
    (1, 92, 94, 91, 95, 110, 91.75, True),
    (-1, 108, 109, 107, 105, 90, 108.25, True),
    (1, 100, 110, 95, 95, 110, 94.75, True),
    (-1, 100, 105, 90, 105, 90, 105.25, True),
    (1, 100, 110, 98, 95, 110, 110, False),
    (-1, 100, 102, 90, 105, 90, 90, False),
    (1, 112, 114, 111, 95, 110, 110, False),
])
def test_resting_orders(side, opening, high, low, stop, limit, exit_price, exit_at_stop):
    bars = make_bars(pd.date_range("2026-06-10", periods=4), [100, 100, opening, 200],
                     [100, 100, opening, 200])
    bars.loc[bars.index[2], ["high", "low"]] = [high, low]
    signals = pd.Series([side, side, 0, 0], index=bars.index)
    stops = pd.Series([None, None, stop, None], index=bars.index)
    targets = pd.Series([None, None, limit, None], index=bars.index)
    result = backtest(bars, signals, stop_price=stops, target_price=targets)
    trade, = result.trades.itertuples()
    assert trade.exit_date == bars.index[2]
    assert trade.exit_price == exit_price
    assert trade.cost == pytest.approx(1.74 if exit_at_stop else 2.24)
    expected_net = side * ((exit_price + side * .25 if exit_at_stop else exit_price) - 100) * 2 - 2.24
    assert trade.net_pnl == pytest.approx(expected_net)
    assert result.daily_pnl.tolist() == pytest.approx([0, -1.12, expected_net + 1.12, 0])


def test_resting_stop_on_entry_bar_and_doubled_slippage():
    bars = make_bars(pd.date_range("2026-06-10", periods=3), [100] * 3, [100] * 3)
    bars.loc[bars.index[1], "low"] = 95
    result = backtest(bars, pd.Series([1, 0, 0], index=bars.index), Costs().doubled(),
                      stop_price=pd.Series([None, 95, None], index=bars.index))
    assert result.trades.exit_price.tolist() == [94.50]
    assert result.daily_pnl.tolist() == pytest.approx([0, -14.48, 0])


def test_resting_orders_disabled_and_invalid_levels(bars):
    signals = FixedSignals().generate_signals(bars, {})
    absent = pd.Series(float("nan"), index=bars.index)
    default = backtest(bars, signals)
    disabled = backtest(bars, signals, stop_price=absent, target_price=absent)
    pd.testing.assert_frame_equal(default.trades, disabled.trades)
    pd.testing.assert_series_equal(default.daily_pnl, disabled.daily_pnl)
    with pytest.raises(ValueError, match="stop_price must be a Series aligned"):
        backtest(bars, signals, stop_price=absent.iloc[1:])
    with pytest.raises(ValueError, match="target_price must contain positive prices"):
        backtest(bars, signals, target_price=absent.fillna(float("inf")))
    with pytest.raises(ValueError, match="symbol must identify the contract"):
        backtest(bars.assign(symbol=None), signals)
