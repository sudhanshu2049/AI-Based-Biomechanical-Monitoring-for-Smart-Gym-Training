"""Athlete- and session-scoped bicep-curl analysis over persisted records."""

from __future__ import annotations

from datetime import datetime
from datetime import timedelta
from statistics import mean, pstdev

from src.analytics._common import numeric_stats, session_duration_seconds, validate_athlete_id, validate_session_id
from src.analytics.performance_comparison import compare_athlete_arm_performance
from src.analytics.session_analytics import get_session_analytics
from src.biomechanics.form_quality_score import analyze_repetition_set, load_bicep_curl_config
from src.biomechanics.technique_degradation import calculate_tdi
from src.database.data_logger import is_demo_athlete
from src.database.queries import (
    get_biomechanical_measurements_by_athlete,
    get_record_by_id,
    get_repetitions_by_athlete,
    get_sessions_by_athlete,
)


def _is_bicep_curl(session_row):
    return (session_row.get("exercise_name") or "").strip().casefold() == "bicep curl"


def _stats(rows, key):
    return numeric_stats(row.get(key) for row in rows)


def _summarize_issues(repetitions):
    summary = {}
    for repetition in repetitions:
        for issue in repetition.get("issues", []):
            entry = summary.setdefault(issue["code"], {
                "label": issue["label"], "count": 0, "examples": []
            })
            entry["count"] += 1
            if len(entry["examples"]) < 5:
                entry["examples"].append({
                    "rep_number": repetition.get("rep_number"),
                    "measured": issue.get("measured"),
                    "unit": issue.get("unit"),
                    "threshold": issue.get("threshold"),
                })
    return summary


def derive_repetition_durations_from_movement_phases(session_row, repetitions, measurements):
    """Return copied reps with timestamp durations where stored phase data supports them.

    The first recorded CURLING_UP sample after the prior completed rep (or
    session start) is used as movement onset. This is a read-only reconstruction
    at the biomechanical-measurement sampling resolution; rows without a usable
    onset retain their stored duration.
    """
    ordered = sorted(
        repetitions,
        key=lambda row: (
            row.get("rep_number") if row.get("rep_number") is not None else float("inf"),
            row.get("rep_id") if row.get("rep_id") is not None else float("inf"),
        ),
    )
    session_id = session_row.get("session_id")
    timestamped = [
        row for row in measurements
        if row.get("session_id") == session_id
        and isinstance(row.get("recorded_at"), datetime)
        and row.get("movement_phase") == "CURLING_UP"
    ]
    result = []
    previous_end = session_row.get("start_time")
    for repetition in ordered:
        row = dict(repetition)
        end = row.get("recorded_at")
        stored_duration = row.get("duration_seconds")
        row["_stored_duration_seconds"] = stored_duration
        row["_duration_source"] = "stored_record"
        if isinstance(end, datetime):
            candidates = [
                sample["recorded_at"]
                for sample in timestamped
                if (previous_end is None or sample["recorded_at"] > previous_end)
                and sample["recorded_at"] <= end
            ]
            if candidates:
                onset = min(candidates)
                duration = (end - onset).total_seconds()
                if duration > 0:
                    row["duration_seconds"] = round(duration, 3)
                    row["_duration_source"] = "movement_phase_timestamp"
        result.append(row)
        if isinstance(end, datetime):
            previous_end = end
    return result


