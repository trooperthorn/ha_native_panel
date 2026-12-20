"""The measured-height send gate (GUI-DESIGN.md 6.3, E21)."""

import pytest

from hapanel.engine.present.measure import MEASURE_EPSILON, WIDTH_EPSILON, HeightGate


def test_first_measurement_is_sent_and_a_repeat_is_not() -> None:
    gate = HeightGate(4)
    assert gate.should_send("a", 300.0, 80.0)
    assert not gate.should_send("a", 300.0, 80.0)


def test_height_rule_is_one_pixel_or_more() -> None:
    gate = HeightGate(4)
    assert gate.should_send("a", 300.0, 80.0)
    assert not gate.should_send("a", 300.0, 80.0 + MEASURE_EPSILON - 0.01)
    assert gate.should_send("a", 300.0, 80.0 + MEASURE_EPSILON)
    assert not gate.should_send("a", 300.0, 80.0 + MEASURE_EPSILON + 0.5)  # against the last sent
    assert gate.should_send("a", 300.0, 78.0)  # shrinking counts too


def test_width_rule_is_more_than_the_epsilon() -> None:
    gate = HeightGate(4)
    assert gate.should_send("a", 300.0, 80.0)
    assert not gate.should_send("a", 300.0 + WIDTH_EPSILON, 80.0)
    assert gate.should_send("a", 300.0 + WIDTH_EPSILON + 0.1, 80.0)


def test_paths_are_independent() -> None:
    gate = HeightGate(4)
    assert gate.should_send("a", 300.0, 80.0)
    assert gate.should_send("b", 300.0, 80.0)
    assert not gate.should_send("a", 300.0, 80.0)


def test_the_gate_is_bounded_and_clears_when_full() -> None:
    gate = HeightGate(2)
    for path in ("a", "b", "c", "d", "e"):
        assert gate.should_send(path, 300.0, 80.0)
        assert len(gate) <= 2
    assert gate.should_send("a", 300.0, 80.0)  # forgotten, so sent once more
    assert not gate.should_send("a", 300.0, 80.0)


def test_a_known_path_never_clears_a_full_gate() -> None:
    gate = HeightGate(2)
    gate.should_send("a", 300.0, 80.0)
    gate.should_send("b", 300.0, 80.0)
    assert gate.should_send("a", 300.0, 90.0)
    assert not gate.should_send("b", 300.0, 80.0)


def test_reset_forgets_everything() -> None:
    gate = HeightGate(4)
    gate.should_send("a", 300.0, 80.0)
    gate.reset()
    assert len(gate) == 0
    assert gate.should_send("a", 300.0, 80.0)


def test_max_paths_must_be_positive() -> None:
    with pytest.raises(ValueError):
        HeightGate(0)
