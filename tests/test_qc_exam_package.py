import csv
from datetime import date, datetime
import importlib.util
from pathlib import Path
import py_compile
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pandas as pd
import pytest

from qc_algorithm.main import (
    BREAKOUT, COMMISSION, MOMENTUM, OPENING, PULLBACK, ROLL_BLACKLIST, TICK, Bar, Bucket,
    Decision, FifteenMinuteSignals, MnqFeeModel, MnqSlippageModel, OpeningHourEodRunner,
    SingleSlotArbiter, StagedStopManager,
)
from scripts.verify_qc_reproduction import load, match, verify


ROOT = Path(__file__).resolve().parents[1]
TRADES = ROOT / "reference_data" / "trades_local_v12.csv"


def bar(minute, opening, high, low, close):
    return Bar(datetime(2020, 1, 7, 9 + minute // 60, minute % 60), "MNQH0", opening, high, low, close, 100)


def test_package_syntax(tmp_path):
    py_compile.compile(str(ROOT / "qc_algorithm/main.py"), str(tmp_path / "main.pyc"), doraise=True)


def test_lean_subclasses_initialize_their_bases(monkeypatch):
    class LeanBase:
        def __init__(self):
            self.base_initialized = True

    imports = ModuleType("AlgorithmImports")
    imports.QCAlgorithm = imports.FeeModel = imports.ImmediateFillModel = LeanBase
    imports.Futures = SimpleNamespace(Indices=SimpleNamespace(MICRO_NASDAQ_100_E_MINI="MNQ"))
    imports.Resolution = SimpleNamespace(MINUTE=object())
    imports.DataMappingMode = SimpleNamespace(OPEN_INTEREST=object())
    imports.DataNormalizationMode = SimpleNamespace(RAW=object())
    monkeypatch.setitem(sys.modules, "AlgorithmImports", imports)
    spec = importlib.util.spec_from_file_location("_qc_exam_interop", ROOT / "qc_algorithm/main.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    algorithm = module.ThreeEngineArbiter1mQC()
    assert algorithm.base_initialized
    framework_execution = object()
    algorithm.execution = framework_execution
    algorithm.live_mode = False
    algorithm.set_time_zone = algorithm.set_start_date = algorithm.set_end_date = algorithm.set_cash = lambda *args: None
    algorithm.add_future = lambda *args, **kwargs: object()
    algorithm.initialize()
    assert algorithm.execution is framework_execution
    assert module.MnqFeeModel().base_initialized
    fill_model = module.MinuteReplayFillModel(algorithm)
    assert fill_model.base_initialized
    assert fill_model.algorithm is algorithm


def test_arbiter_priority_shared_cap_window_and_blackout():
    arbiter = SingleSlotArbiter()
    day = date(2020, 1, 7)
    requests = {engine: Decision(1, 10) for engine in (OPENING, PULLBACK, BREAKOUT, MOMENTUM)}
    assert arbiter.select(day, 600, requests) == MOMENTUM
    arbiter.fill(MOMENTUM)
    assert arbiter.select(day, 600, requests) is None
    arbiter.close(20)
    assert arbiter.select(day, 600, requests) == BREAKOUT
    arbiter.fill(BREAKOUT)
    arbiter.close(20)
    assert arbiter.select(day, 630, requests) == OPENING
    assert arbiter.select(day, 631, requests) is None
    assert arbiter.select(date(2020, 1, 8), 985, requests) is None
    assert len(ROLL_BLACKLIST) == 27
    assert arbiter.select(min(ROLL_BLACKLIST), 600, requests) is None
    assert arbiter.select(day, 600, requests) == MOMENTUM
    arbiter.fill(MOMENTUM)
    arbiter.close(-.01)
    assert arbiter.select(day, 600, requests) == OPENING


def test_stage_trail_only_applies_to_next_bar_and_stop_gaps():
    manager = StagedStopManager(OPENING, 1, 100, 10)
    assert manager.on_bar(bar(30, 100, 145, 95, 144), 5) is None
    assert manager.stop == 120
    assert manager.on_bar(bar(31, 117, 150, 110, 149), 5) == 117
    short = StagedStopManager(MOMENTUM, -1, 100, 10)
    assert short.on_bar(bar(30, 100, 115, 50, 60), 4) == 110


def test_signal_bar_clocks_and_opening_breakout():
    bucket = Bucket(5)
    assert bucket.push(bar(30, 100, 101, 99, 101)) == (None, False)
    assert bucket.push(bar(31, 101, 104, 100, 103)) == (None, False)
    closed, fresh = bucket.push(bar(35, 103, 105, 103, 104))
    assert fresh and (closed.open, closed.high, closed.low, closed.close, closed.volume) == (100, 104, 99, 103, 200)
    assert not bucket.push(bar(45, 104, 108, 104, 107))[1]

    opening = OpeningHourEodRunner()
    opening.day = date(2020, 1, 7)
    opening.prior_close, opening.prior_trend, opening.prior_atr = 99, 98, 10
    opening.opening = float("nan")
    opening.or_count, opening.or_high, opening.or_low = 0, -float("inf"), float("inf")
    for _ in range(14):
        opening.atr.update(2)
    for clock in (30, 35, 40):
        assert opening.update(bar(clock, 100, 103, 100, 102), 0)[0].side == 0
    decision, atr = opening.update(bar(45, 102, 106, 102, 106), 0)
    assert decision.side == 1 and decision.risk <= 1.55 * atr < decision.risk + .25

    fifteen = FifteenMinuteSignals()
    orders, _ = fifteen.update(bar(30, 100, 103, 99, 102), 0)
    assert not any(order.side for order in orders.values())
    orders, _ = fifteen.update(bar(390, 102, 105, 101, 104), 0)
    assert orders[MOMENTUM].exit and orders[BREAKOUT].exit_if_unprofitable


def test_fee_and_slippage_match_pr39_costs():
    assert MnqFeeModel.commission(-1) == COMMISSION == .62
    assert MnqFeeModel.commission(0) == 0
    assert MnqSlippageModel().get_slippage_approximation(None, None) == TICK == .25


def test_references():
    trades = pd.read_csv(TRADES)
    daily = pd.read_csv(ROOT / "reference_data" / "daily_equity_local_v12.csv")
    assert len(trades) == 1155 and len(daily) == 1787
    assert trades.net_pnl_usd.sum() == pytest.approx(20553.16868662842)
    assert daily.daily_net_usd.sum() == pytest.approx(trades.net_pnl_usd.sum())
    assert daily.drawdown_pct.max() == pytest.approx(25.230420137)
    assert daily.cum_return_pct.iloc[-1] == pytest.approx(daily.daily_return_pct.sum())
    assert set(trades.engine) == {BREAKOUT, PULLBACK, MOMENTUM, OPENING}


def run_verifier(path):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_qc_reproduction.py"), "--local", str(TRADES), "--qc", str(path)],
        capture_output=True, text=True, check=False,
    )


def test_verifier_exact_match():
    result = run_verifier(TRADES)
    assert result.returncode == 0
    assert "Gate 4: PASS" in result.stdout


@pytest.mark.parametrize(("failure", "check"), [
    ("count", "Trade count difference"), ("profit", "Net profit difference"),
    ("direction", "Same-direction fill match"), ("empty", "Trade count difference"),
])
def test_verifier_threshold_failure(tmp_path, failure, check):
    with TRADES.open(newline="") as source:
        reader = csv.DictReader(source)
        fields, rows = reader.fieldnames, list(reader)
    if failure == "count":
        rows = rows[58:]
    elif failure == "profit":
        rows[0]["net_pnl_usd"] = "4000"
    elif failure == "direction":
        for row in rows[:116]:
            row["direction"] = "Short" if row["direction"] == "Long" else "Long"
    else:
        rows = []
    path = tmp_path / "qc.csv"
    with path.open("w", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    result = run_verifier(path)
    assert result.returncode == 1
    assert next(line for line in result.stdout.splitlines() if line.startswith(check)).endswith("FAIL")


def test_verifier_qc_aliases_one_to_one_and_bad_csv(tmp_path):
    path = tmp_path / "qc.csv"
    path.write_text('Entry Time,Exit Time,Direction,P&L,Fees\n'
                    '2020-01-05T15:00:00.0000000Z,2020-01-05T15:05:00Z,Buy,"$1,200.25",$1.24\n')
    qc = load(path)
    assert float(qc[0][2]) == 1199.01
    start, side, pnl = qc[0]
    assert match([(start - 300, -side, pnl), (start, side, pnl)], qc, 300) == (1, 1)
    path.write_text('Time,Symbol,Quantity\n')
    result = run_verifier(path)
    assert result.returncode == 1
    assert "expected a closed-trades CSV" in result.stderr


@pytest.mark.parametrize(("long", "short"), [("0", "1"), ("0.0", "1.0"), ("1", "-1"), ("1.0", "-1.0")])
def test_verifier_numeric_directions(tmp_path, long, short):
    local = tmp_path / "local.csv"
    qc = tmp_path / "qc.csv"
    rows = (
        ("2020-01-07T15:00:00Z", "2020-01-07T15:15:00Z", 80),
        ("2020-01-07T15:30:00Z", "2020-01-07T15:45:00Z", -20),
    )
    for path, directions in ((local, ("Long", "Short")), (qc, (long, short))):
        with path.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("Entry Time", "Exit Time", "Direction", "ProfitLoss"))
            for (entry, exit_time, pnl), side in zip(rows, directions):
                writer.writerow((entry, exit_time, side, pnl))
    qc_trades = load(qc)
    assert [trade[1] for trade in qc_trades] == [1, -1]
    assert verify(load(local), qc_trades, 300)