def analyze_bicep_curl_records(athlete_id, session_row, repetitions, measurements, *, config=None):
    """Purely analyze stored rows after verifying their athlete/session context."""
    validate_athlete_id(athlete_id)
    session_id = session_row.get("session_id")
    validate_session_id(session_id)
    if session_row.get("athlete_id") != athlete_id or not _is_bicep_curl(session_row):
        return None

    # Child rows are explicitly filtered here as a second boundary against mixing.
    session_repetitions = [row for row in repetitions if row.get("session_id") == session_id]
    session_measurements = [row for row in measurements if row.get("session_id") == session_id]
    timed_repetitions = derive_repetition_durations_from_movement_phases(
        session_row, session_repetitions, session_measurements
    )
    scored = analyze_repetition_set(timed_repetitions, session_measurements, config=config)
    repetition_results = scored["repetitions"]
    tdi = calculate_tdi(repetition_results)
    fqs_values = [row["fqs"] for row in repetition_results if row.get("fqs") is not None]
    rom_rows = [row for row in session_repetitions if row.get("rom") is not None]
    duration_rows = [row for row in timed_repetitions if row.get("duration_seconds") is not None]
    shoulder_values = [
        row["components"]["shoulder"]["excursion_degrees"]
        for row in repetition_results
        if row["components"]["shoulder"]["excursion_degrees"] is not None
    ]
    issue_summary = _summarize_issues(repetition_results)
    duration_source_counts = {}
    duration_provenance_rows = []
    for row in repetition_results:
        source = row.get("duration_source", "stored_record")
        duration_source_counts[source] = duration_source_counts.get(source, 0) + 1
        duration_provenance_rows.append({
            "rep_number": row.get("rep_number"),
            "analyzed_duration_seconds": row.get("duration_seconds"),
            "stored_duration_seconds": row.get("stored_duration_seconds"),
            "source": source,
        })
    sample_minimum = (config or load_bicep_curl_config())["minimum_shoulder_samples"]
    shoulder_associated = sum(
        row["shoulder_association"]["valid_sample_count"] >= sample_minimum
        for row in repetition_results
    )
    rep_count = len(session_repetitions)
    if rep_count == 0:
        classification = "Insufficient data"
    elif issue_summary or scored["session_issues"]:
        classification = "Technique issues observed"
    elif fqs_values:
        classification = "Stable recorded movement"
    else:
        classification = "Insufficient data"
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "exercise_name": session_row.get("exercise_name"),
        "selected_arm": session_row.get("selected_arm"),
        "session": session_row,
        "repetition_count": rep_count,
        "repetitions": repetition_results,
        "fqs": {
            "average": mean(fqs_values) if fqs_values else None,
            "minimum": min(fqs_values) if fqs_values else None,
            "maximum": max(fqs_values) if fqs_values else None,
            "scorable_repetitions": len(fqs_values),
            "coverage": len(fqs_values) / rep_count if rep_count else 0.0,
            "interpretation": "Prototype heuristic; not a clinical or machine-learning prediction.",
        },
        "tdi": tdi,
        "rom": _stats(rom_rows, "rom"),
        "repetition_duration_seconds": _stats(duration_rows, "duration_seconds"),
        "shoulder_excursion_degrees": numeric_stats(shoulder_values),
        "tempo": scored["tempo_statistics"],
        "session_issues": scored["session_issues"],
        "duration_provenance": {
            "source_counts": duration_source_counts,
            "repetitions": duration_provenance_rows,
        },
        "issue_summary": issue_summary,
        "classification": classification,
        "data_quality": {
            "total_repetitions": rep_count,
            "scorable_repetitions": len(fqs_values),
            "excluded_repetitions": rep_count - len(fqs_values),
            "fqs_coverage_percentage": round(100 * len(fqs_values) / rep_count, 1) if rep_count else 0.0,
            "repetitions_with_reliable_shoulder_windows": shoulder_associated,
            "repetitions_with_phase_reconstructed_duration": sum(
                row.get("_duration_source") == "movement_phase_timestamp"
                for row in timed_repetitions
            ),
            "shoulder_window_coverage_percentage": round(100 * shoulder_associated / rep_count, 1) if rep_count else 0.0,
            "measurement_to_repetition_association": "approximate timestamp and duration windows; samples are assigned at most once",
            "duration_reconstruction_note": (
                "Where stored movement-phase samples permit, duration is reconstructed from the first "
                "CURLING_UP timestamp to the recorded repetition completion. Resolution is limited by "
                "the existing measurement sampling interval; stored database durations are unchanged."
            ),
            "reliability_note": "Camera landmark visibility is thresholded upstream; confidence values are not stored in the current schema.",
        },
    }


