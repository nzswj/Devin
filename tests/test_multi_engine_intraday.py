import pandas as pd
import pytest

from mnq_factory.backtest import Costs, backtest
from mnq_factory.intraday import EXCHANGE_TZ
from mnq_factory.scorecard import score
from mnq_factory.strategies import MultiEngineIntraday
from mnq_factory.strategy import get_strategy


def make_bars(days, timeframe="15m"):
    rows = []
    interval = 15 if timeframe == "15m" else 60
    for i, day in enumerate(pd.to_datetime(days)):
        base = 1000 + 25 * i
        offset = "09:30" if interval == 15 else "10:00"
        start = pd.Timestamp(f"{day.date()} {offset}", tz=EXCHANGE_TZ)
        for j in range(26 if interval == 15 else 7):
            price = base + max(0, j - (1 if interval == 15 else 0)) * 2
            rows.append((
                start + pd.Timedelta(minutes=j * interval),
                day, price, price + 2, price - 1, price + 1, 100,
            ))
    result = pd.DataFrame(rows, columns=["timestamp", "session", "open", "high", "low", "close", "volume"])
    result = result.set_index("timestamp")
    result.attrs["timeframe"] = timeframe
    return result


def orb_params():
    return dict(daily_atr_window=1, daily_ema_window=2, intraday_atr_window=1,
                orb_atr_mult=0.001, vol_k=100, pullback_ema=8, slow_ema=500,
                vwap_z=100)


def test_registered_and_empty_warmup_stays_flat():
    strategy = get_strategy("multi_engine_intraday")
    assert isinstance(strategy, MultiEngineIntraday)
    bars = make_bars(["2024-03-01"])
    result = strategy._run(bars, {})
    assert result.signals.eq(0).all()
    assert result.daily_engine_trades == {}
    assert backtest(bars, result.signals).trades.empty


@pytest.mark.parametrize("params, match", [
    ({"vwap_z": float("nan")}, "vwap_z"),
    ({"pullback_ema": 3.5}, "integer"),
    ({"pullback_ema": 25}, "shorter"),
    ({"daily_atr_window": 0}, "positive"),
    ({"not_a_parameter": 1}, "unknown"),
])
def test_rejects_invalid_params(params, match):
    with pytest.raises(ValueError, match=match):
        MultiEngineIntraday().generate_signals(make_bars(["2024-03-01"]), params)


@pytest.mark.parametrize("alter, match", [
    (lambda b: b.iloc[:0], "nonempty"),
    (lambda b: b.drop(columns="volume"), "session and volume"),
    (lambda b: b.assign(volume=-1), "nonnegative"),
    (lambda b: b.assign(session=pd.Timestamp("2024-03-02")), "Globex boundary"),
    (lambda b: b.rename(index=lambda t: t + pd.Timedelta(minutes=1)), "aligned"),
    (lambda b: b.rename(index=lambda t: t.tz_localize(None)), "timezone-aware"),
])
def test_rejects_invalid_bars(alter, match):
    with pytest.raises(ValueError, match=match):
        MultiEngineIntraday().generate_signals(alter(make_bars(["2024-03-01"])), {})


@pytest.mark.parametrize("timeframe", ["15m", "60m"])
def test_causal_targets_trade_and_score(timeframe):
    strategy = MultiEngineIntraday()
    bars = make_bars(pd.bdate_range("2024-01-02", periods=26), timeframe)
    cut = len(bars) - (16 if timeframe == "15m" else 3)
    shock = bars.copy()
    shock.loc[bars.index[cut:], ["open", "high", "low", "close", "volume"]] *= 2
    original = strategy.generate_signals(bars, orb_params())
    assert original.iloc[:cut].ne(0).any()
    pd.testing.assert_series_equal(original.iloc[:cut], strategy.generate_signals(shock, orb_params()).iloc[:cut])
    trades = backtest(bars, original).trades
    assert not trades.empty
    assert trades.entry_date.dt.date.equals(trades.exit_date.dt.date)
    assert trades.cost.eq(2 * Costs().per_side).all()
    card = score(bars, strategy, Costs(), trials=1)
    assert card.timeframe == timeframe
    assert card.metrics["plateau"]["neighbor_count"] == 80
    assert card.metrics["total_trials"] == 81
    assert card.metrics["oos"]["out_of_sample"] is not None


