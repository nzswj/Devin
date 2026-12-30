import pandas as pd
import pytest

from mnq_factory.backtest import Costs, backtest
from mnq_factory.metrics import calculate_metrics, parameter_variants
from mnq_factory.strategies.vol_channel_breakout import VolChannelBreakout
from mnq_factory.strategy import get_strategy


STRATEGY = VolChannelBreakout()
SESSIONS = pd.bdate_range("2022-01-03", periods=54)


def make_session(day, rows):
    return [
        (pd.Timestamp(f"{day:%Y-%m-%d} {clock}", tz="America/New_York").tz_convert("UTC"),
         day, opening, high, low, close, 100)
        for clock, opening, high, low, close in rows
    ]


def make_bars(*sessions, warmup=50, prior_close=100, dates=SESSIONS):
    rows = []
    for i, day in enumerate(dates[:warmup]):
        close = prior_close if i == warmup - 1 else 100
        rows.extend(make_session(day, [("09:30", 100, 105, 95, close)]))
    for day, session in zip(dates[warmup:], sessions):
        rows.extend(make_session(day, session))
    bars = pd.DataFrame(
        rows, columns=["timestamp", "session", "open", "high", "low", "close", "volume"],
    ).set_index("timestamp")
    bars.attrs["timeframe"] = "15m"
    return bars


def signals(bars, **overrides):
    return STRATEGY.generate_signals(bars, dict(STRATEGY.default_params, **overrides))


@pytest.mark.parametrize(("boundary", "breach", "side"), [(106, 106.25, 1), (92, 91.75, -1)])
def test_channel_is_asymmetric_and_anchored_to_rth_open(boundary, breach, side):
    bars = make_bars([
        ("08:00", 130, 131, 129, 130),
        ("09:30", 100, max(100, boundary), min(100, boundary), boundary),
        ("09:45", boundary, max(boundary, breach), min(boundary, breach), breach),
    ], warmup=14)
    assert signals(bars, use_daily_ema_filter=0).iloc[-3:].tolist() == [0, 0, side]


@pytest.mark.parametrize(("prior_close", "breakout", "side"), [(101, 107, 1), (99, 91, -1)])
def test_daily_filter_uses_completed_session_and_can_be_disabled(prior_close, breakout, side):
    opposite = 91 if side == 1 else 107
    for close, expected in [(breakout, side), (opposite, 0)]:
        opening_bar = ("09:30", 100, max(100, close), min(100, close), close)
        bars = make_bars([opening_bar, ("15:45", 100, 300, 1, 100 - 70 * side)],
                         prior_close=prior_close)
        prefix = bars.iloc[:-1]
        assert signals(bars).iloc[-2] == expected
        assert signals(prefix).iloc[-1] == expected
        assert signals(bars, use_daily_ema_filter=0).iloc[-2] == (1 if close > 100 else -1)


def test_requires_prior_atr_and_full_ema_warmup():
    breakout = [("09:30", 100, 107, 100, 107)]
    assert not signals(make_bars(breakout, warmup=13), use_daily_ema_filter=0).any()
    bars = make_bars(breakout, warmup=49, prior_close=101)
    assert not signals(bars).any()
    assert signals(bars, use_daily_ema_filter=0).iloc[-1] == 1


def test_atr_includes_session_gaps_and_uses_wilder_smoothing():
    bars = make_bars(
        [("09:30", 118, 120, 116, 118)],  # TR = 20 vs. previous close of 100; ATR(2) = 15
        [("09:30", 118, 123, 113, 118)],  # TR = 10; ATR(2) = 12.5
        [("09:30", 118, 125.5, 118, 125.5), ("09:45", 125.5, 125.75, 125.5, 125.75)],
        warmup=1,
    )
    assert signals(bars, atr_window=2, use_daily_ema_filter=0).iloc[-2:].tolist() == [0, 1]


