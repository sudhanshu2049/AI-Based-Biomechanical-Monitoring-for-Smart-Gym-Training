"""Pure calculations for a bilateral, session-paired Performance Balance Score."""

import math


MIN_REPETITIONS_PER_ARM = 3
MIN_METRIC_COVERAGE = 0.80


def _finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def _validate_session_pair(left, right):
    if not isinstance(left, dict) or not isinstance(right, dict):
        raise ValueError("left_session and right_session must be mappings")
    left_athlete = left.get("athlete_id")
    right_athlete = right.get("athlete_id")
    if (
        isinstance(left_athlete, bool)
        or not isinstance(left_athlete, int)
        or left_athlete <= 0
        or isinstance(right_athlete, bool)
        or not isinstance(right_athlete, int)
        or right_athlete != left_athlete
    ):
        raise ValueError("Both sessions must belong to the same valid athlete")
    for session_id in (left.get("session_id"), right.get("session_id")):
        if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
            raise ValueError("Both sessions must have positive integer session IDs")
    if left["session_id"] == right["session_id"]:
        raise ValueError("Left and right sessions must be different sessions")
    if left.get("selected_arm") != "left" or right.get("selected_arm") != "right":
        raise ValueError("Pass one left-arm session and one right-arm session")
    if any(
        (row.get("exercise_name") or "").strip().casefold() != "bicep curl"
        for row in (left, right)
    ):
        raise ValueError("PBS currently supports Bicep Curl sessions only")


def _parity_component(name, left_value, right_value, *, normalization):
    left_number, right_number = _finite(left_value), _finite(right_value)
    if left_number is None or right_number is None:
        return None
    if normalization == "relative":
        if left_number < 0 or right_number < 0:
            return None
        denominator = max(abs(left_number), abs(right_number))
        if denominator <= 0:
            return None
        normalized_difference = abs(left_number - right_number) / denominator
    elif normalization == "fqs_points":
        if not (0 <= left_number <= 100 and 0 <= right_number <= 100):
            return None
        normalized_difference = abs(left_number - right_number) / 100.0
    else:
        raise ValueError(f"Unsupported normalization: {normalization}")
    return {
        "left_value": left_number,
        "right_value": right_number,
        "normalized_absolute_difference": normalized_difference,
        "balance_score": round(100.0 * max(0.0, 1.0 - normalized_difference), 2),
        "normalization": normalization,
    }


def _coverage_valid(session, metric):
    coverage = _finite(session.get(f"{metric}_coverage"))
    return coverage is not None and MIN_METRIC_COVERAGE <= coverage <= 1.0


def _imu_balance(imu_features):
    """Compare like gyro-magnitude features only after caller confirms comparability."""
    if not isinstance(imu_features, dict):
        return None, "imu_features_not_provided"
    if imu_features.get("time_aligned") is not True:
        return None, "imu_camera_time_alignment_not_confirmed"
    if imu_features.get("calibration_comparable") is not True:
        return None, "left_right_gyro_calibration_not_comparable"
    left, right = imu_features.get("left"), imu_features.get("right")
    if not isinstance(left, dict) or not isinstance(right, dict):
        return None, "both_arm_imu_features_required"
    components = {}
    for position in ("bicep", "forearm"):
        feature_name = f"{position}_mean_angular_velocity_magnitude_dps"
        component = _parity_component(
            feature_name,
            left.get(position),
            right.get(position),
            normalization="relative",
        )
        if component is None:
            return None, f"valid_{position}_gyro_features_required_for_both_arms"
        component["unit"] = "deg/s raw-derived angular velocity magnitude"
        components[position] = component
    return {
        "balance_score": round(
            sum(component["balance_score"] for component in components.values())
            / len(components),
            2,
        ),
        "components": components,
        "interpretation": "Bilateral angular-speed magnitude parity; not elbow angle or technique quality.",
    }, None


