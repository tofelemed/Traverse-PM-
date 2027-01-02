"""Failure-mode signature matching (plan 8.2, UCS §6.7.2): the formula on reference cases."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pmp.diagnostics import (
    Detection,
    Direction,
    Doer,
    LibraryError,
    MachineState,
    ModeCoverage,
    ModeSpec,
    Need,
    Reading,
    Symptom,
    SymptomResult,
    Task,
    WorkDetails,
    agreement,
    check_mode,
    coverage,
    largest_deviation,
    likely_cause,
    match_mode,
    rank,
    task_from,
    task_to_dict,
)

UP, DOWN, ANY = Direction.UP, Direction.DOWN, Direction.ANY


@pytest.mark.parametrize(
    ("z", "direction", "expected"),
    [
        (3.1, UP, 1.0),  # capped at 1
        (1.5, UP, 0.5),
        (-1.5, UP, 0.0),  # the opposite direction counts nothing
        (-1.5, DOWN, 0.5),
        (-1.4, ANY, 1.4 / 3),
        (0.0, ANY, 0.0),
    ],
)
def test_agreement_follows_ucs_6_7_2(z: float, direction: Direction, expected: float) -> None:
    assert agreement(z, direction) == pytest.approx(expected)


# Wireframe 04: thrust bearing degradation, its thrust pad sensor excluded.
THRUST = ModeSpec(
    "thrust_bearing_degradation",
    "Thrust bearing degradation",
    (
        Symptom("de_bearing_temp", UP, 2),
        Symptom("axial_displacement", UP, 3),
        Symptom("lube_oil_supply_temp", ANY, 1),
        Symptom("thrust_pad_temp", UP, 3),
    ),
)


def test_an_excluded_sensor_is_not_evaluated_and_leaves_both_sums() -> None:
    readings = {
        "de_bearing_temp": Reading(3.1, True),
        "axial_displacement": Reading(2.0, True),
        "lube_oil_supply_temp": Reading(1.4, True),
        "thrust_pad_temp": Reading(4.0, False),  # excluded (UC-14)
    }
    match = match_mode(THRUST, readings)
    # 100 x (2 x 1 + 3 x 2/3 + 1 x 1.4/3) / (2 + 3 + 1)
    assert match.score == pytest.approx(100 * (2 + 2 + 1.4 / 3) / 6)
    assert (match.evaluated_weight, match.total_weight) == (6, 9)
    assert not match.insufficient  # 6 of 9 is over half
    assert [s.result for s in match.symptoms] == [
        SymptomResult.MATCH,
        SymptomResult.MATCH,
        SymptomResult.PARTIAL,
        SymptomResult.NOT_EVALUATED,
    ]


def test_less_than_half_the_weight_is_insufficient_evidence() -> None:
    readings = {"de_bearing_temp": Reading(3.0, True), "lube_oil_supply_temp": Reading(3.0, True)}
    match = match_mode(THRUST, readings)  # 3 of 9 evaluated
    assert match.insufficient
    assert match.score == pytest.approx(100.0)  # computed, but shown as insufficient


def test_each_sensor_uses_its_own_warning_limit_as_z_ref() -> None:
    mode = ModeSpec("m", "M", (Symptom("a", UP, 1),))
    assert match_mode(mode, {"a": Reading(2.0, True, z_ref=4.0)}).score == pytest.approx(50.0)


def test_modes_rank_by_score_with_insufficient_evidence_last() -> None:
    a = ModeSpec("a", "A", (Symptom("x", UP, 1),))
    b = ModeSpec("b", "B", (Symptom("x", ANY, 1),))
    c = ModeSpec("c", "C", (Symptom("x", UP, 1), Symptom("y", UP, 5)))
    readings = {"x": Reading(-3.0, True)}
    ranked = rank([match_mode(m, readings) for m in (a, b, c)])
    assert [m.spec.code for m in ranked] == ["b", "a", "c"]  # c: 1 of 6 evaluated


def _cause(readings: dict[str, Reading], *modes: ModeSpec) -> tuple[str, bool, bool] | None:
    found = likely_cause(
        rank([match_mode(m, readings) for m in modes]), largest_deviation(readings)
    )
    if found is None:
        return None
    return found.match.spec.code, found.confirmed, found.explains_largest


def test_a_cause_is_named_only_with_a_clear_symptom() -> None:
    fouling = ModeSpec("fouling", "Fouling", (Symptom("flow", DOWN, 1), Symptom("dp", UP, 1)))
    # nothing past 3 sigma in the expected direction: no clear match, whatever the score
    assert _cause({"flow": Reading(-2.9, True), "dp": Reading(2.9, True)}, fouling) is None
    assert _cause({"flow": Reading(9.0, True), "dp": Reading(0.1, True)}, fouling) is None
    assert _cause({"flow": Reading(-9.0, False), "dp": Reading(0.1, True)}, fouling) is None
    assert _cause({}, fouling) is None
    assert _cause({"flow": Reading(-3.0, True), "dp": Reading(0.1, True)}, fouling) == (
        "fouling",
        True,
        True,
    )
    # the largest deviation is somewhere else, and the page says so
    readings = {"flow": Reading(-3.5, True), "dp": Reading(0.1, True), "temp": Reading(8.0, True)}
    assert _cause(readings, fouling) == ("fouling", True, False)


def test_modes_the_readings_cannot_tell_apart_are_both_named() -> None:
    def named(*modes: ModeSpec, **z: float) -> tuple[str, list[str]]:
        readings = {role: Reading(value, True) for role, value in z.items()}
        cause = likely_cause(rank([match_mode(m, readings) for m in modes]), None)
        assert cause is not None
        return cause.match.spec.name, [m.spec.name for m in cause.equal]

    wear = ModeSpec("wear", "Wear", (Symptom("flow", DOWN, 1), Symptom("vibration", UP, 1)))
    blocked = ModeSpec("blocked", "Blockage", (Symptom("flow", DOWN, 1), Symptom("dp", UP, 1)))
    assert named(wear, blocked, flow=-6.0, vibration=0.0, dp=0.0) == ("Blockage", ["Wear"])
    assert named(wear, blocked, flow=-6.0, vibration=4.0, dp=0.0) == ("Wear", [])


def test_a_possible_cause_comes_before_one_that_explains_less() -> None:
    """A bearing fault on a machine without vibration sensors must not read "misalignment"."""
    bearing = ModeSpec(
        "bearing", "Bearing wear", (Symptom("bearing_temp", UP, 2), Symptom("vibration", UP, 3))
    )
    other = ModeSpec(
        "other", "Other", (Symptom("bearing_temp", UP, 1), Symptom("motor_current", UP, 3))
    )
    readings = {"bearing_temp": Reading(12.0, True), "motor_current": Reading(0.2, True)}
    first, second = rank([match_mode(m, readings) for m in (other, bearing)])
    assert (first.spec.code, first.insufficient, first.not_measured) == (
        "bearing",
        True,
        ("vibration",),
    )
    assert second.score == pytest.approx(100 * (1 + 3 * 0.2 / 3) / 4)
    assert _cause(readings, other, bearing) == ("bearing", False, True)


def test_too_little_evidence_comes_behind_a_mode_that_accounts_for_what_is_seen() -> None:
    wear = ModeSpec("wear", "Wear", (Symptom("vib", UP, 3), Symptom("temp", UP, 2)))
    flow = ModeSpec("flow", "Flow", (Symptom("vib", UP, 1), Symptom("pressure", DOWN, 3)))
    readings = {"vib": Reading(6.0, True), "temp": Reading(1.0, True)}
    first, second = rank([match_mode(m, readings) for m in (flow, wear)])
    assert (first.spec.code, first.insufficient) == ("wear", False)
    assert (second.score, second.insufficient) == (100.0, True)
    # but not behind one that leaves most of it unexplained
    readings = {**readings, "vib": Reading(60.0, True), "other": Reading(3.0, True)}
    small = ModeSpec("small", "Small", (Symptom("other", UP, 1),))
    assert _cause(readings, small, flow) == ("flow", False, True)


def test_an_equal_score_ranks_the_mode_with_more_matched_evidence_first() -> None:
    small = ModeSpec("a_small", "A small", (Symptom("x", UP, 1),))
    large = ModeSpec("b_large", "B large", (Symptom("x", UP, 1), Symptom("y", UP, 3)))
    readings = {"x": Reading(4.0, True), "y": Reading(4.0, True)}
    ranked = rank([match_mode(m, readings) for m in (small, large)])
    assert [m.score for m in ranked] == [100.0, 100.0]
    assert [m.spec.code for m in ranked] == ["b_large", "a_small"]


def test_what_a_mode_leaves_unexplained_puts_it_behind() -> None:
    """Late in a fault every shared symptom is at its limit, so the scores are equal."""
    thrust = ModeSpec("thrust", "Thrust", (Symptom("pad", UP, 3), Symptom("axial", UP, 3)))
    shaft = ModeSpec("shaft", "Shaft", (Symptom("vib_x", UP, 1), Symptom("vib_y", UP, 1)))
    readings = {
        "pad": Reading(90.0, True),
        "axial": Reading(90.0, True),
        "vib_x": Reading(9.0, True),
        "vib_y": Reading(9.0, True),
        "speed": Reading(1.4, True),  # under half its limit: nothing to explain
        "flow": Reading(-60.0, False),  # excluded sensors say nothing
    }
    first, second = rank([match_mode(m, readings) for m in (shaft, thrust)])
    assert (first.score, second.score) == (100.0, 100.0)
    assert first.spec.code == "thrust"
    assert first.explained == pytest.approx(180 / 198)
    assert second.explained == pytest.approx(18 / 198)


def test_without_a_deviation_nothing_is_left_unexplained() -> None:
    assert match_mode(THRUST, {"de_bearing_temp": Reading(0.3, True)}).explained == 1.0


def test_a_symptom_moving_the_wrong_way_explains_nothing() -> None:
    mode = ModeSpec("m", "M", (Symptom("a", UP, 1), Symptom("b", UP, 1)))
    match = match_mode(mode, {"a": Reading(-6.0, True), "b": Reading(6.0, True)})
    assert match.explained == pytest.approx(0.5)


def test_a_mode_needs_known_roles_and_positive_weights() -> None:
    bad = ModeSpec(
        "Bad Code",
        " ",
        (Symptom("nope", UP, 0), Symptom("nope", UP, 1)),
        tasks=(Task(""),),
    )
    with pytest.raises(LibraryError) as found:
        check_mode(bad, ["de_bearing_temp"])
    message = str(found.value)
    for part in (
        "lower-case letters",
        "The name is required",
        "no role 'nope'",
        "used twice",
        "weight must be above 0",
        "A task cannot be empty",
    ):
        assert part in message
    only_extra = ModeSpec("m", "M", (Symptom("a", UP, 1, Need.EXTRA),))
    with pytest.raises(LibraryError, match="not extra"):
        check_mode(only_extra, ["a"])


SHAFTS = ModeSpec(
    "misalignment",
    "Misalignment",
    (
        Symptom("vibration", UP, 2),
        Symptom("bearing_temp", UP, 1),
        Symptom("vibration_2x", UP, 2, Need.EXTRA),
        Symptom("axial_vibration", UP, 1, Need.EXTRA),
    ),
)
ROTOR = ModeSpec(
    "imbalance",
    "Imbalance",
    (Symptom("vibration", UP, 2), Symptom("vibration_1x", UP, 3, Need.KEY)),
)


@pytest.mark.parametrize("vibration", [0.0, 1.0, 9.0])
def test_an_extra_symptom_changes_nothing_until_it_is_measured(vibration: float) -> None:
    before = ModeSpec("misalignment", "Misalignment", SHAFTS.symptoms[:2])
    readings = {"vibration": Reading(vibration, True), "other": Reading(4.0, True)}
    old, new = match_mode(before, readings), match_mode(SHAFTS, readings)
    assert replace(new, spec=before) == old
    assert new.not_measured == ("bearing_temp",)

    lost = {**readings, "vibration_2x": Reading(None, False)}  # its sensor has no value now
    assert replace(match_mode(SHAFTS, lost), spec=before) == match_mode(before, lost)
    measured = match_mode(SHAFTS, {**readings, "vibration_2x": Reading(9.0, True)})
    assert (measured.evaluated_weight, measured.total_weight) == (4, 5)


def test_a_mode_is_not_judged_without_its_key_symptom() -> None:
    shaking = {"vibration": Reading(9.0, True), "bearing_temp": Reading(9.0, True)}
    match = match_mode(ROTOR, shaking)
    assert (match.score, match.insufficient, match.supported) == (None, True, False)
    first = likely_cause(rank([match_mode(m, shaking) for m in (ROTOR, SHAFTS)]), None)
    assert first is not None
    assert (first.match.spec.code, first.equal) == ("misalignment", ())


@pytest.mark.parametrize(
    ("once", "twice", "expected"), [(12.0, 1.0, "imbalance"), (6.0, 12.0, "misalignment")]
)
def test_the_bands_tell_imbalance_from_misalignment(
    once: float, twice: float, expected: str
) -> None:
    z = {"vibration": 9.0, "bearing_temp": 2.0, "vibration_1x": once, "vibration_2x": twice}
    readings = {role: Reading(value, True) for role, value in z.items()}
    assert rank([match_mode(m, readings) for m in (ROTOR, SHAFTS)])[0].spec.code == expected


def test_coverage_says_what_a_key_and_an_extra_sensor_would_add() -> None:
    def covered(*roles: str) -> dict[str, ModeCoverage]:
        return {c.spec.code: c for c in coverage([ROTOR, SHAFTS], set(roles))}

    few = covered("vibration", "bearing_temp")
    assert (few["imbalance"].detection, few["imbalance"].same_as) == (Detection.NONE, ())
    assert few["imbalance"].not_measured == ("vibration_1x",)
    assert (few["misalignment"].detection, few["misalignment"].measured) == (Detection.CONFIRMED, 1)
    assert few["misalignment"].not_measured == ()
    assert few["misalignment"].extras == ("vibration_2x", "axial_vibration")
    assert covered()["imbalance"].not_measured == ("vibration_1x", "vibration")  # the key first

    more = covered("vibration", "vibration_1x", "vibration_2x")
    assert more["imbalance"].detection is Detection.CONFIRMED
    assert more["misalignment"].extras == ("axial_vibration",)


def test_a_task_is_read_as_a_text_or_with_details_and_written_with_them() -> None:
    assert task_to_dict(task_from(" Sample the oil ")) == {"description": "Sample the oil"}
    full = {
        "description": "Replace the bearing", "by": "Maintenance", "needs": "Stopped",
        "parts": "Bearing", "hours": 6,
    }  # fmt: skip
    task = task_from(full)
    details = WorkDetails(Doer.MAINTENANCE, MachineState.STOPPED, "Bearing", 6)
    assert task == Task("Replace the bearing", details)
    assert task_to_dict(task) == full


@pytest.mark.parametrize(
    ("raw", "problem"),
    [
        ({"description": "x", "by": "Contractor"}, "Operator, Maintenance, Engineering or empty"),
        ({"description": "x", "needs": "Off"}, "Running, Stopped, Either or empty"),
        ({"description": "x", "hours": 0}, "above 0"),
        ({"description": "x", "hours": "4"}, "a number or empty"),
        ({"description": "x", "parts": "p" * 201}, "at most 200"),
        ({"by": "Operator"}, "with a description"),
        (7, "with a description"),
    ],
)
def test_a_task_with_a_wrong_detail_is_refused(raw: object, problem: str) -> None:
    with pytest.raises(LibraryError, match=problem):
        task_from(raw)


def test_coverage_says_what_a_choice_of_sensors_can_and_cannot_detect() -> None:
    wear = ModeSpec(
        "wear",
        "Bearing wear",
        (Symptom("bearing_temp", UP, 1.0), Symptom("vibration", UP, 3.0)),
    )
    heat = ModeSpec("heat", "Overheating", (Symptom("bearing_temp", UP, 1.0),))
    surge = ModeSpec("surge", "Surge", (Symptom("flow", Direction.ANY, 1.0),))

    by_code = {c.spec.code: c for c in coverage([surge, wear, heat], {"bearing_temp"})}
    assert list(by_code) == ["heat", "wear", "surge"]  # best covered first
    assert by_code["heat"].detection is Detection.CONFIRMED
    assert by_code["wear"].detection is Detection.POSSIBLE
    assert (by_code["wear"].measured, by_code["wear"].not_measured) == (0.25, ("vibration",))
    assert by_code["wear"].same_as == ("Overheating",)  # only the temperature is seen
    assert by_code["surge"].detection is Detection.NONE
    assert by_code["surge"].same_as == ()

    told_apart = {c.spec.code: c for c in coverage([wear, heat], {"bearing_temp", "vibration"})}
    assert told_apart["wear"].same_as == ()


@pytest.mark.parametrize("roles", [set(), {"a"}, {"b"}, {"a", "b"}])
def test_coverage_and_the_diagnosis_agree_on_what_can_be_confirmed(roles: set[str]) -> None:
    mode = ModeSpec("m", "M", (Symptom("a", UP, 1.0), Symptom("b", UP, 1.5)))
    match = match_mode(mode, {r: Reading(5.0, True) for r in roles})
    (covered,) = coverage([mode], roles)
    assert (covered.detection is Detection.CONFIRMED) == (not match.insufficient)
    assert (covered.detection is Detection.NONE) == (match.score is None)
