import numpy as np
import pandas as pd
import pytest

from mnq_factory.tradeify import Account, simulate


def history(**columns):
    return pd.DataFrame(columns, index=pd.bdate_range("2020-01-01", periods=len(next(iter(columns.values())))))


def fixed(accounts, panel, **kwargs):
    return simulate(accounts, panel, paths=2, warmup=0, sessions=252, block=252, **kwargs)


def test_flex_haircut_and_intraday_touch_of_locked_floor():
    profits = [1000] * 5 + [0] * 247
    lows = [0] * 5 + [-2500] + [0] * 246
    panel = history(mnq_pnl=profits, mnq_low=lows)
    result = fixed([Account(50_000, "mnq", "MNQ", 1)], panel, replacement_fee=200)["portfolio"]
    assert result["payouts_per_year"] == 1
    assert result["mean_payout_usd"] == 1625 * .9
    assert result["busts_per_year"] == 1
    assert result["probability_any_bust_in_first_measured_year"] == 1
    assert result["payout_usd_per_day"] == pytest.approx(1625 * .9 / 252)
    assert result["after_replacement_fees_usd_per_day"] == pytest.approx((1625 * .9 - 200) / 252)


def test_flex_partial_payout_leaves_one_cent_above_the_locked_floor():
    profits = [240] * 4 + [-920, 240] + [0] * 246
    panel = history(mnq_pnl=profits, mnq_low=np.minimum(profits, 0))
    result = fixed([Account(50_000, "mnq", "MNQ", 1)], panel)["portfolio"]
    assert result["payouts_per_year"] == 1
    assert result["mean_payout_usd"] == pytest.approx(81.99 * .9)
    assert result["busts_per_year"] == 0


@pytest.mark.parametrize("size, gross_cap", [(50_000, 2500), (150_000, 4500)])
def test_flex_caps_follow_account_size_and_cycle_needs_positive_profit(size, gross_cap):
    profits = [4000] * 5 + [-6000] + [1000] * 5 + [0] * 241
    panel = history(mnq_pnl=profits, mnq_low=np.minimum(profits, 0))
    result = fixed([Account(size, "mnq", "MNQ", 1)], panel)["portfolio"]
    assert result["payouts_per_year"] == 1
    assert result["mean_payout_usd"] == gross_cap * .9
    assert result["busts_per_year"] == 0


def test_copied_accounts_share_draws_and_replacement_skips_next_twenty_sessions():
    panel = history(mnq_pnl=[-4000] * 252, mnq_low=[-4000] * 252)
    accounts = [Account(50_000, "mnq", "MNQ", 1)] * 2
    result = fixed(accounts, panel)
    assert result["accounts"][0] == result["accounts"][1]
    assert result["accounts"][0]["busts_per_year"] == 12
    assert result["portfolio"]["busts_per_year"] == 24
    assert result["portfolio"]["probability_any_bust_in_first_measured_year"] == 1
    assert result["portfolio"]["mean_payout_usd"] is None


def test_breaching_one_account_neither_drains_nor_stops_other_account():
    panel = history(mnq_pnl=[-4000] * 252, mnq_low=[-4000] * 252,
                    mgc_pnl=[1000] * 252, mgc_low=[0] * 252)
    mnq = Account(50_000, "mnq", "MNQ", 1)
    mgc = Account(50_000, "mgc", "MGC", 1)
    mixed = fixed([mnq, mgc], panel)
    assert mixed["accounts"][1] == fixed([mgc], panel)["portfolio"]
    assert mixed["portfolio"]["busts_per_year"] == mixed["accounts"][0]["busts_per_year"]


@pytest.mark.parametrize("account, close", [(Account(50_000, "mnq", "MNQ", 1), 230),
                                             (Account(150_000, "mnq", "MNQ", 1), 384)])
def test_winning_day_uses_haircut_pnl_threshold(account, close):
    panel = history(mnq_pnl=[close] * 252, mnq_low=[0] * 252)
    assert fixed([account], panel)["portfolio"]["payouts_per_year"] == 0


def test_intraday_recovery_does_not_avoid_breach_below_previous_eod_floor():
    panel = history(mnq_pnl=[1000, 1000] + [0] * 250, mnq_low=[0, -3100] + [0] * 250)
    accounts = [Account(size, "mnq", "MNQ", 1) for size in (50_000, 150_000)]
    result = fixed(accounts, panel)
    assert [account["busts_per_year"] for account in result["accounts"]] == [1, 0]


@pytest.mark.parametrize("accounts, error", [
    ([Account(50_000, "mnq", "MNQ", 7)], "MNQ contract limit"),
    ([Account(50_000, "mnq", "MNQ", 2)] * 4, "MNQ contract limit"),
    ([Account(50_000, "mgc", "MGC", 1)] * 6, "1–5"),
    ([Account(50_000, "mgc", "MGC", 21)], "starting account limit"),
    ([Account(50_000, ("mnq", "mes"), "MNQ", 1)], "exactly one"),
    ([Account(50_000, "mnq", "MNQ", 1), Account(50_000, "mes", "MES", 1)], "same product group"),
])
def test_allocation_constraints(accounts, error):
    with pytest.raises(ValueError, match=error):
        simulate(accounts, pd.DataFrame())


def test_rejects_missing_intraday_data():
    panel = history(mnq_pnl=[-1])
    with pytest.raises(ValueError, match="missing strategy columns: mnq_low"):
        simulate([Account(50_000, "mnq", "MNQ", 1)], panel)
