"""Read-only analytics for a single athlete-owned workout session."""

from src.database.queries import (
    get_record_by_id,
    get_repetition_records,
    get_biomechanical_measurements,
)
from src.analytics._common import (
    movement_phase_distribution,
    numeric_stats,
    session_duration_seconds,
    validate_athlete_id,
    validate_session_id,
)


def _get_owned_session(athlete_id, session_id):
    validate_athlete_id(athlete_id)
    validate_session_id(session_id)
    row = get_record_by_id("workout_sessions", session_id)
    if row is None or row.get("athlete_id") != athlete_id:
        return None
    return row


def get_session_analytics(athlete_id, session_id):
    """Return repetition summaries and timestamped angle/phase data for one owned session."""
    session = _get_owned_session(athlete_id, session_id)
    if session is None:
        return None

    repetitions = get_repetition_records(
        {"session_id": session_id}, limit=None, order_by="rep_number", descending=False
    )
    measurements = get_biomechanical_measurements(
        {"session_id": session_id}, limit=None, order_by="recorded_at", descending=False
    )
    elbow = [row for row in measurements if row.get("elbow_angle") is not None]
    shoulder = [row for row in measurements if row.get("shoulder_angle") is not None]
    return {
        "athlete_id": athlete_id,
        "session": session,
        "session_id": session_id,
        "repetitions": repetitions,
        "repetition_count": len(repetitions),
        "rom": numeric_stats(row.get("rom") for row in repetitions),
        "repetition_duration_seconds": numeric_stats(
            row.get("duration_seconds") for row in repetitions
        ),
        "elbow_angle_measurements": elbow,
        "shoulder_angle_measurements": shoulder,
        "movement_phase_distribution": movement_phase_distribution(measurements),
        "biomechanical_measurements": measurements,
    }


def get_session_summary(athlete_id, session_id):
    """Return a concise session card with its complete analytics attached."""
    analytics = get_session_analytics(athlete_id, session_id)
    if analytics is None:
        return None
    session = analytics["session"]
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "exercise_name": session.get("exercise_name"),
        "selected_arm": session.get("selected_arm"),
        "start_time": session.get("start_time"),
        "end_time": session.get("end_time"),
        "duration_seconds": session_duration_seconds(session),
        "repetition_count": analytics["repetition_count"],
        "rom": analytics["rom"],
        "repetition_duration_seconds": analytics["repetition_duration_seconds"],
        "movement_phase_distribution": analytics["movement_phase_distribution"],
        "analytics": analytics,
    }
