"""Descriptive comparisons between sessions owned by one athlete."""

from collections import defaultdict

from src.database.queries import (
    get_biomechanical_measurements_by_athlete,
    get_repetitions_by_athlete,
    get_sessions_by_athlete,
)
from src.analytics._common import average, numeric_stats, validate_athlete_id, validate_session_id


def compare_athlete_arm_performance(athlete_id, sessions, analysis_by_session):
    """Compare measured bicep-curl outputs by arm for exactly one athlete.

    ``analysis_by_session`` contains on-demand engine results keyed by the real
    session ID. Callers provide athlete-scoped records to avoid repeat queries.
    """
    validate_athlete_id(athlete_id)
    grouped = {
        "left": {"session_ids": [], "repetitions": [], "issue_counts": {}},
        "right": {"session_ids": [], "repetitions": [], "issue_counts": {}},
    }
    for session_row in sessions:
        if session_row.get("athlete_id") != athlete_id:
            continue
        if (session_row.get("exercise_name") or "").strip().casefold() != "bicep curl":
            continue
        arm = session_row.get("selected_arm")
        if arm not in grouped:
            continue
        session_id = session_row.get("session_id")
        result = analysis_by_session.get(session_id)
        if (
            result is None
            or result.get("athlete_id") != athlete_id
            or result.get("session_id") != session_id
        ):
            continue
        group = grouped[arm]
        group["session_ids"].append(session_id)
        for rep in result.get("repetitions", []):
            group["repetitions"].append(rep)
            for issue in rep.get("issues", []):
                code = issue["code"]
                group["issue_counts"][code] = group["issue_counts"].get(code, 0) + 1

    def summarize(group):
        repetitions = group["repetitions"]
        rom = [
            rep["components"]["rom"]["measured_rom_degrees"]
            for rep in repetitions
            if rep.get("components", {}).get("rom", {}).get("measured_rom_degrees") is not None
        ]
        durations = [rep["duration_seconds"] for rep in repetitions if rep.get("duration_seconds") is not None]
        fqs = [rep["fqs"] for rep in repetitions if rep.get("fqs") is not None]
        shoulder_excursions = [
            rep["components"]["shoulder"]["excursion_degrees"]
            for rep in repetitions
            if rep.get("components", {}).get("shoulder", {}).get("excursion_degrees") is not None
        ]
        return {
            "session_count": len(group["session_ids"]),
            "session_ids": list(group["session_ids"]),
            "total_repetitions": len(repetitions),
            "average_rom": average(rom),
            "average_repetition_duration_seconds": average(durations),
            "average_fqs": average(fqs),
            "average_shoulder_excursion_degrees": average(shoulder_excursions),
            "technique_issue_counts": dict(sorted(group["issue_counts"].items())),
        }

    left, right = summarize(grouped["left"]), summarize(grouped["right"])
    difference_keys = (
        "total_repetitions",
        "average_rom",
        "average_repetition_duration_seconds",
        "average_fqs",
        "average_shoulder_excursion_degrees",
    )
    differences = {}
    for key in difference_keys:
        a, b = left[key], right[key]
        differences[key] = None if a is None or b is None else b - a
    return {
        "athlete_id": athlete_id,
        "left": left,
        "right": right,
        "differences_right_minus_left": differences,
        "status": "available" if left["session_count"] and right["session_count"] else "partial",
        "interpretation": "Descriptive comparison of recorded sessions; not an injury or impairment assessment.",
    }


