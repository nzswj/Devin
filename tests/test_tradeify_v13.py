import numpy as np
import pytest

from mnq_factory.tradeify import Account
from mnq_factory.tradeify_v13 import (
    EXTRA_SLIPPAGE,
    OVERHEAD_PER_DAY,
    TIER_PROFILES,
    WINDOW,
    adjust_closes,
    block_indices,
    calibrated_v13,
    eod_drawdown,
    run_allocation,
    sleeve_proxy,
)


@pytest.mark.parametrize("seed", [13, 23, 37])
def test_v13_proxy_matches_raw_targets_before_extra_slippage(seed):
    pnl = calibrated_v13(seed)
    assert len(pnl) == 1758
    assert np.count_nonzero(pnl) == 936
    assert pnl.sum() == pytest.approx(26_295.09)
    assert eod_drawdown(pnl) == pytest.approx(641.41)


@pytest.mark.parametrize("tier", ["A", "B"])
def test_sleeves_match_target_annual_expectation_sharpe_and_correlation(tier):
    mnq = calibrated_v13()
    pnl = sleeve_proxy(mnq, tier, 114)
    annual_net, sharpe = TIER_PROFILES[tier]
    assert np.count_nonzero(pnl) == 936
    assert pnl.mean() * 252 == pytest.approx(annual_net)
    assert pnl.mean() / pnl.std(ddof=1) * np.sqrt(252) == pytest.approx(sharpe)
    assert np.corrcoef(mnq, pnl)[0, 1] == pytest.approx(.2)


def test_haircut_hits_positive_closes_only_and_does_not_discount_cost():
    raw = np.array([100, -50, 0])
    np.testing.assert_allclose(adjust_closes(raw, live=False), [94, -56, 0])
    np.testing.assert_allclose(adjust_closes(raw, live=True), [59, -56, 0])
    assert EXTRA_SLIPPAGE == 6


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
    result = run_allocation(accounts, {"mnq": raw}, np.arange(len(raw))[None, :], live=False)
    assert result["steady_usd_per_day"] == -OVERHEAD_PER_DAY
    assert result["bust_startup"] == result["bust_steady"] == 0
    assert result["p95_eod_dd_steady"] == 1006

    # Instead, start with four wins; the fifth in steady pays out at 80%.
    raw[4] = 0
    raw[WINDOW] = 506
    result = run_allocation(accounts, {"mnq": raw}, np.arange(len(raw))[None, :], live=False)
    assert result["steady_usd_per_day"] == pytest.approx(5 * (2500 / 2) * .8 / WINDOW - OVERHEAD_PER_DAY)


def test_one_account_bust_counts_as_a_fleet_bust_not_as_multiple_paths():
    accounts = [Account(50_000, "mnq", "MNQ", 1), Account(50_000, "mgc", "MGC", 1)]
    raw = {"mnq": np.zeros(2 * WINDOW), "mgc": np.zeros(2 * WINDOW)}
    raw["mgc"][0] = -1994
    indices = np.tile(np.arange(2 * WINDOW), (2, 1))
    indices[1, 0] = 1
    result = run_allocation(accounts, raw, indices, live=True)
    assert result["bust_startup"] == .5
    assert result["bust_steady"] == 0
