"""Experimental camera/IMU elbow-angle agreement calculation.

This module accepts *already comparable* neutral-relative elbow-angle samples.
It never converts raw gyroscope values into angles and performs no database I/O.
"""

from datetime import timedelta
import math

from src.analytics.camera_imu_comparison import normalize_event_timestamp


REQUIRED_ANGLE_CONVENTION = "neutral_relative_elbow_flexion_degrees"


def _positive_id(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _number(value, name, *, allow_zero=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if value < 0 or (not allow_zero and value == 0):
        raise ValueError(f"{name} must be {'non-negative' if allow_zero else 'positive'}")
    return float(value)


def _signed_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _better_path(first, second):
    if first is None:
        return second
    if second is None:
        return first
    if first[0] != second[0]:
        return first if first[0] > second[0] else second
    if not math.isclose(first[1], second[1], abs_tol=1e-12):
        return first if first[1] < second[1] else second
    return first if first[2] <= second[2] else second


def _prepare_samples(
    samples, *, athlete_id, session_id, naive_utc_offset_minutes, host_monotonic=False
):
    valid, invalid = [], 0
    for index, sample in enumerate(samples):
        if not isinstance(sample, dict):
            invalid += 1
            continue
        if sample.get("athlete_id") != athlete_id or sample.get("session_id") != session_id:
            raise ValueError("sample athlete_id/session_id does not match the requested owner and session")
        if sample.get("valid") is False:
            invalid += 1
            continue
        angle = sample.get("elbow_angle_degrees")
        if (
            isinstance(angle, bool)
            or not isinstance(angle, (int, float))
            or not math.isfinite(angle)
        ):
            invalid += 1
            continue
        if host_monotonic:
            timestamp = sample.get("host_monotonic_seconds")
            if (
                isinstance(timestamp, bool)
                or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp)
                or timestamp < 0
            ):
                invalid += 1
                continue
            timestamp = float(timestamp)
        else:
            try:
                timestamp = normalize_event_timestamp(
                    {"recorded_at": sample.get("recorded_at")},
                    naive_utc_offset_minutes=naive_utc_offset_minutes,
                )
            except (ValueError, OverflowError, OSError):
                invalid += 1
                continue
        valid.append({"index": index, "timestamp": timestamp, "angle": float(angle)})
    valid.sort(key=lambda row: (row["timestamp"], row["index"]))
    return valid, invalid


def calculate_dbci(
    camera_samples,
    imu_samples,
    *,
    athlete_id,
    session_id,
    imu_clock_offset_seconds=None,
    imu_latency_seconds=0.0,
    matching_tolerance_seconds=0.25,
    normalization_tolerance_degrees=None,
    naive_utc_offset_minutes=None,
    camera_angle_convention=None,
    imu_angle_convention=None,
    alignment_configured=False,
    neutral_reference_captured=False,
):
    """Compare one session's camera and IMU angle series without DB access.

    The caller must first convert both signals to
    ``neutral_relative_elbow_flexion_degrees``, configure sensor-to-segment
    alignment and capture a neutral reference. An explicit measured clock
    offset is added to IMU timestamps; reader latency is subtracted. Samples
    are paired one-to-one in time, maximizing match count then minimizing
    aggregate timestamp residual.

    The exploratory DBCI formula is ``100 * max(0, 1 - MAE / tau)`` where
    ``tau`` is a caller-supplied angular tolerance chosen from a pre-registered
    physical validation protocol. No default tolerance is provided. DBCI is
    descriptive agreement only, not accuracy, clinical validity, or ground
    truth.
    """
    _positive_id(athlete_id, "athlete_id")
    _positive_id(session_id, "session_id")
    if not isinstance(camera_samples, (list, tuple)) or not isinstance(imu_samples, (list, tuple)):
        raise ValueError("camera_samples and imu_samples must be sequences")
    for series in (camera_samples, imu_samples):
        for sample in series:
            if isinstance(sample, dict) and (
                sample.get("athlete_id") != athlete_id
                or sample.get("session_id") != session_id
            ):
                raise ValueError("sample athlete_id/session_id does not match the requested owner and session")
    sample_rows = [sample for series in (camera_samples, imu_samples) for sample in series if isinstance(sample, dict)]
    monotonic_flags = ["host_monotonic_seconds" in sample for sample in sample_rows]
    host_monotonic = bool(monotonic_flags) and all(monotonic_flags)
    if any(monotonic_flags) and not all(monotonic_flags):
        return {
            "status": "unavailable",
            "reasons": ["mixed_timestamp_clock_representations"],
            "athlete_id": athlete_id,
            "session_id": session_id,
            "dbci": None,
            "matched_sample_count": 0,
            "matched_sample_percentage": None,
            "camera_invalid_sample_count": 0,
            "imu_invalid_sample_count": 0,
            "paired_samples": [],
            "experimental": True,
        }
    if not isinstance(alignment_configured, bool) or not isinstance(neutral_reference_captured, bool):
        raise ValueError("alignment_configured and neutral_reference_captured must be booleans")

    reasons = []
    if camera_angle_convention != REQUIRED_ANGLE_CONVENTION or imu_angle_convention != REQUIRED_ANGLE_CONVENTION:
        reasons.append("common_neutral_relative_angle_convention_required")
    if not alignment_configured:
        reasons.append("sensor_alignment_unconfigured")
    if not neutral_reference_captured:
        reasons.append("neutral_reference_unavailable")
    if imu_clock_offset_seconds is None:
        reasons.append("clock_offset_unconfigured")
    else:
        offset = _signed_number(imu_clock_offset_seconds, "imu_clock_offset_seconds")
    latency = _number(imu_latency_seconds, "imu_latency_seconds")
    matching_tolerance = _number(matching_tolerance_seconds, "matching_tolerance_seconds")
    if normalization_tolerance_degrees is None:
        reasons.append("normalization_tolerance_unconfigured")
    else:
        normalization_tolerance = _number(
            normalization_tolerance_degrees,
            "normalization_tolerance_degrees",
            allow_zero=False,
        )
    if reasons:
        return {
            "status": "unavailable",
            "reasons": reasons,
            "athlete_id": athlete_id,
            "session_id": session_id,
            "dbci": None,
            "matched_sample_count": 0,
            "matched_sample_percentage": None,
            "camera_invalid_sample_count": 0,
            "imu_invalid_sample_count": 0,
            "paired_samples": [],
            "experimental": True,
        }

    camera, camera_invalid = _prepare_samples(
        camera_samples,
        athlete_id=athlete_id,
        session_id=session_id,
        naive_utc_offset_minutes=naive_utc_offset_minutes,
        host_monotonic=host_monotonic,
    )
    imu, imu_invalid = _prepare_samples(
        imu_samples,
        athlete_id=athlete_id,
        session_id=session_id,
        naive_utc_offset_minutes=naive_utc_offset_minutes,
        host_monotonic=host_monotonic,
    )
    if host_monotonic:
        corrected_imu = [
            {**row, "timestamp": row["timestamp"] + offset - latency}
            for row in imu
        ]
    else:
        corrected_imu = [
            {**row, "timestamp": row["timestamp"] + timedelta(seconds=offset - latency)}
            for row in imu
        ]

    # Dynamic programming finds a maximum-cardinality chronological matching,
    # then minimizes total time residual, without reusing a sensor sample.
    dp = [[(0, 0.0, ()) for _ in range(len(corrected_imu) + 1)] for _ in range(len(camera) + 1)]
    for i in range(1, len(camera) + 1):
        for j in range(1, len(corrected_imu) + 1):
            best = _better_path(dp[i - 1][j], dp[i][j - 1])
            if host_monotonic:
                residual = abs(camera[i - 1]["timestamp"] - corrected_imu[j - 1]["timestamp"])
            else:
                residual = abs((camera[i - 1]["timestamp"] - corrected_imu[j - 1]["timestamp"]).total_seconds())
            if residual <= matching_tolerance:
                prior = dp[i - 1][j - 1]
                matched = (
                    prior[0] + 1,
                    prior[1] + residual,
                    prior[2] + ((i - 1, j - 1, residual),),
                )
                best = _better_path(best, matched)
            dp[i][j] = best

    pairs, absolute_errors, signed_errors = [], [], []
    for camera_index, imu_index, residual in dp[-1][-1][2]:
        camera_sample = camera[camera_index]
        imu_sample = corrected_imu[imu_index]
        difference = imu_sample["angle"] - camera_sample["angle"]
        absolute_errors.append(abs(difference))
        signed_errors.append(difference)
        pair = {
            "athlete_id": athlete_id,
            "session_id": session_id,
            "timestamp_residual_seconds": residual,
            "camera_angle_degrees": camera_sample["angle"],
            "imu_angle_degrees": imu_sample["angle"],
            "imu_minus_camera_degrees": difference,
        }
        if host_monotonic:
            pair["camera_host_monotonic_seconds"] = camera_sample["timestamp"]
            pair["imu_host_monotonic_seconds_corrected"] = imu_sample["timestamp"]
        else:
            pair["camera_recorded_at_utc"] = camera_sample["timestamp"]
            pair["imu_recorded_at_utc_corrected"] = imu_sample["timestamp"]
        pairs.append(pair)

    matched_count = len(pairs)
    denominator = max(len(camera), len(corrected_imu))
    mae = sum(absolute_errors) / matched_count if matched_count else None
    normalized_error = mae / normalization_tolerance if mae is not None else None
    dbci = (
        round(100.0 * max(0.0, 1.0 - normalized_error), 2)
        if normalized_error is not None else None
    )
    return {
        "status": "available_experimental" if matched_count else "unavailable_no_matched_samples",
        "reasons": [] if matched_count else ["no_samples_within_matching_tolerance"],
        "athlete_id": athlete_id,
        "session_id": session_id,
        "dbci": dbci,
        "mean_absolute_angle_difference_degrees": mae,
        "mean_signed_imu_minus_camera_degrees": sum(signed_errors) / matched_count if matched_count else None,
        "normalization_tolerance_degrees": normalization_tolerance,
        "normalized_mean_absolute_error": normalized_error,
        "matched_sample_count": matched_count,
        "matched_sample_percentage": 100.0 * matched_count / denominator if denominator else None,
        "camera_valid_sample_count": len(camera),
        "imu_valid_sample_count": len(corrected_imu),
        "camera_invalid_sample_count": camera_invalid,
        "imu_invalid_sample_count": imu_invalid,
        "paired_samples": pairs,
        "experimental": True,
        "timestamp_basis": "host_monotonic_seconds" if host_monotonic else "normalized_wall_clock",
        "interpretation": "Experimental descriptive agreement only; not validated accuracy or clinical assessment.",
    }