def test_entry_window_and_forced_flat_fill_in_et_across_dst():
    bars = make_bars([
        ("09:15", 100, 110, 100, 110),
        ("09:30", 100, 101, 100, 100),
        ("14:45", 100, 107, 100, 107),
        ("15:00", 108, 109, 107, 108),
        ("15:30", 108, 109, 107, 108),
        ("15:45", 110, 111, 110, 110),
    ], [
        ("09:30", 100, 101, 100, 100),
        ("15:00", 100, 110, 100, 110),
        ("15:15", 110, 111, 110, 111),
        ("15:30", 111, 112, 111, 112),
        ("15:45", 112, 113, 112, 113),
    ])
    targets = signals(bars, use_daily_ema_filter=0)
    assert targets.iloc[-11:].tolist() == [0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0]
    trades = backtest(bars, targets).trades
    assert trades.entry_date.dt.strftime("%H:%M").tolist() == ["19:00"]
    assert trades.exit_date.dt.strftime("%H:%M").tolist() == ["19:45"]
    assert trades.exit_date.dt.tz_convert("America/New_York").dt.strftime("%H:%M").tolist() == ["15:45"]
    assert trades.exit_price.tolist() == [110]


@pytest.mark.parametrize(("early_date", "next_date"), [
    ("2024-01-15", "2024-01-16"),  # MLK Day
    ("2024-02-19", "2024-02-20"),  # Presidents' Day
    ("2024-05-27", "2024-05-28"),  # Memorial Day
    ("2022-06-20", "2022-06-21"),  # Juneteenth observed
    ("2024-06-19", "2024-06-20"),  # Juneteenth
    ("2021-07-05", "2021-07-06"),  # Independence Day observed
    ("2024-07-04", "2024-07-05"),  # Independence Day
    ("2024-09-02", "2024-09-03"),  # Labor Day
    ("2022-11-24", "2022-11-25"),  # Thanksgiving Day
    ("2022-11-25", "2022-11-28"),
    ("2024-07-03", "2024-07-05"),
    ("2024-12-24", "2024-12-26"),
])
@pytest.mark.parametrize("enter_before_cutoff", [True, False])
def test_early_close_flattens_and_rejects_late_entries_causally(early_date, next_date, enter_before_cutoff):
    pre_cutoff_close = 107 if enter_before_cutoff else 100
    warmup_dates = pd.bdate_range(end=pd.Timestamp(early_date) - pd.offsets.BDay(), periods=14)
    warmup = make_bars(warmup=14, dates=warmup_dates)
    early = make_session(pd.Timestamp(early_date), [
        ("09:30", 100, 101, 100, 100),
        ("11:45", 100, pre_cutoff_close, 100, pre_cutoff_close),
        ("12:00", pre_cutoff_close, 107, pre_cutoff_close, 107),
        ("12:15", 107, 108, 107, 108),
        ("12:30", 108, 109, 108, 108),
        ("12:45", 109, 110, 109, 109),
    ])
    reopened = make_session(pd.Timestamp(next_date), [
        ("09:30", 109, 110, 109, 109),
        ("09:45", 109, 110, 109, 109),
    ])
    holiday_bars = pd.DataFrame(early + reopened, columns=["timestamp", *warmup.columns])
    bars = pd.concat([warmup, holiday_bars.set_index("timestamp")])

    targets = signals(bars, use_daily_ema_filter=0)
    active = int(enter_before_cutoff)
    assert targets.iloc[len(warmup):].tolist() == [0, active, active, active, 0, 0, 0, 0]
    for k in range(len(warmup) + 1, len(bars)):
        pd.testing.assert_series_equal(
            signals(bars.iloc[:k], use_daily_ema_filter=0), targets.iloc[:k],
        )

    trades = backtest(bars, targets).trades
    assert len(trades) == active
    if enter_before_cutoff:
        trade = trades.iloc[0]
        assert trade.entry_date == early[2][0]  # 12:00 ET
        assert trade.exit_date == early[-1][0]  # 12:45 ET
        assert trade.exit_price == 109