def calculate_pbs(
    left_session,
    right_session,
    *,
    comparison_context_confirmed=False,
    imu_features=None,
):
    """Calculate a transparent 0–100 parity score for one explicitly paired workout.

    Camera ROM and FQS must be available on both sides, with at least three
    repetitions and >=80% feature coverage per side. Duration parity is added
    when duration coverage meets the same gate. Optional IMU speed parity is
    included only when like bicep/forearm angular-speed magnitudes are provided
    and the caller confirms time alignment and comparable calibration.
    """
    _validate_session_pair(left_session, right_session)
    if not isinstance(comparison_context_confirmed, bool):
        raise ValueError("comparison_context_confirmed must be a boolean")

    result = {
        "status": "insufficient_data",
        "athlete_id": left_session["athlete_id"],
        "left_session_id": left_session["session_id"],
        "right_session_id": right_session["session_id"],
        "score": None,
        "score_basis": None,
        "camera_balance_score": None,
        "imu_balance_score": None,
        "camera_components": {},
        "imu_components": {},
        "included_components": [],
        "excluded_components": [],
        "minimum_repetitions_per_arm": MIN_REPETITIONS_PER_ARM,
        "minimum_metric_coverage": MIN_METRIC_COVERAGE,
        "interpretation": "Descriptive left/right parity only; not a diagnosis or judgment of which arm is better.",
    }
    if not comparison_context_confirmed:
        result["status"] = "comparison_context_unconfirmed"
        result["excluded_components"].append("Confirm both sessions represent comparable workouts to calculate PBS.")
        return result

    for arm, session in (("left", left_session), ("right", right_session)):
        count = session.get("repetition_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < MIN_REPETITIONS_PER_ARM:
            result["excluded_components"].append(
                f"{arm}: at least {MIN_REPETITIONS_PER_ARM} completed repetitions are required."
            )
            return result

    required_components = (
        ("rom", "average_rom_degrees", "relative"),
        ("fqs", "average_fqs", "fqs_points"),
    )
    for metric, value_key, normalization in required_components:
        if not all(_coverage_valid(session, metric) for session in (left_session, right_session)):
            result["excluded_components"].append(
                f"{metric}: both sessions need at least 80% valid measurement coverage."
            )
            continue
        component = _parity_component(
            metric,
            left_session.get(value_key),
            right_session.get(value_key),
            normalization=normalization,
        )
        if component is None:
            result["excluded_components"].append(f"{metric}: valid values are required for both arms.")
            continue
        result["camera_components"][metric] = component
        result["included_components"].append(metric)

    if not {"rom", "fqs"}.issubset(result["camera_components"]):
        result["excluded_components"].append("PBS requires both camera ROM and camera FQS components.")
        return result

    duration_coverage_ok = all(
        _coverage_valid(session, "duration") for session in (left_session, right_session)
    )
    if duration_coverage_ok:
        duration = _parity_component(
            "duration",
            left_session.get("average_repetition_duration_seconds"),
            right_session.get("average_repetition_duration_seconds"),
            normalization="relative",
        )
        if duration is not None:
            result["camera_components"]["duration"] = duration
            result["included_components"].append("duration")
    else:
        result["excluded_components"].append(
            "duration: omitted because both sessions do not meet the 80% valid coverage gate."
        )

    camera_values = [
        component["balance_score"]
        for component in result["camera_components"].values()
    ]
    result["camera_balance_score"] = round(sum(camera_values) / len(camera_values), 2)

    imu_result, imu_reason = _imu_balance(imu_features)
    if imu_result is None:
        result["excluded_components"].append(imu_reason)
        result["score"] = result["camera_balance_score"]
        result["score_basis"] = "camera_only"
    else:
        result["imu_components"] = imu_result["components"]
        result["imu_balance_score"] = imu_result["balance_score"]
        result["included_components"].append("imu_angular_velocity_magnitude_parity")
        result["score"] = round(
            (result["camera_balance_score"] + result["imu_balance_score"]) / 2.0,
            2,
        )
        result["score_basis"] = "camera_and_imu_equal_modality_weight"
        result["interpretation"] += (
            " IMU contribution is bilateral raw-derived angular-speed magnitude parity, not elbow angle."
        )
    result["status"] = "available"
    return result
