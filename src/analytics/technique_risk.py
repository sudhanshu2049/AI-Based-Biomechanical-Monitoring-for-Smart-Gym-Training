"""Read-only session retrieval for the experimental technique-risk indicator."""

from src.analytics.biomechanical_intelligence import analyze_bicep_curl_records
from src.analytics.session_analytics import get_session_analytics
from src.biomechanics.technique_risk import calculate_technique_risk_indicator


def get_session_technique_risk(athlete_id, session_id):
    """Calculate recent camera-pattern indicator for one athlete-owned curl session."""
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
    repetitions = []
    for index, scored in enumerate(analysis["repetitions"]):
        original = by_id.get(scored.get("rep_id")) or by_number.get(scored.get("rep_number"))
        if original is None and index < len(source_rows):
            original = source_rows[index]
        row = dict(scored)
        if original is not None:
            row.update({
                "rom": original.get("rom"),
                "recorded_at": original.get("recorded_at"),
                "stored_duration_seconds": original.get("duration_seconds"),
            })
        repetitions.append(row)

    result = calculate_technique_risk_indicator(
        repetitions,
        analytics["biomechanical_measurements"],
    )
    result.update({
        "athlete_id": athlete_id,
        "session_id": session_id,
        "selected_arm": session.get("selected_arm"),
        "session_start_time": session.get("start_time"),
        "duration_provenance": analysis.get("duration_provenance", {}),
        "duration_analysis_note": analysis.get("data_quality", {}).get("duration_reconstruction_note"),
        "imu_included": False,
        "imu_exclusion_reason": (
            "Raw gyroscope magnitude is not an elbow angle; no verified camera/IMU "
            "clock synchronization or comparable validated IMU angle series is available."
        ),
    })
    return result
