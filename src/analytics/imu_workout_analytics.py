"""Athlete-scoped read-only analytics for persisted IMU repetition records."""

import math
from decimal import Decimal

from src.analytics.camera_imu_comparison import (
    compare_repetition_events,
    normalize_event_timestamp,
)
from src.database.queries import (
    get_imu_repetition_records_by_athlete,
    get_imu_sensor_data,
    get_max30100_sensor_data,
    get_record_by_id,
    get_repetition_records,
    get_sessions_by_athlete,
)


def _validate_athlete_id(athlete_id):
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")


def _validate_session_id(session_id):
    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise ValueError("session_id must be a positive integer")


def vector_magnitude(x, y, z):
    """Return a finite 3-axis magnitude, or None for missing/invalid axes."""
    values = (x, y, z)
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in values
    ):
        return None
    return math.sqrt(sum(float(value) ** 2 for value in values))


def _finite_axis(value):
    if isinstance(value, Decimal):
        value = float(value)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return float(value)


def get_session_imu_movement_analysis(athlete_id, session_id):
    """Summarize raw IMU acceleration/gyro magnitudes for one athlete-owned session."""
    _validate_athlete_id(athlete_id)
    _validate_session_id(session_id)
    workout = get_record_by_id("workout_sessions", session_id)
    if workout is None or workout.get("athlete_id") != athlete_id:
        return None

    rows = get_imu_sensor_data(
        {"session_id": session_id},
        limit=None,
        order_by="recorded_at",
        descending=False,
    )
    accumulators = {
        position: {
            "acceleration_magnitudes": [],
            "angular_velocity_magnitudes": [],
            "total_samples": 0,
            "valid_acceleration_samples": 0,
            "valid_gyroscope_samples": 0,
            "invalid_acceleration_samples": 0,
            "invalid_gyroscope_samples": 0,
        }
        for position in ("bicep", "forearm")
    }
    chart_rows = []
    ignored_sensor_rows = 0
    for row in rows:
        position = row.get("sensor_position")
        if position not in accumulators:
            ignored_sensor_rows += 1
            continue
        metrics = accumulators[position]
        metrics["total_samples"] += 1
        acceleration = vector_magnitude(
            row.get("accelerometer_x"),
            row.get("accelerometer_y"),
            row.get("accelerometer_z"),
        )
        angular_velocity = vector_magnitude(
            row.get("gyroscope_x"),
            row.get("gyroscope_y"),
            row.get("gyroscope_z"),
        )
        if acceleration is None:
            metrics["invalid_acceleration_samples"] += 1
        else:
            metrics["acceleration_magnitudes"].append(acceleration)
            metrics["valid_acceleration_samples"] += 1
        if angular_velocity is None:
            metrics["invalid_gyroscope_samples"] += 1
        else:
            metrics["angular_velocity_magnitudes"].append(angular_velocity)
            metrics["valid_gyroscope_samples"] += 1
        chart_rows.append(
            {
                "session_id": session_id,
                "recorded_at": row.get("recorded_at"),
                "sensor_position": position,
                "gyroscope_x": _finite_axis(row.get("gyroscope_x")),
                "gyroscope_y": _finite_axis(row.get("gyroscope_y")),
                "gyroscope_z": _finite_axis(row.get("gyroscope_z")),
                "angular_velocity_magnitude": angular_velocity,
                "acceleration_magnitude": acceleration,
            }
        )

    summary = {}
    for position, values in accumulators.items():
        acceleration_values = values.pop("acceleration_magnitudes")
        angular_velocity_values = values.pop("angular_velocity_magnitudes")
        summary[position] = {
            **values,
            "average_acceleration_magnitude_g": (
                sum(acceleration_values) / len(acceleration_values)
                if acceleration_values else None
            ),
            "peak_acceleration_magnitude_g": max(acceleration_values) if acceleration_values else None,
            "average_angular_velocity_magnitude_dps": (
                sum(angular_velocity_values) / len(angular_velocity_values)
                if angular_velocity_values else None
            ),
            "peak_angular_velocity_magnitude_dps": (
                max(angular_velocity_values) if angular_velocity_values else None
            ),
        }
    valid_samples = sum(
        values["valid_acceleration_samples"] + values["valid_gyroscope_samples"]
        for values in summary.values()
    )
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "session": workout,
        "status": "empty" if not rows else "available" if valid_samples else "no_valid_axes",
        "raw_sample_count": len(rows),
        "ignored_sensor_rows": ignored_sensor_rows,
        "sensors": summary,
        "time_series": chart_rows,
        "measurement_label": "Raw IMU-derived movement measurements; not elbow angles or clinical assessments.",
    }


