import numpy as np
import pandas as pd
import pytest

from mnq_factory.tradeify import Account
from mnq_factory.tradeify_v13 import (
    EXTRA_SLIPPAGE,
    OVERHEAD_PER_DAY,
    TIER_PROFILES,
    V13_DATES,
    WINDOW,
    adjust_closes,
    block_indices,
    eod_drawdown,
    ledger_sessions,
    load_ledger,
    main,
    run_allocation,
    sleeve_proxy,
)


def raw_daily(ledger):
    return ledger.groupby("exit_date")["pnl_usd"].sum().reindex(V13_DATES, fill_value=0).to_numpy()


def test_historical_v13_ledger_matches_raw_baseline():
    ledger = load_ledger()
    pnl = raw_daily(ledger)
    assert len(pnl) == 1758
    assert len(ledger) == 936
    assert ledger["exit_date"].nunique() == 808
    assert pnl.sum() == pytest.approx(26_295.09)
    assert eod_drawdown(pnl) == pytest.approx(641.405)


@pytest.mark.parametrize("tier", ["A", "B"])
def test_sleeves_match_target_annual_expectation_sharpe_and_correlation(tier):
    ledger = load_ledger()
    mnq = raw_daily(ledger)
    pnl = sleeve_proxy(mnq, len(ledger), tier, 114)
    annual_net, sharpe = TIER_PROFILES[tier]
    assert np.count_nonzero(pnl) == 936
    assert pnl.mean() * 252 == pytest.approx(annual_net)
    assert pnl.mean() / pnl.std(ddof=1) * np.sqrt(252) == pytest.approx(sharpe)
    assert np.corrcoef(mnq, pnl)[0, 1] == pytest.approx(.2)


def test_integer_ledger_pnl_can_generate_synthetic_sleeve():
    mnq = raw_daily(load_ledger()).astype(int)
    pnl = sleeve_proxy(mnq, 936, "B", 114)
    annual_net, sharpe = TIER_PROFILES["B"]
    assert pnl.mean() * 252 == pytest.approx(annual_net)
    assert pnl.mean() / pnl.std(ddof=1) * np.sqrt(252) == pytest.approx(sharpe)
    assert np.corrcoef(mnq, pnl)[0, 1] == pytest.approx(.2)


def test_sparse_ledger_fails_without_writing_invalid_json(tmp_path, monkeypatch, capsys):
    active = np.random.default_rng(114).choice(len(V13_DATES), 5, replace=False)
    path = tmp_path / "sparse.csv"
    pd.DataFrame({
        "exit_date": V13_DATES[active].strftime("%Y%m%d"),
        "exit_hm": 900,
        "pnl_usd": [100, -50, 20, 100, -50],
        "mae_usd": 50,
    }).to_csv(path, index=False)
    monkeypatch.setattr("sys.argv", ["tradeify_v13", "--ledger", str(path)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "exceed the variance budget" in output.err


def test_haircut_hits_positive_closes_only_and_does_not_discount_cost():
    raw = np.array([100, -50, 0])
    np.testing.assert_allclose(adjust_closes(raw, live=False), [94, -56, 0])
    np.testing.assert_allclose(adjust_closes(raw, live=True), [59, -56, 0])
    assert EXTRA_SLIPPAGE == 6


def test_ledger_haircuts_per_close_and_carries_intraday_adverse_excursion(tmp_path):
    path = tmp_path / "trades.csv"
    pd.DataFrame({
        "exit_date": [20200102] * 3,
        "exit_hm": [901, 900, 902],
        "pnl_usd": [-50, 100, 0],
        "mae_usd": [100, 10, 0],
    }).to_csv(path, index=False)
    close, low = ledger_sessions(load_ledger(path), live=True)
    assert close[0] == pytest.approx(59 - 56 - 6)
    assert low[0] == pytest.approx(59 - 100 - 3 - 6)
    assert (close[1:] == 0).all() and (low[1:] == 0).all()


def test_moving_block_bootstrap_has_300_paths_of_each_length():
    indices = block_indices(1758)
    assert indices.shape == (600, 2 * WINDOW)
    assert indices.min() >= 0 and indices.max() < 1758
    for rows, block in [(indices[:300], 60), (indices[300:], 120)]:
        diffs = np.diff(rows, axis=1)
        assert (diffs[:, np.arange(1, 2 * WINDOW) % block != 0] == 1).all()
        assert (diffs[:, block - 1::block] != 1).any()
    np.testing.assert_array_equal(indices, block_indices(1758))


def test_base_payout_split_overhead_and_startup_account_balance_carry_into_steady():
    accounts = [Account(50_000, "mnq", "MNQ", 1)] * 5
    # Five wins in startup, same close on each copy, none in steady.
    raw = np.zeros(2 * WINDOW)
    raw[:5] = 506
    raw[WINDOW] = -1000
    def run():
        pnl = adjust_closes(raw, live=False)
        return run_allocation(accounts, {"mnq": (pnl, np.minimum(0, pnl))}, np.arange(len(raw))[None, :])

    result = run()
    assert result["steady_usd_per_day"] == -OVERHEAD_PER_DAY
    assert result["bust_startup"] == result["bust_steady"] == 0
    assert result["p95_eod_dd_steady"] == 1006

    # Instead, start with four wins; the fifth in steady pays out at 80%.
    raw[4] = 0
    raw[WINDOW] = 506
    result = run()
    assert result["steady_usd_per_day"] == pytest.approx(5 * (2500 - 100 - 1500) * .8 / WINDOW - OVERHEAD_PER_DAY)


def test_one_account_bust_counts_as_a_fleet_bust_not_as_multiple_paths():
    accounts = [Account(50_000, "mnq", "MNQ", 1), Account(50_000, "mgc", "MGC", 1)]
    raw = {"mnq": np.zeros(2 * WINDOW), "mgc": np.zeros(2 * WINDOW)}
    raw["mgc"][0] = -1994
    indices = np.tile(np.arange(2 * WINDOW), (2, 1))
    indices[1, 0] = 1
    pnl = {key: adjust_closes(value, live=True) for key, value in raw.items()}
    result = run_allocation(accounts, {key: (value, np.minimum(0, value)) for key, value in pnl.items()}, indices)
    assert result["bust_startup"] == .5
    assert result["bust_steady"] == 0


def test_steady_drawdown_carries_peak_from_startup_window():
    pnl = np.zeros(2 * WINDOW)
    pnl[0], pnl[WINDOW - 1], pnl[WINDOW] = 1000, -600, -950
    accounts = [Account(50_000, "mnq", "MNQ", 1)]
    result = run_allocation(accounts, {"mnq": (pnl, np.minimum(0, pnl))}, np.arange(len(pnl))[None, :])
    assert result["p95_eod_dd_startup"] == 600
    assert result["p95_eod_dd_steady"] == 1550


def test_v08_first_payout_requires_trailing_floor_lock():
    accounts = [Account(50_000, "mnq", "MNQ", 1)]
    pnl = np.zeros(2 * WINDOW)
    pnl[WINDOW:WINDOW + 5] = 400
    indices = np.arange(len(pnl))[None, :]
    no_payout = run_allocation(accounts, {"mnq": (pnl, np.minimum(0, pnl))}, indices)
    assert no_payout["steady_usd_per_day"] == -OVERHEAD_PER_DAY
    pnl[WINDOW + 5] = 100
    payout = run_allocation(accounts, {"mnq": (pnl, np.minimum(0, pnl))}, indices)
    assert payout["steady_usd_per_day"] == pytest.approx(500 * .8 / WINDOW - OVERHEAD_PER_DAY)
