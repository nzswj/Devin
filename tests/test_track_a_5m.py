from datetime import date

import pandas as pd
import pytest

from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import Costs
from mnq_factory.metrics import parameter_variants
from mnq_factory.strategies.multi_engine_5m import CENTER, engine_targets, features, roll_blackouts, simulate
from mnq_factory.track_a_5m import REGISTERED_N, evaluate_release, load_period, reprice, tradeify_eod


def session():
    index = pd.date_range("2023-02-02 14:30", periods=78, freq="5min", tz="UTC")
    bars = pd.DataFrame({
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1,
        "symbol": "MNQH3", "session": pd.Timestamp("2023-02-02"),
    }, index=index)
    bars.iloc[3:6, :4] = [
        [100, 105, 100, 104],  # Opening range signal.
        [105, 115, 100, 104],  # Fill at 105; standing stop touches despite favorable high.
        [96, 105, 95, 100],    # Exit at 96, not at the touched stop (nor its stage lock).
    ]
    return bars


def test_fixed_grid_and_release_partition(tmp_path):
    assert 1 + len(parameter_variants(CENTER, tuple(CENTER))) == REGISTERED_N == 81
    path = tmp_path / "release.csv.gz"
    pd.DataFrame({
        "ts": ["2023-12-29T20:55:00Z", "2024-01-01T23:00:00Z"],
        "open": [100, 200], "high": [101, 201], "low": [99, 199], "close": [100, 200],
        "volume": [1, 1], "symbol": ["MNQH4", "MNQH4"],
    }).to_csv(path, index=False)
    assert load_period(path, date(2020, 1, 1), date(2023, 12, 31))["close"].tolist() == [100]
    holdout = load_period(path, date(2024, 1, 1), date(2026, 11, 26))
    assert holdout["session"].tolist() == [pd.Timestamp("2024-01-02")]
    assert holdout["close"].tolist() == [200]


def test_touch_exits_at_next_open_and_no_same_engine_reentry():
    bars = features(session())
    costs = Costs()
    result = simulate(bars, CENTER, RollBlackoutCalendar(), costs)
    assert len(result.trades) == 1
    fill = result.trades.iloc[0]
    assert (fill.entry_date, fill.exit_date) == (bars.index[4], bars.index[5])
    assert (fill.entry_price, fill.exit_price) == (105, 96)
    assert fill.net_pnl == pytest.approx(-18 - 2 * costs.per_side)
    assert result.daily_pnl.sum() == pytest.approx(fill.net_pnl)
    doubled = reprice(result, bars, costs.doubled())
    assert doubled.daily_pnl.sum() == pytest.approx(-18 - 4 * costs.per_side)
    assert doubled.trades.iloc[0].net_pnl == pytest.approx(doubled.daily_pnl.sum())


def test_opening_range_waits_for_three_observed_bars_when_a_bar_is_missing():
    raw = session()
    third, fourth = raw.index[3:5]
    raw.iloc[3:5, :4] = [[100, 100, 91, 93], [93, 93, 84, 85]]
    bars = features(raw.drop(raw.index[2]))
    opening = engine_targets(bars, CENTER)["opening_breakout"]
    assert opening.loc[third] == 0
    assert bars.loc[fourth, "or_low"] == 91
    assert opening.loc[fourth] == -1


def test_stop_grid_keeps_exact_tick_and_rounds_fractional_tick_outward():
    bars = features(session())
    bars["atr"] = 5.0
    bars.loc[bars.index[4], "low"] = 99.0
    variant = CENTER["stop_atr"] * 0.8
    for stop_atr, exit_bar in ((variant, 5), (variant + 1e-6, 6)):
        result = simulate(bars, dict(CENTER, stop_atr=stop_atr), RollBlackoutCalendar())
        assert result.trades.iloc[0].entry_date == bars.index[4]
        assert result.trades.iloc[0].exit_date == bars.index[exit_bar]


def test_roll_date_next_weekday_and_actual_contract_switch_block_entries():
    raw = session()
    rolls = pd.DataFrame({"ts": ["2023-02-01", "2023-02-03"], "symbol": ["MNQH3", "MNQM3"]})
    shifted = raw.set_axis(raw.index + pd.Timedelta(days=4)).assign(
        session=pd.Timestamp("2023-02-06"), symbol="MNQM3",
    )
    calendar = roll_blackouts(pd.concat([raw, shifted]), rolls)
    assert calendar.is_blackout("2023-02-02")
    assert calendar.is_blackout("2023-02-06")
    assert simulate(features(raw), CENTER, calendar).trades.empty


def test_tradeify_checks_adverse_intraday_mark_against_prior_eod_floor():
    raw = session()
    raw[["open", "high", "low", "close"]] += 2_000
    bars = features(raw)
    trades = simulate(bars, CENTER, RollBlackoutCalendar())
    # Keep all fills and their P&L unchanged, but mark a large adverse move while held.
    bars.loc[bars.index[4], "low"] = 1_000
    result = tradeify_eod(trades, bars, Costs())
    assert result["max_eod_to_eod_drawdown_usd"] == pytest.approx(20.24)
    assert result["max_drawdown_against_prior_eod_peak_usd"] == pytest.approx(2211.12)
    assert result["first_breach"] == "2023-02-02"
    assert not result["pass"]


def test_release_scorecard_renders_fixed_holdout_and_registered_trials(tmp_path):
    raw = session()
    holdout = raw.set_axis(raw.index + pd.Timedelta(days=365)).assign(symbol="MNQH4")
    prices, rolls = tmp_path / "release.csv.gz", tmp_path / "roll.csv"
    pd.concat([raw, holdout]).rename_axis("ts").drop(columns="session").to_csv(prices)
    pd.DataFrame({"ts": ["2022-12-12", "2023-12-11"], "symbol": ["MNQH3", "MNQH4"]}).to_csv(
        rolls, index=False,
    )
    card, periods = evaluate_release(prices, rolls)
    rendered = card.format_markdown()
    assert "| OOS | 2024-02-02 to 2024-02-02 | 1 |" in rendered
    assert "Input including baseline: 1; additional grid trials: 80; DSR N: 81." in rendered
    assert periods["full"]["trade_count"] == 2
