from dataclasses import replace

import pytest

from mnq_factory.stops import StagedStopConfig, StagedStopManager, StopBarResult


@pytest.mark.parametrize("side", [1, -1])
def test_fill_anchors_r_and_two_stages(side):
    manager = StagedStopManager()
    manager.open_position(side, 105, 105 - side * 5)
    assert manager.is_active
    assert manager.side == side
    assert manager.entry_price == manager.favorable_extreme == 105
    assert manager.risk_points == 5
    assert manager.stage == 0

    def step(adverse, favorable):
        ends = sorted((105 + side * adverse, 105 + side * favorable))
        return manager.on_bar(ends[1], ends[0], sum(ends) / 2)

    assert step(-2, 4) == StopBarResult(False, 105 - side * 5, 105 - side * 5, 0, 0.8)
    assert step(-2, 5) == StopBarResult(False, 105 - side * 5, 105, 1, 1)
    assert step(1, 10) == StopBarResult(False, 105, 105 + side * 5, 2, 2)
    assert manager.stage == 2
    assert manager.active_stop == 105 + side * 5
    assert manager.favorable_extreme == 105 + side * 10
    assert step(6, 8) == StopBarResult(False, 105 + side * 5, 105 + side * 5, 2, 2)


def test_stage_two_lock_is_not_retroactive_even_if_bar_closes_past_it():
    manager = StagedStopManager()
    manager.open_position(1, 100, 95)

    assert manager.on_bar(110, 97, 101) == StopBarResult(False, 95, 105, 2, 2)
    # The next bar touches the standing stop even though it also makes a new high.
    assert manager.on_bar(120, 105, 111) == StopBarResult(True, 105, 105, 2, 2)
    assert not manager.is_active
    assert manager.favorable_extreme == 110


def test_initial_stop_precedes_favorable_observation_on_fill_bar():
    manager = StagedStopManager()
    manager.open_position(-1, 100, 105)
    assert manager.on_bar(105, 80, 100) == StopBarResult(True, 105, 105, 0, 0)
    manager.open_position(1, 200, 190)
    assert manager.entry_price == manager.favorable_extreme == 200
    assert manager.active_stop == 190


@pytest.mark.parametrize("side", [1, -1])
def test_atr_activation_ratchets_and_never_loosens(side):
    manager = StagedStopManager(StagedStopConfig(
        stage1_trigger_r=3, stage2_trigger_r=4, atr_trail_activate_r=1, atr_trail_mult=2,
    ))
    manager.open_position(side, 100, 100 - side * 4)

    def step(adverse, favorable, atr):
        ends = sorted((100 + side * adverse, 100 + side * favorable))
        return manager.on_bar(ends[1], ends[0], sum(ends) / 2, atr)

    assert step(-3, 3, 1).next_stop == 100 - side * 4
    assert step(-3, 4, 1) == StopBarResult(False, 100 - side * 4, 100 + side * 2, 0, 1)
    assert step(3, 5, 2).next_stop == 100 + side * 2
    for atr in (None, 0, -1, float("nan"), float("inf")):
        assert step(3, 6, atr).next_stop == 100 + side * 2
    assert step(3, 7, 1).next_stop == 100 + side * 5
    assert step(5, 8, 1) == StopBarResult(True, 100 + side * 5, 100 + side * 5, 0, 1.75)


@pytest.mark.parametrize(("field", "value"), [
    ("stage1_trigger_r", 0), ("stage2_trigger_r", 0.5), ("stage1_lock_r", 2),
    ("stage2_lock_r", float("inf")), ("atr_trail_mult", 0),
    ("atr_trail_mult", float("nan")), ("atr_trail_activate_r", -1),
])
def test_rejects_invalid_stop_config(field, value):
    with pytest.raises(ValueError):
        replace(StagedStopConfig(), **{field: value})


@pytest.mark.parametrize(("side", "entry", "stop"), [
    (0, 100, 95), (1, 100, 100), (-1, 100, 95), (1, float("inf"), 95),
    (-1, 100, float("nan")),
])
def test_rejects_invalid_position(side, entry, stop):
    manager = StagedStopManager()
    with pytest.raises(ValueError):
        manager.open_position(side, entry, stop)
    assert not manager.is_active


def test_reset_and_invalid_bar():
    manager = StagedStopManager()
    with pytest.raises(ValueError, match="no active"):
        manager.on_bar(110, 90, 100)
    manager.open_position(1, 100, 95)
    with pytest.raises(ValueError, match="active position"):
        manager.open_position(1, 100, 95)
    with pytest.raises(ValueError, match="close between"):
        manager.on_bar(110, 90, 120)
    assert manager.is_active and manager.active_stop == 95
    manager.reset()
    assert not manager.is_active
    assert manager.side == manager.stage == 0
    assert manager.active_stop is manager.risk_points is manager.entry_price is None
