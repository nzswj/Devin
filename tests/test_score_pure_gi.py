import pandas as pd
import pytest

from mnq_factory import score_pure_gi
from mnq_factory.arbiter import RollBlackoutCalendar
from mnq_factory.backtest import Costs, backtest
from mnq_factory.calibrate_pure_gi import wide_stop_grid
from mnq_factory.metrics import summarize_results, yearly_capital


def frozen_ledger():
    return {
        "N": 20, "trials": [{"trial": n, "parameters": wide_stop_grid()[-1]} for n in range(1, 21)],
        "is_start": "2020-01-01", "is_end": "2023-12-31", "costs": vars(Costs()),
    }


def test_score_frozen_runs_once_and_partitions_at_calendar_boundary(monkeypatch, tmp_path):
    sessions = pd.to_datetime(["2023-12-28", "2023-12-29", "2024-01-02", "2026-11-26"])
    starts = sessions.repeat(3) + pd.to_timedelta([570, 575, 580] * 4, unit="min")
    prices = [1000, 1000, 1010, 1000, 1000, 995] * 2
    bars = pd.DataFrame(
        {**dict.fromkeys(("open", "high", "low", "close"), prices), "session": sessions.repeat(3)},
        index=starts.tz_localize("America/New_York"),
    )
    signals = pd.Series([1, 0, 0] * 4, index=bars.index)
    baseline = backtest(bars.iloc[:6], signals.iloc[:6])
    capital = yearly_capital(bars)
    prior = summarize_results(baseline, capital, Costs(), baseline.trades["net_pnl"] - 2 * Costs().per_side, 20)
    ledger = frozen_ledger()
    ledger["trials"][-1]["metrics"] = {**prior, "trades": 2}

    def load(path, start, end):
        assert path == tmp_path
        assert (start.isoformat(), end.isoformat()) == ("2020-01-01", "2026-11-26")
        return bars, RollBlackoutCalendar()

    calls = []

    def replay(data, targets, costs):
        calls.append(len(data))
        return backtest(data, targets, costs)

    monkeypatch.setattr(score_pure_gi, "load_databento_rth", load)
    monkeypatch.setattr(score_pure_gi, "backtest", replay)
    monkeypatch.setattr(score_pure_gi.PureGIOpeningStrategy, "generate_signals", lambda self, b, p: signals)
    scored = score_pure_gi.score_frozen(tmp_path, ledger)
    assert calls == [12]
    assert scored["full"]["trade_count"] == 4
    assert scored["full"]["oos"]["out_of_sample"]["start"] == "2024-01-02"
    assert scored["full"]["oos"]["out_of_sample"]["trade_count"] == 2
    assert scored["full"]["oos"]["pf_retention"] == pytest.approx(1)
    assert scored["gates"]["6_parameter_plateau"] == "fail"
    assert scored["gates"]["4_qc_reproduction"] == "pending"
    assert scored["full"]["total_trials"] == 20


def test_score_frozen_rejects_changed_ledger_or_incomplete_release(monkeypatch, tmp_path):
    ledger = frozen_ledger()
    ledger["trials"][-1]["parameters"]["stop_atr"] = 0.75
    with pytest.raises(ValueError, match="frozen trial 20"):
        score_pure_gi.score_frozen(tmp_path, ledger)
    release = pd.DataFrame({"session": pd.to_datetime(["2026-11-25"])})
    monkeypatch.setattr(score_pure_gi, "load_databento_rth", lambda *args: (release, RollBlackoutCalendar()))
    with pytest.raises(ValueError, match="does not reach"):
        score_pure_gi.score_frozen(tmp_path, frozen_ledger())