def _session_stats(session, repetitions, measurements):
    reps = [row for row in repetitions if row.get("session_id") == session["session_id"]]
    samples = [row for row in measurements if row.get("session_id") == session["session_id"]]
    phase_angles = defaultdict(list)
    for row in samples:
        phase = row.get("movement_phase")
        angle = row.get("elbow_angle")
        if phase is not None and angle is not None:
            phase_angles[phase].append(float(angle))
    return {
        "session_id": session["session_id"],
        "exercise_name": session.get("exercise_name"),
        "selected_arm": session.get("selected_arm"),
        "total_repetitions": len(reps),
        "average_rom": numeric_stats(row.get("rom") for row in reps)["average"],
        "average_repetition_duration_seconds": numeric_stats(
            row.get("duration_seconds") for row in reps
        )["average"],
        "elbow_angle_pattern_by_phase": {
            phase: average(values) for phase, values in sorted(phase_angles.items())
        },
    }


def compare_athlete_sessions(athlete_id, first_session_id, second_session_id):
    """Compare two sessions and summarize arm performance for the same athlete.

    Elbow pattern changes are phase-wise mean-angle differences. They are
    descriptive measurements and are not interpreted as fatigue or diagnosis.
    """
    validate_athlete_id(athlete_id)
    validate_session_id(first_session_id)
    validate_session_id(second_session_id)
    if first_session_id == second_session_id:
        raise ValueError("Choose two different session IDs")

    sessions = get_sessions_by_athlete(athlete_id, limit=None)
    by_id = {row.get("session_id"): row for row in sessions}
    if first_session_id not in by_id or second_session_id not in by_id:
        return None

    repetitions = get_repetitions_by_athlete(athlete_id, limit=None)
    measurements = get_biomechanical_measurements_by_athlete(athlete_id, limit=None)
    first = _session_stats(by_id[first_session_id], repetitions, measurements)
    second = _session_stats(by_id[second_session_id], repetitions, measurements)
    shared_phases = sorted(
        set(first["elbow_angle_pattern_by_phase"])
        | set(second["elbow_angle_pattern_by_phase"])
    )
    pattern_changes = {}
    for phase in shared_phases:
        a = first["elbow_angle_pattern_by_phase"].get(phase)
        b = second["elbow_angle_pattern_by_phase"].get(phase)
        pattern_changes[phase] = None if a is None or b is None else b - a

    repetitions_by_session = defaultdict(list)
    for rep in repetitions:
        repetitions_by_session[rep.get("session_id")].append(rep)
    arm_groups = defaultdict(lambda: {"sessions": 0, "repetitions": 0, "rom": [], "duration": []})
    for session in sessions:
        arm = session.get("selected_arm")
        if arm is None:
            continue
        group = arm_groups[arm]
        group["sessions"] += 1
        session_repetitions = repetitions_by_session.get(session.get("session_id"), ())
        group["repetitions"] += len(session_repetitions)
        group["rom"].extend(
            rep["rom"] for rep in session_repetitions if rep.get("rom") is not None
        )
        group["duration"].extend(
            rep["duration_seconds"]
            for rep in session_repetitions if rep.get("duration_seconds") is not None
        )
    arm_comparison = {
        arm: {
            "session_count": values["sessions"],
            "repetition_count": values["repetitions"],
            "average_rom": average(values["rom"]),
            "average_repetition_duration_seconds": average(values["duration"]),
        }
        for arm, values in sorted(arm_groups.items())
    }

    return {
        "athlete_id": athlete_id,
        "first_session": first,
        "second_session": second,
        "changes_second_minus_first": {
            "total_repetitions": second["total_repetitions"] - first["total_repetitions"],
            "average_rom": (
                None if first["average_rom"] is None or second["average_rom"] is None
                else second["average_rom"] - first["average_rom"]
            ),
            "average_repetition_duration_seconds": (
                None if first["average_repetition_duration_seconds"] is None
                or second["average_repetition_duration_seconds"] is None
                else second["average_repetition_duration_seconds"]
                - first["average_repetition_duration_seconds"]
            ),
            "elbow_angle_pattern_by_phase_degrees": pattern_changes,
        },
        "left_vs_right_arm": arm_comparison,
        "interpretation": "Descriptive comparison only; no fatigue classification is performed.",
    }