def _database_boolean_flag(value):
    """Normalize MySQL BOOLEAN/TINYINT(1) values without accepting truthy junk."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return False


def get_session_max30100_analysis(athlete_id, session_id):
    """Return athlete-scoped MAX30100 estimates without treating invalid values as data."""
    _validate_athlete_id(athlete_id)
    _validate_session_id(session_id)
    workout = get_record_by_id("workout_sessions", session_id)
    if workout is None or workout.get("athlete_id") != athlete_id:
        return None

    rows = get_max30100_sensor_data(
        {"session_id": session_id}, limit=None, order_by="recorded_at", descending=False
    )
    readings = []
    heart_rates = []
    spo2_values = []
    fully_valid_count = 0
    for row in rows:
        heart_valid = _database_boolean_flag(row.get("heart_rate_valid"))
        spo2_valid = _database_boolean_flag(row.get("spo2_valid"))
        heart_rate = _finite_axis(row.get("heart_rate_bpm")) if heart_valid else None
        spo2_raw = row.get("spo2_percent") if spo2_valid else None
        spo2 = (
            int(spo2_raw)
            if isinstance(spo2_raw, (int, float))
            and not isinstance(spo2_raw, bool)
            and math.isfinite(spo2_raw)
            and float(spo2_raw).is_integer()
            and 70 <= spo2_raw <= 100
            else None
        )
        if heart_rate is not None and not 30 <= heart_rate <= 220:
            heart_rate = None
        heart_valid = heart_rate is not None
        spo2_valid = spo2 is not None
        reading_valid = _database_boolean_flag(row.get("valid")) and heart_valid and spo2_valid
        if reading_valid:
            fully_valid_count += 1
        if heart_valid:
            heart_rates.append(heart_rate)
        if spo2_valid:
            spo2_values.append(spo2)
        readings.append({
            "session_id": session_id,
            "sensor_id": "MAX30100",
            "recorded_at": row.get("recorded_at"),
            "timestamp_ms": row.get("timestamp_ms"),
            "heart_rate_bpm": heart_rate,
            "spo2_percent": spo2,
            "heart_rate_valid": heart_valid,
            "spo2_valid": spo2_valid,
            "valid": reading_valid,
            "signal_quality": row.get("signal_quality"),
        })

    latest_heart = next((item for item in reversed(readings) if item["heart_rate_valid"]), None)
    latest_spo2 = next((item for item in reversed(readings) if item["spo2_valid"]), None)
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "session": workout,
        "status": "empty" if not rows else "available" if heart_rates or spo2_values else "no_valid_measurements",
        "sample_count": len(rows),
        "valid_reading_count": fully_valid_count,
        "invalid_reading_count": len(rows) - fully_valid_count,
        "heart_rate_valid_count": len(heart_rates),
        "spo2_valid_count": len(spo2_values),
        "average_heart_rate_bpm": sum(heart_rates) / len(heart_rates) if heart_rates else None,
        "minimum_heart_rate_bpm": min(heart_rates) if heart_rates else None,
        "maximum_heart_rate_bpm": max(heart_rates) if heart_rates else None,
        "average_spo2_percent": sum(spo2_values) / len(spo2_values) if spo2_values else None,
        "latest_heart_rate": latest_heart,
        "latest_spo2": latest_spo2,
        "time_series": readings,
        "measurement_label": "MAX30100 prototype estimates; not medical-grade measurements.",
    }


def get_athlete_imu_workout_history(
    athlete_id, *, session_ids=None, arm=None, measurement_status=None
):
    """Return athlete-owned IMU rep rows and grouped session summaries.

    ``session_ids`` can be the already-filtered session IDs from the shared
    dashboard history controls. Legacy/unassigned sessions cannot be joined
    through the athlete-scoped repository query.
    """
    _validate_athlete_id(athlete_id)
    sessions = get_sessions_by_athlete(athlete_id, limit=None)
    allowed_ids = {row["session_id"] for row in sessions}
    if session_ids is not None:
        if not isinstance(session_ids, (list, tuple, set)):
            raise ValueError("session_ids must be a list, tuple, or set")
        requested = set(session_ids)
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in requested):
            raise ValueError("session_ids must contain positive integers")
        allowed_ids &= requested
    if not allowed_ids:
        return {"athlete_id": athlete_id, "sessions": [], "repetitions": [], "session_summaries": []}

    repetitions = get_imu_repetition_records_by_athlete(
        athlete_id,
        session_ids=sorted(allowed_ids),
        arm=arm,
        measurement_status=measurement_status,
        limit=None,
        order_by="recorded_at",
        descending=False,
    )
    session_by_id = {
        row["session_id"]: row for row in sessions if row["session_id"] in allowed_ids
    }
    grouped = {}
    scoped_repetitions = []
    for row in repetitions:
        session_id = row["session_id"]
        # Repository join checks athlete and arm against the owning session;
        # repeat the boundary check before shaping the public analytics output.
        session = session_by_id.get(session_id)
        if session is None or row.get("athlete_id") != athlete_id or row.get("arm") != session.get("selected_arm"):
            continue
        scoped_repetitions.append(row)
        grouped.setdefault(session_id, []).append(row)

    summaries = []
    for session_id, rows in grouped.items():
        roms = [float(row["rom_degrees"]) for row in rows if row.get("rom_degrees") is not None]
        durations = [float(row["total_duration_seconds"]) for row in rows if row.get("total_duration_seconds") is not None]
        summaries.append(
            {
                "athlete_id": athlete_id,
                "session_id": session_id,
                "exercise_name": session_by_id[session_id].get("exercise_name"),
                "arm": session_by_id[session_id].get("selected_arm"),
                "start_time": session_by_id[session_id].get("start_time"),
                "imu_repetition_count": len(rows),
                "average_rom_degrees": sum(roms) / len(roms) if roms else None,
                "average_duration_seconds": sum(durations) / len(durations) if durations else None,
                "measurement_statuses": sorted({row.get("measurement_status") for row in rows}),
            }
        )
    summaries.sort(key=lambda row: str(row["start_time"] or ""), reverse=True)
    return {
        "athlete_id": athlete_id,
        "sessions": [session_by_id[sid] for sid in allowed_ids if sid in session_by_id],
        "repetitions": scoped_repetitions,
        "session_summaries": summaries,
    }


def compare_persisted_session_repetitions(
    athlete_id,
    session_id,
    *,
    imu_clock_offset_seconds=None,
    imu_latency_seconds=0.0,
    imu_drift_ppm=0.0,
    tolerance_seconds=0.5,
    naive_utc_offset_minutes=None,
):
    """Compare stored camera/IMU reps only when validity and time mapping exist."""
    _validate_athlete_id(athlete_id)
    _validate_session_id(session_id)
    session = get_record_by_id("workout_sessions", session_id)
    if session is None or session.get("athlete_id") != athlete_id:
        return None
    if session.get("selected_arm") not in ("left", "right"):
        return {
            "status": "unavailable_arm_unconfigured",
            "athlete_id": athlete_id,
            "session_id": session_id,
            "comparison": None,
        }
    camera_rows = get_repetition_records(
        {"session_id": session_id}, limit=None, order_by="rep_number", descending=False
    )
    imu_rows = get_imu_repetition_records_by_athlete(
        athlete_id,
        session_ids=[session_id],
        arm=session.get("selected_arm"),
        limit=None,
        order_by="rep_number",
        descending=False,
    )
    base = {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "camera_repetitions": camera_rows,
        "imu_repetitions": imu_rows,
        "comparison": None,
    }
    if any(
        row.get("athlete_id") != athlete_id
        or row.get("session_id") != session_id
        or row.get("arm") != session.get("selected_arm")
        for row in imu_rows
    ):
        return {**base, "status": "unavailable_imu_session_association_invalid"}
    if not camera_rows:
        return {**base, "status": "unavailable_no_camera_repetitions"}
    if not imu_rows:
        return {**base, "status": "unavailable_no_imu_repetition_summaries"}
    if any(
        row.get("is_valid") is not True
        or row.get("measurement_status") != "preliminary_unvalidated"
        or row.get("source_modality") != "imu"
        for row in imu_rows
    ):
        return {**base, "status": "unavailable_invalid_imu_measurement"}
    if imu_clock_offset_seconds is None:
        return {**base, "status": "unavailable_clock_offset_unconfigured"}
    try:
        for row in camera_rows:
            normalize_event_timestamp(
                {"recorded_at": row.get("recorded_at")},
                naive_utc_offset_minutes=naive_utc_offset_minutes,
            )
        for row in imu_rows:
            normalize_event_timestamp(
                {"recorded_at": row.get("recorded_at")},
                naive_utc_offset_minutes=naive_utc_offset_minutes,
            )
    except ValueError:
        return {**base, "status": "unavailable_timestamps_unusable"}

    camera_events = [
        {
            "rep_number": row.get("rep_number"),
            "recorded_at": row.get("recorded_at"),
            "rom": row.get("rom"),
            "duration_seconds": row.get("duration_seconds"),
            "valid": True,
        }
        for row in camera_rows
    ]
    imu_events = [
        {
            "repetition_number": row.get("rep_number"),
            "recorded_at": row.get("recorded_at"),
            "rom_degrees": row.get("rom_degrees"),
            "total_duration_seconds": row.get("total_duration_seconds"),
            "valid": row.get("is_valid") is True,
        }
        for row in imu_rows
    ]
    return {
        **base,
        "status": "available",
        "comparison": compare_repetition_events(
            camera_events,
            imu_events,
            imu_clock_offset_seconds=imu_clock_offset_seconds,
            imu_latency_seconds=imu_latency_seconds,
            imu_drift_ppm=imu_drift_ppm,
            tolerance_seconds=tolerance_seconds,
            naive_utc_offset_minutes=naive_utc_offset_minutes,
        ),
        "note": "Descriptive comparison only; neither camera nor IMU is ground truth.",
    }
