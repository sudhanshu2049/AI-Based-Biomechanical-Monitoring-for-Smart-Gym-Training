"""Read-only retrieval and feature shaping for Performance Balance Score."""

import math

from src.analytics.biomechanical_intelligence import analyze_bicep_curl_records
from src.analytics.session_analytics import get_session_analytics
from src.database.queries import get_imu_sensor_data


def _finite_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def get_pbs_session_features(athlete_id, session_id):
    """Return athlete-owned camera metrics and raw-IMU presence for one session."""
    analytics = get_session_analytics(athlete_id, session_id)
    if analytics is None:
        return None
    session = analytics["session"]
    if (session.get("exercise_name") or "").strip().casefold() != "bicep curl":
        return None
    if session.get("selected_arm") not in ("left", "right"):
        return None

    analysis = analyze_bicep_curl_records(
        athlete_id,
        session,
        analytics["repetitions"],
        analytics["biomechanical_measurements"],
    )
    if analysis is None:
        return None
    repetitions = analytics["repetitions"]
    analyzed_repetitions = analysis["repetitions"]
    repetition_count = len(repetitions)
    rom_values = [
        value for value in (_finite_number(row.get("rom")) for row in repetitions)
        if value is not None and value >= 0
    ]
    duration_values = [
        value for value in (_finite_number(row.get("duration_seconds")) for row in analyzed_repetitions)
        if value is not None and value > 0
    ]
    stored_duration_values = [
        value for value in (_finite_number(row.get("duration_seconds")) for row in repetitions)
        if value is not None and value > 0
    ]
    fqs_values = [
        value for value in (_finite_number(row.get("fqs")) for row in analysis["repetitions"])
        if value is not None and 0 <= value <= 100
    ]

    imu_positions = {}
    for position in ("bicep", "forearm"):
        rows = get_imu_sensor_data(
            {"session_id": session_id, "sensor_position": position},
            limit=1,
            order_by="recorded_at",
        )
        imu_positions[position] = bool(rows)

    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "exercise_name": session.get("exercise_name"),
        "selected_arm": session.get("selected_arm"),
        "start_time": session.get("start_time"),
        "end_time": session.get("end_time"),
        "repetition_count": repetition_count,
        "average_rom_degrees": sum(rom_values) / len(rom_values) if rom_values else None,
        "rom_coverage": len(rom_values) / repetition_count if repetition_count else 0.0,
        "average_fqs": sum(fqs_values) / len(fqs_values) if fqs_values else None,
        "fqs_coverage": len(fqs_values) / repetition_count if repetition_count else 0.0,
        "average_repetition_duration_seconds": (
            sum(duration_values) / len(duration_values) if duration_values else None
        ),
        "duration_coverage": len(duration_values) / repetition_count if repetition_count else 0.0,
        "stored_average_repetition_duration_seconds": (
            sum(stored_duration_values) / len(stored_duration_values)
            if stored_duration_values else None
        ),
        "stored_duration_coverage": (
            len(stored_duration_values) / repetition_count if repetition_count else 0.0
        ),
        "duration_provenance": analysis.get("duration_provenance", {}),
        "duration_analysis_note": analysis.get("data_quality", {}).get("duration_reconstruction_note"),
        "imu_raw_sensor_positions_available": imu_positions,
        "imu_raw_available": any(imu_positions.values()),
        "imu_angle_available": False,
    }