def get_bicep_curl_session_intelligence(athlete_id, session_id):
    """Fetch existing session analytics once and calculate on-demand FQS/TDI."""
    validate_athlete_id(athlete_id)
    validate_session_id(session_id)
    existing = get_session_analytics(athlete_id, session_id)
    if existing is None:
        return None
    return analyze_bicep_curl_records(
        athlete_id,
        existing["session"],
        existing["repetitions"],
        existing["biomechanical_measurements"],
    )


def _change(first, last):
    return None if first is None or last is None else last - first


def get_athlete_digital_twin(athlete_id):
    """Build a data-driven profile from only one athlete's stored bicep-curl rows."""
    validate_athlete_id(athlete_id)
    profile = get_record_by_id("athletes", athlete_id)
    if profile is None:
        return None
    identity = {
        "athlete_id": athlete_id,
        "athlete_name": profile.get("athlete_name"),
        "age": profile.get("age"),
        "height_cm": profile.get("height_cm"),
        "weight_kg": profile.get("weight_kg"),
    }
    if is_demo_athlete(profile):
        return {
            "athlete": identity,
            "status": "demo_profile_excluded",
            "reason": "Demo / Test profiles are excluded from real athlete digital-twin baselines.",
        }

    # Exactly one athlete-scoped read per source table. No analysis rows are written.
    all_sessions = [
        row for row in get_sessions_by_athlete(athlete_id, limit=None)
        if row.get("athlete_id") == athlete_id
    ]
    all_session_ids = {row["session_id"] for row in all_sessions}
    all_repetitions = [
        row for row in get_repetitions_by_athlete(athlete_id, limit=None)
        if row.get("session_id") in all_session_ids
    ]
    all_measurements = [
        row for row in get_biomechanical_measurements_by_athlete(athlete_id, limit=None)
        if row.get("session_id") in all_session_ids
    ]
    sessions = [row for row in all_sessions if _is_bicep_curl(row)]
    bicep_session_ids = {row["session_id"] for row in sessions}
    repetitions = [row for row in all_repetitions if row.get("session_id") in bicep_session_ids]
    measurements = [row for row in all_measurements if row.get("session_id") in bicep_session_ids]
    reps_by_session, measurements_by_session = {}, {}
    for row in repetitions:
        reps_by_session.setdefault(row.get("session_id"), []).append(row)
    for row in measurements:
        measurements_by_session.setdefault(row.get("session_id"), []).append(row)

    analyses = {}
    for session_row in sessions:
        sid = session_row["session_id"]
        result = analyze_bicep_curl_records(
            athlete_id,
            session_row,
            reps_by_session.get(sid, []),
            measurements_by_session.get(sid, []),
        )
        if result is not None:
            analyses[sid] = result

    session_rows = [analyses[row["session_id"]] for row in sessions if row["session_id"] in analyses]
    all_scored_repetitions = [
        rep for result in session_rows for rep in result["repetitions"] if rep.get("fqs") is not None
    ]
    all_rep_results = [rep for result in session_rows for rep in result["repetitions"]]
    rom_values = [row.get("rom") for row in repetitions if row.get("rom") is not None]
    durations = [
        float(row["duration_seconds"]) for row in all_rep_results
        if row.get("duration_seconds") is not None and float(row["duration_seconds"]) > 0
    ]
    overview_rom_values = [
        float(row["rom"]) for row in all_repetitions if row.get("rom") is not None
    ]
    overview_durations = [
        float(row["duration_seconds"]) for row in all_repetitions
        if row.get("duration_seconds") is not None and float(row["duration_seconds"]) > 0
    ]
    duration_cv = pstdev(durations) / mean(durations) if len(durations) >= 3 and mean(durations) else None
    fqs_values = [row["fqs"] for row in all_scored_repetitions]
    shoulder_excursions = [
        rep["components"]["shoulder"]["excursion_degrees"]
        for rep in all_rep_results
        if rep["components"]["shoulder"]["excursion_degrees"] is not None
    ]

    arm_comparison = compare_athlete_arm_performance(athlete_id, sessions, analyses)
    ordered_sessions = sorted(
        sessions,
        key=lambda row: (
            row.get("start_time") is None,
            row.get("start_time") or datetime.min,
            row.get("session_id") or 0,
        ),
    )
    trends = [
        {
            "session_id": row["session_id"],
            "start_time": row.get("start_time"),
            "selected_arm": row.get("selected_arm"),
            "repetition_count": analyses[row["session_id"]]["repetition_count"],
            "average_rom": analyses[row["session_id"]]["rom"]["average"],
            "average_duration_seconds": analyses[row["session_id"]]["repetition_duration_seconds"]["average"],
            "average_fqs": analyses[row["session_id"]]["fqs"]["average"],
            "tdi": analyses[row["session_id"]]["tdi"]["session_tdi"],
        }
        for row in ordered_sessions
    ]
    first = trends[0] if trends else {}
    last = trends[-1] if trends else {}
    prior_trends = trends[:-1]
    latest_vs_prior = {}
    for key in ("average_rom", "average_duration_seconds", "average_fqs", "tdi"):
        prior_values = [row[key] for row in prior_trends if row.get(key) is not None]
        prior_reps = sum(
            row.get("repetition_count", 0)
            for row in prior_trends
            if row.get(key) is not None
        )
        prior_fqs_reps = sum(
            analyses[row["session_id"]]["fqs"]["scorable_repetitions"]
            for row in prior_trends
            if row.get(key) is not None and row["session_id"] in analyses
        )
        required_prior_samples = prior_fqs_reps if key == "average_fqs" else prior_reps
        if key == "tdi":
            required_prior_samples = len(prior_values)
        current = last.get(key)
        baseline = mean(prior_values) if prior_values and required_prior_samples >= (1 if key == "tdi" else 3) else None
        latest_vs_prior[key] = {
            "latest_session_value": current,
            "prior_session_baseline": baseline,
            "difference_latest_minus_baseline": _change(baseline, current),
            "prior_sessions_used": len(prior_values) if baseline is not None else 0,
            "status": "available" if baseline is not None and current is not None else "insufficient_history",
        }
    session_durations = [
        value for value in (session_duration_seconds(row) for row in all_sessions)
        if value is not None
    ]
    start_times = [row.get("start_time") for row in all_sessions if row.get("start_time") is not None]
    overview = {
        "total_workout_sessions": len(all_sessions),
        "total_completed_repetitions": len(all_repetitions),
        "total_workout_duration_seconds": sum(session_durations),
        "average_rom": mean(overview_rom_values) if overview_rom_values else None,
        "minimum_rom": min(overview_rom_values) if overview_rom_values else None,
        "maximum_rom": max(overview_rom_values) if overview_rom_values else None,
        "average_repetition_duration_seconds": mean(overview_durations) if overview_durations else None,
        "most_recent_workout_date": max(start_times) if start_times else None,
    }
    return {
        "athlete": identity,
        "athlete_id": athlete_id,
        "status": "available" if sessions else "insufficient_history",
        "overview": overview,
        "movement_signature": {
            "status": "baseline_established" if len(fqs_values) >= 3 else "insufficient_history",
            "typical_elbow_rom_degrees": numeric_stats(rom_values),
            "typical_shoulder_excursion_degrees": numeric_stats(shoulder_excursions),
            "average_repetition_duration_seconds": mean(durations) if durations else None,
            "repetition_duration_cv": duration_cv,
            "left_arm": arm_comparison["left"],
            "right_arm": arm_comparison["right"],
            "historical_fqs_baseline": mean(fqs_values) if len(fqs_values) >= 3 else None,
            "historical_fqs_sample_count": len(fqs_values),
            "data_note": "Aggregates are calculated from stored bicep-curl repetitions; not a 3D or predictive model.",
        },
        "historical_development": {
            "session_trends": trends,
            "latest_vs_prior_sessions": latest_vs_prior,
            "first_to_latest_changes": {
                key: _change(first.get(key), last.get(key))
                for key in ("average_rom", "average_duration_seconds", "average_fqs", "tdi")
            },
            "left_right_comparison": arm_comparison,
        },
        "latest_session_tdi": last.get("tdi"),
        "latest_session_id": last.get("session_id"),
        "repetition_count_analyzed": len(all_rep_results),
    }
