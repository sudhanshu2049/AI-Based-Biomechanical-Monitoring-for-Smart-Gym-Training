"""Athlete profile and workout-history aggregations."""

from src.database.queries import (
    get_biomechanical_measurements_by_athlete,
    get_record_by_id,
    get_repetitions_by_athlete,
    get_sessions_by_athlete,
)
from src.analytics._common import (
    date_in_range,
    numeric_stats,
    session_duration_seconds,
    validate_athlete_id,
)


def get_athlete_overview(athlete_id):
    """Return profile and lifetime workout statistics for one athlete.

    Unassigned legacy sessions are excluded by the existing athlete-scoped query.
    Missing athlete IDs return ``None``; athletes without workouts get zero counts.
    """
    validate_athlete_id(athlete_id)
    profile = get_record_by_id("athletes", athlete_id)
    if profile is None:
        return None

    sessions = get_sessions_by_athlete(athlete_id, limit=None)
    repetitions = get_repetitions_by_athlete(athlete_id, limit=None)
    rom = numeric_stats(row.get("rom") for row in repetitions)
    rep_durations = numeric_stats(row.get("duration_seconds") for row in repetitions)
    workout_durations = [session_duration_seconds(row) for row in sessions]
    workout_durations = [duration for duration in workout_durations if duration is not None]
    latest = max(
        (row.get("start_time") for row in sessions if row.get("start_time") is not None),
        default=None,
    )
    return {
        "athlete": profile,
        "athlete_id": athlete_id,
        "total_workout_sessions": len(sessions),
        "total_completed_repetitions": len(repetitions),
        "total_workout_duration_seconds": sum(workout_durations),
        "average_rom": rom["average"],
        "minimum_rom": rom["minimum"],
        "maximum_rom": rom["maximum"],
        "average_repetition_duration_seconds": rep_durations["average"],
        "most_recent_workout_date": latest,
    }


def get_athlete_workout_history(
    athlete_id, *, exercise_name=None, selected_arm=None, start_date=None, end_date=None
):
    """List an athlete's sessions with optional exercise/arm/date filters and rep counts."""
    validate_athlete_id(athlete_id)
    sessions = get_sessions_by_athlete(athlete_id, limit=None)
    selected = [
        row for row in sessions
        if (exercise_name is None or row.get("exercise_name") == exercise_name)
        and (selected_arm is None or row.get("selected_arm") == selected_arm)
        and date_in_range(row.get("start_time"), start_date, end_date)
    ]
    if not selected:
        return []

    repetitions = get_repetitions_by_athlete(athlete_id, limit=None)
    counts = {}
    for row in repetitions:
        sid = row.get("session_id")
        counts[sid] = counts.get(sid, 0) + 1
    return [
        {
            "session_id": row.get("session_id"),
            "athlete_id": athlete_id,
            "exercise_name": row.get("exercise_name"),
            "selected_arm": row.get("selected_arm"),
            "start_time": row.get("start_time"),
            "end_time": row.get("end_time"),
            "duration_seconds": session_duration_seconds(row),
            "repetition_count": counts.get(row.get("session_id"), 0),
        }
        for row in selected
    ]


def get_athlete_measurements(athlete_id):
    """Return timestamped measurements using the existing athlete-scoped query."""
    validate_athlete_id(athlete_id)
    return get_biomechanical_measurements_by_athlete(athlete_id, limit=None)
