import pytest

from src.domain import allocation
from src.domain.allocation import AllocationError, QuotaExhausted, QualityUnattainable, solve

from .factories import piano_rows

THRESHOLD = 0.82


def test_curve_is_deterministic_and_order_independent():
    rows = piano_rows("det", 80)
    first = allocation.option_curve(rows)
    shuffled = allocation.option_curve(list(reversed(rows)))
    assert first == shuffled
    assert [option["components"] for option in first] == [1, 2, 3, 4, 5]


def test_curve_rejects_too_few_rows():
    with pytest.raises(AllocationError):
        allocation.option_curve(piano_rows("tiny", 10))


def test_solve_requires_gate_for_every_room():
    rows = piano_rows("g", 60)
    curve = allocation.option_curve(rows)
    candidates = {"a": {"key_count": 60, "curve": curve}}
    assignment = solve(candidates, 0, 10_000, THRESHOLD)
    chosen = assignment["a"]
    assert next(o["variance_kept"] for o in curve if o["components"] == chosen) >= THRESHOLD


def test_solve_raises_when_quality_unattainable():
    # Engineered curve: no component count reaches the gate.
    curve = [{"components": k, "variance_kept": 0.5} for k in range(1, 6)]
    candidates = {"a": {"key_count": 10, "curve": curve}}
    with pytest.raises(QualityUnattainable):
        solve(candidates, 0, 1_000_000, THRESHOLD)


def test_solve_raises_when_quota_exhausted():
    curve = [{"components": k, "variance_kept": 0.9} for k in range(1, 6)]
    candidates = {"a": {"key_count": 100, "curve": curve}}
    # Cheapest feasible choice already costs 100, quota is 50.
    with pytest.raises(QuotaExhausted):
        solve(candidates, 0, 50, THRESHOLD)


def test_solve_raises_when_collected_cost_exceeds_quota():
    curve = [{"components": k, "variance_kept": 0.9} for k in range(1, 6)]
    candidates = {"a": {"key_count": 10, "curve": curve}}
    with pytest.raises(QuotaExhausted):
        solve(candidates, fixed_cost=999, quota=500, threshold=THRESHOLD)


def test_solve_max_min_prefers_the_weakest_room():
    weak = [
        {"components": 1, "variance_kept": 0.83},
        {"components": 2, "variance_kept": 0.90},
        {"components": 3, "variance_kept": 0.95},
        {"components": 4, "variance_kept": 0.98},
        {"components": 5, "variance_kept": 1.00},
    ]
    strong = [
        {"components": 1, "variance_kept": 0.90},
        {"components": 2, "variance_kept": 0.96},
        {"components": 3, "variance_kept": 0.99},
        {"components": 4, "variance_kept": 1.00},
        {"components": 5, "variance_kept": 1.00},
    ]
    # Weak room steps cost 1; strong room steps cost 3, so slack can only lift weak.
    candidates = {
        "weak": {"key_count": 1, "curve": weak},
        "strong": {"key_count": 3, "curve": strong},
    }
    # Base cost 1+3=4; quota 7 -> slack 3 -> three weak-only upgrades.
    assignment = solve(candidates, 0, 7, THRESHOLD)
    assert assignment == {"weak": 4, "strong": 1}
    weak_final = next(o["variance_kept"] for o in weak if o["components"] == assignment["weak"])
    strong_final = next(o["variance_kept"] for o in strong if o["components"] == assignment["strong"])
    assert weak_final >= strong_final
    assert sum(candidates[label]["key_count"] * k for label, k in assignment.items()) <= 7

    # Once the weak room reaches its ceiling, slack finally flows to strong.
    assert solve(candidates, 0, 11, THRESHOLD) == {"weak": 5, "strong": 2}


def test_solve_skips_steps_that_do_not_improve_variance():
    flat = [
        {"components": 1, "variance_kept": 0.90},
        {"components": 2, "variance_kept": 0.90},
        {"components": 3, "variance_kept": 0.95},
        {"components": 4, "variance_kept": 0.95},
        {"components": 5, "variance_kept": 0.95},
    ]
    candidates = {"a": {"key_count": 1, "curve": flat}}
    # The 1->2 step has no gain and dimensions cannot be skipped, so the room
    # stays at the cheapest feasible level even with ample slack.
    assignment = solve(candidates, 0, 100, THRESHOLD)
    assert assignment == {"a": 1}


def test_solve_never_exceeds_quota():
    curve = [
        {"components": 1, "variance_kept": 0.83},
        {"components": 2, "variance_kept": 0.90},
        {"components": 3, "variance_kept": 0.95},
        {"components": 4, "variance_kept": 0.98},
        {"components": 5, "variance_kept": 1.00},
    ]
    candidates = {"a": {"key_count": 10, "curve": curve}}
    assignment = solve(candidates, 0, 25, THRESHOLD)
    assert candidates["a"]["key_count"] * assignment["a"] <= 25
    assert assignment["a"] == 2