@pytest.mark.parametrize(("side", "opening", "breakout", "high", "low"), [
    (1, 120, 107, 121, 110),  # stop only
    (1, 120, 107, 140, 119),  # target only
    (1, 120, 107, 140, 110),  # both: stop checked before target; both signal a next-open exit
    (-1, 80, 91, 90, 79),
    (-1, 80, 91, 81, 60),
    (-1, 80, 91, 90, 60),
])
def test_stop_and_target_use_actual_entry_open_then_exit_at_next_open(side, opening, breakout, high, low):
    exit_open = opening - 4 * side
    bars = make_bars([
        ("09:30", 100, max(100, breakout), min(100, breakout), breakout),
        ("09:45", opening, high, low, opening),
        ("10:00", exit_open, exit_open, exit_open, exit_open),
    ], warmup=14)
    targets = signals(bars, use_daily_ema_filter=0)
    assert targets.iloc[-3:-1].tolist() == [side, 0]
    trade = backtest(bars, targets).trades.iloc[0]
    assert (trade.entry_price, trade.exit_price) == (opening, exit_open)
    assert (trade.entry_date, trade.exit_date) == (bars.index[-2], bars.index[-1])


@pytest.mark.parametrize("roll_clock", ["10:00", "10:07"])
def test_roll_reopens_with_stops_and_targets_based_on_new_contract_open(roll_clock):
    bars = make_bars([
        ("09:30", 100, 107, 100, 107),
        ("09:45", 107, 108, 106, 107),
        (roll_clock, 200, 201, 199, 200),
        ("10:15", 200, 221, 199, 220),
        ("10:30", 219, 220, 218, 219),
    ], warmup=14)
    bars["symbol"] = "old"
    bars.loc[bars.index[-3]:, "symbol"] = "new"
    targets = signals(bars, use_daily_ema_filter=0)
    assert targets.iloc[-5:].tolist() == [1, 1, 1, 0, 1]
    trades = backtest(bars, targets).trades
    assert trades.entry_price.tolist() == [107, 200]
    assert trades.exit_date.tolist() == list(bars.index[[-4, -1]])
    assert trades.exit_price.tolist() == [107, 219]


def test_plateau_grid_and_trial_accounting():
    assert isinstance(get_strategy(STRATEGY.name), VolChannelBreakout)
    params = STRATEGY.default_params
    assert STRATEGY.primary_params == ("k_long", "k_short", "sl_mult", "tp_mult")
    variants = parameter_variants(params, STRATEGY.primary_params)
    assert len(variants) == len({tuple(sorted(variant.items())) for variant in variants}) == 3**4 - 1
    assert params not in variants
    for key in STRATEGY.primary_params:
        assert sorted({variant[key] for variant in variants}) == pytest.approx(
            [params[key] * 0.8, params[key], params[key] * 1.2]
        )
    bars = make_bars([
        ("09:30", 100, 107, 100, 107), ("09:45", 108, 109, 107, 108),
        ("15:30", 110, 111, 109, 110), ("15:45", 110, 111, 109, 110),
    ], prior_close=101)
    metrics = calculate_metrics(bars, STRATEGY, Costs(), trials=7)
    assert metrics["trade_count"] == 1
    assert metrics["registered_trials"] == 7
    assert metrics["plateau"]["neighbor_count"] == 80
    assert metrics["total_trials"] == 87


def test_rejects_wrong_timeframe_and_parameters():
    bars = make_bars([("09:30", 100, 107, 100, 107)], warmup=14)
    with pytest.raises(ValueError, match="15m intraday"):
        signals(bars.drop(columns="session"))
    with pytest.raises(ValueError, match="atr_window"):
        signals(bars, atr_window=0)
    with pytest.raises(ValueError, match="use_daily_ema_filter"):
        signals(bars, use_daily_ema_filter=2)
