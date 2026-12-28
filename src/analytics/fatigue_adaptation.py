"""Athlete/session-scoped FAS retrieval built on the existing analytics layer."""

from src.analytics.biomechanical_intelligence import analyze_bicep_curl_records
from src.analytics.session_analytics import get_session_analytics
from src.biomechanics.fatigue_adaptation import calculate_fas
from src.database.queries import get_imu_sensor_data


def get_session_fas(athlete_id, session_id):
    """Calculate camera-only FAS for one owned Bicep Curl session, read-only."""
    analytics = get_session_analytics(athlete_id, session_id)
    if analytics is None:
        return None
    session = analytics["session"]
    if (session.get("exercise_name") or "").strip().casefold() != "bicep curl":
        return None
    analysis = analyze_bicep_curl_records(
        athlete_id,
        session,
        analytics["repetitions"],
        analytics["biomechanical_measurements"],
    )
    if analysis is None:
        return None

    source_rows = sorted(
        analytics["repetitions"],
        key=lambda row: (
            row.get("rep_number") is None,
            row.get("rep_number") if row.get("rep_number") is not None else 0,
            row.get("rep_id") if row.get("rep_id") is not None else 0,
        ),
    )
    by_id = {row.get("rep_id"): row for row in source_rows if row.get("rep_id") is not None}
    by_number = {row.get("rep_number"): row for row in source_rows if row.get("rep_number") is not None}
    scored = []
    for index, result in enumerate(analysis["repetitions"]):
        original = by_id.get(result.get("rep_id"))
        if original is None:
            original = by_number.get(result.get("rep_number"))
        if original is None and index < len(source_rows):
            original = source_rows[index]
        row = dict(result)
        if original is not None:
            row["rom"] = original.get("rom")
            row["recorded_at"] = original.get("recorded_at")
            row.setdefault("stored_duration_seconds", original.get("duration_seconds"))
            row.setdefault(
                "duration_source",
                "movement_phase_timestamp" if row.get("duration_seconds") != original.get("duration_seconds")
                else "stored_record",
            )
        scored.append(row)

    result = calculate_fas(scored, analytics["biomechanical_measurements"])
    imu_presence = {}
    for position in ("bicep", "forearm"):
        imu_presence[position] = bool(get_imu_sensor_data(
            {"session_id": session_id, "sensor_position": position},
            limit=1,
            order_by="recorded_at",
        ))
    result.update({
        "athlete_id": athlete_id,
        "session_id": session_id,
        "exercise_name": session.get("exercise_name"),
        "selected_arm": session.get("selected_arm"),
        "session_start_time": session.get("start_time"),
        "duration_provenance": analysis.get("duration_provenance", {}),
        "duration_analysis_note": analysis.get("data_quality", {}).get("duration_reconstruction_note"),
        "imu_raw_sensor_positions_available": imu_presence,
        "imu_included": False,
        "imu_exclusion_reason": (
            "Stored IMU rows are raw accelerometer/gyroscope samples. Their elapsed sensor time "
            "is not verified against the camera clock and no comparable arm-specific calibration "
            "metadata is attached; raw angular velocity is not an elbow angle."
        ),
    })
    return result