def test_roll_blocks_entries_and_flattens_at_first_available_open():
    strategy = MultiEngineIntraday()
    bars = make_bars(["2024-03-11", "2024-03-12", "2024-03-13", "2024-03-14", "2024-03-15", "2024-03-18"])
    wed = bars["session"].eq(pd.Timestamp("2024-03-13"))
    bars = bars.loc[~(wed & (bars.index.hour >= 11))]
    result = strategy._run(bars, orb_params())
    blackout = bars["session"].isin(pd.to_datetime(["2024-03-14", "2024-03-15"]))
    assert result.signals.loc[blackout].eq(0).all()
    trades = backtest(bars, result.signals).trades
    assert trades.iloc[0].entry_date.date() == pd.Timestamp("2024-03-13").date()
    assert trades.iloc[0].exit_date == bars.index[blackout][0]
    assert trades.entry_date.dt.day.tolist() == [13, 18]


def test_stage_tightens_from_actual_fill_and_exits_on_following_open():
    bars = make_bars(["2024-03-01", "2024-03-04", "2024-03-05"], "60m")
    fill, touch, exit_ = bars.index[-5:-2]
    bars.loc[fill, ["open", "high", "low", "close"]] = [1070, 1081, 1067, 1078]
    bars.loc[touch, ["open", "high", "low", "close"]] = [1078, 1080, 1071, 1076]
    bars.loc[exit_, ["open", "high", "low", "close"]] = [1069, 1070, 1068, 1069]
    result = MultiEngineIntraday()._run(bars, orb_params())
    assert result.active_engine.loc[fill] == "orb"
    assert result.signals.loc[touch] == 0
    trade = backtest(bars, result.signals).trades.iloc[0]
    assert (trade.entry_date, trade.entry_price) == (fill, 1070)
    assert (trade.exit_date, trade.exit_price) == (exit_, 1069)


def test_breakout_loss_halt_blocks_other_breakout_engine():
    bars = make_bars(["2024-03-01", "2024-03-04", "2024-03-05"])
    session = pd.Timestamp("2024-03-05")
    index = bars.index[bars["session"].eq(session)]
    bars.loc[index[3], ["open", "high", "low", "close"]] = [1060, 1061, 1040, 1041]
    bars.loc[index[4], ["open", "high", "low", "close"]] = [850, 1060, 849, 1059]
    params = orb_params()
    params["vol_k"] = 0.25
    result = MultiEngineIntraday()._run(bars, params)
    assert result.active_engine.loc[index[2]] == "orb"
    assert result.signals.loc[index[3]] == 0
    assert (session, "breakout") in result.halted_groups
    assert (session, "vol_expansion") not in result.daily_engine_trades


@pytest.mark.parametrize("engine, params, candle", [
    ("trend_pullback", {"pullback_ema": 3, "slow_ema": 8}, [1075, 1085, 1068, 1080]),
    ("vol_expansion", {"vol_k": 0.05}, [1052, 1063, 1051, 1062]),
    ("vwap_reversion", {"vwap_z": 0.10}, [1000, 1004, 998, 1003]),
])
def test_engines_can_claim_slot_independently(engine, params, candle):
    bars = make_bars(["2024-03-01", "2024-03-04", "2024-03-05"])
    index = bars.index[bars["session"].eq(pd.Timestamp("2024-03-05"))]
    trigger = index[6] if engine == "vwap_reversion" else index[2]
    if engine == "trend_pullback":
        bars.loc[index[:2], ["open", "high", "low", "close"]] = [1076, 1078, 1076, 1077]
    bars.loc[trigger, ["open", "high", "low", "close"]] = candle
    result = MultiEngineIntraday()._run(bars, dict(orb_params(), orb_atr_mult=100, **params))
    assert result.active_engine.loc[trigger] == engine


@pytest.mark.parametrize("timeframe, exit_time", [("15m", "12:45"), ("60m", "12:30")])
def test_exits_before_early_close(timeframe, exit_time):
    bars = make_bars(["2024-07-01", "2024-07-02", "2024-07-03"], timeframe)
    if timeframe == "60m":
        bars.index -= pd.Timedelta(minutes=30)
    result = MultiEngineIntraday()._run(bars, orb_params())
    trades = backtest(bars, result.signals).trades
    assert trades.iloc[0].exit_date == pd.Timestamp(f"2024-07-03 {exit_time}", tz=EXCHANGE_TZ)
