"""Bounded, read-only snapshots for live workout monitoring."""

from datetime import datetime

from src.analytics._common import session_duration_seconds, validate_athlete_id, validate_session_id
from src.database.database import session_scope
from src.database.queries import (
    get_biomechanical_measurements,
    get_imu_sensor_data,
    get_record_by_id,
    get_records,
    get_repetition_records,
    get_sessions_by_athlete,
)


LIVE_MEASUREMENT_WINDOW = 120
MEASUREMENT_FRESH_SECONDS = 15


def _seconds_between(start, end):
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None
    try:
        return max(0.0, (end - start).total_seconds())
    except TypeError:
        # Database timestamps and the local clock must have compatible timezone data.
        return None


def _session_duration(session, now):
    if session.get("end_time") is not None:
        return session_duration_seconds(session)
    return _seconds_between(session.get("start_time"), now)


def _is_recent(timestamp, now, threshold_seconds):
    if not isinstance(timestamp, datetime) or not isinstance(now, datetime):
        return False
    try:
        age = (now - timestamp).total_seconds()
    except TypeError:
        return False
    return 0 <= age <= threshold_seconds


def get_live_workout_snapshot(
    athlete_id,
    session_id=None,
    *,
    now=None,
    measurement_window=LIVE_MEASUREMENT_WINDOW,
    freshness_seconds=MEASUREMENT_FRESH_SECONDS,
):
    """Return an athlete-scoped live snapshot with a bounded measurement window.

    A single SQLAlchemy session is reused for the small set of reads. A lone open
    session is selected as the unambiguous initial choice; multiple open sessions
    require an explicit ``session_id``. A passed session ID is checked against the
    selected athlete on every call before any child rows are queried.
    """
    validate_athlete_id(athlete_id)
    if session_id is not None:
        validate_session_id(session_id)
    if (
        isinstance(measurement_window, bool)
        or not isinstance(measurement_window, int)
        or measurement_window < 1
    ):
        raise ValueError("measurement_window must be a positive integer")
    if (
        isinstance(freshness_seconds, bool)
        or not isinstance(freshness_seconds, (int, float))
        or freshness_seconds <= 0
    ):
        raise ValueError("freshness_seconds must be a positive number")

    now = now or datetime.now()
    with session_scope() as db_session:
        open_sessions = get_records(
            "workout_sessions",
            {"athlete_id": athlete_id, "end_time": None},
            limit=None,
            order_by="start_time",
            descending=True,
            session=db_session,
        )
        recent_workouts = get_sessions_by_athlete(
            athlete_id,
            limit=5,
            order_by="start_time",
            descending=True,
            session=db_session,
        )

        selected_id = session_id
        if selected_id is None and len(open_sessions) == 1:
            selected_id = open_sessions[0]["session_id"]

        selected_session = None
        if selected_id is not None:
            selected_session = next(
                (row for row in open_sessions if row.get("session_id") == selected_id),
                None,
            )
            if selected_session is None:
                selected_session = get_record_by_id(
                    "workout_sessions", selected_id, session=db_session
                )

        valid_session = (
            selected_session is not None
            and selected_session.get("athlete_id") == athlete_id
        )
        if not valid_session:
            return {
                "athlete_id": athlete_id,
                "session_id": selected_id,
                "session": None,
                "valid_session": False if selected_id is not None else True,
                "open_sessions": open_sessions,
                "recent_workouts": recent_workouts,
                "status": "No Active Workout" if not open_sessions and selected_id is None else None,
                "repetition_count": None,
                "latest_elbow_angle": None,
                "latest_movement_phase": None,
                "last_measurement_timestamp": None,
                "session_duration_seconds": None,
                "measurements": [],
                "imu_available": False,
                "imu_last_recorded_at": None,
                "needs_session_selection": len(open_sessions) > 1 and selected_id is None,
            }

        repetitions = get_repetition_records(
            {"session_id": selected_id},
            limit=1,
            order_by="rep_number",
            descending=True,
            session=db_session,
        )
        # CaptureLogger assigns increasing rep_number values starting at one.
        repetition_count = int(repetitions[0]["rep_number"]) if repetitions else 0

        measurements_desc = get_biomechanical_measurements(
            {"session_id": selected_id},
            limit=measurement_window,
            order_by="recorded_at",
            descending=True,
            session=db_session,
        )
        measurements = list(reversed(measurements_desc))
        latest_measurement = measurements[-1] if measurements else None
        last_timestamp = latest_measurement.get("recorded_at") if latest_measurement else None

        is_open = selected_session.get("end_time") is None
        if not is_open:
            status = "Completed"
        elif _is_recent(last_timestamp, now, freshness_seconds):
            status = "Recording"
        else:
            status = "Waiting for Measurements"

        imu_rows = get_imu_sensor_data(
            {"session_id": selected_id},
            limit=1,
            order_by="recorded_at",
            descending=True,
            session=db_session,
        )
        return {
            "athlete_id": athlete_id,
            "session_id": selected_id,
            "session": selected_session,
            "valid_session": True,
            "open_sessions": open_sessions,
            "recent_workouts": recent_workouts,
            "status": status,
            "repetition_count": repetition_count,
            "latest_elbow_angle": (
                latest_measurement.get("elbow_angle") if latest_measurement else None
            ),
            "latest_movement_phase": (
                latest_measurement.get("movement_phase") if latest_measurement else None
            ),
            "last_measurement_timestamp": last_timestamp,
            "session_duration_seconds": _session_duration(selected_session, now),
            "measurements": measurements,
            "imu_available": bool(imu_rows),
            "imu_last_recorded_at": imu_rows[0].get("recorded_at") if imu_rows else None,
            "needs_session_selection": False,
        }
