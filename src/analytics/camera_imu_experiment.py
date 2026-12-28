"""Read-only loading and comparison of session-scoped camera/IMU sidecars."""

from __future__ import annotations

import bisect
import math
from statistics import mean

from src.analytics.dual_modal_consistency import (
    REQUIRED_ANGLE_CONVENTION,
    calculate_dbci,
)
from src.analytics.session_analytics import get_session_analytics
from src.sensors.experiment_artifacts import SessionArtifactStore, read_jsonl
from src.sensors.experiment_synchronization import map_device_elapsed_to_host_monotonic


MINIMUM_MATCHED_SAMPLES = 10
MINIMUM_MATCHED_CAMERA_COVERAGE = 0.50
MAXIMUM_INTERPOLATION_GAP_SECONDS = 0.20
CAMERA_WORLD_ANGLE_CONVENTION = (
    "mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees"
)


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _read_json(path):
    import json

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _interpolate_imu(camera_rows, imu_rows, *, max_gap_seconds):
    """Interpolate IMU angles at camera monotonic times, without extrapolation."""
    imu_by_time = {}
    for row in imu_rows:
        time_value = _finite(row.get("host_monotonic_seconds"))
        angle = _finite(row.get("elbow_angle_degrees"))
        if time_value is None or angle is None:
            continue
        imu_by_time.setdefault(time_value, []).append(angle)
    imu = [(stamp, mean(values)) for stamp, values in sorted(imu_by_time.items())]
    times = [row[0] for row in imu]
    pairs = []
    for camera in camera_rows:
        target = _finite(camera.get("host_monotonic_seconds"))
        camera_angle = _finite(camera.get("elbow_angle_degrees"))
        if target is None or camera_angle is None or len(imu) < 2:
            continue
        index = bisect.bisect_left(times, target)
        if index < len(imu) and math.isclose(times[index], target, abs_tol=1e-9):
            imu_angle = imu[index][1]
        elif index == 0 or index >= len(imu):
            continue
        else:
            t0, v0 = imu[index - 1]
            t1, v1 = imu[index]
            gap = t1 - t0
            if gap <= 0 or gap > max_gap_seconds:
                continue
            fraction = (target - t0) / gap
            imu_angle = v0 + fraction * (v1 - v0)
        pairs.append({
            "host_monotonic_seconds": target,
            "camera_angle_degrees": camera_angle,
            "imu_angle_degrees": imu_angle,
            "imu_minus_camera_degrees": imu_angle - camera_angle,
            "absolute_difference_degrees": abs(imu_angle - camera_angle),
        })
    return pairs


def _correlation(first, second):
    if len(first) < 3:
        return None
    first_mean, second_mean = mean(first), mean(second)
    numerator = sum((a - first_mean) * (b - second_mean) for a, b in zip(first, second))
    first_ss = sum((a - first_mean) ** 2 for a in first)
    second_ss = sum((b - second_mean) ** 2 for b in second)
    denominator = math.sqrt(first_ss * second_ss)
    return numerator / denominator if denominator > 0 else None


def get_camera_imu_experiment(athlete_id, session_id, *, tau_degrees=None, artifact_root=None):
    """Load one owned session's artifacts and calculate gated DBCI.

    The function is read-only. Missing sidecars or validation prerequisites
    return explicit unavailable states; no camera/IMU timestamps are assumed to
    be synchronized.
    """
    session_data = get_session_analytics(athlete_id, session_id)
    if session_data is None:
        return None
    session = session_data["session"]
    session_arm = session.get("selected_arm")
    directory = SessionArtifactStore.session_directory(session_id, root=artifact_root)
    context = _read_json(directory / "session.json")
    calibration = _read_json(directory / "calibration.json")
    synchronization = _read_json(directory / "sync.json")
    base = {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "selected_arm": session_arm,
        "status": "unavailable",
        "dbci": None,
        "experimental": True,
        "limitations": [
            "Camera angles are 2D image-space included angles converted using a stationary neutral baseline.",
            "IMU angle is a preliminary configured-axis estimate, not a physically validated anatomical angle.",
            "No modality is treated as ground truth; DBCI is not an accuracy percentage or clinical score.",
        ],
    }
    if context is None or calibration is None or synchronization is None:
        return {**base, "reason": "session_calibration_or_synchronization_artifact_missing"}
    if any(context.get(key) != value for key, value in (
        ("athlete_id", athlete_id), ("session_id", session_id), ("selected_arm", session_arm)
    )):
        return {**base, "reason": "artifact_owner_session_or_arm_mismatch"}
    if calibration.get("athlete_id") != athlete_id or calibration.get("session_id") != session_id or calibration.get("selected_arm") != session_arm:
        return {**base, "reason": "calibration_owner_session_or_arm_mismatch"}
    base["imu_calibration"] = calibration
    base["synchronization"] = synchronization.get("device_clock")
    base["camera_neutral_reference"] = synchronization.get("camera_neutral_reference")
    if calibration.get("physical_alignment_confirmed") is not True:
        return {**base, "reason": "physical_sensor_alignment_not_confirmed"}
    if calibration.get("accepted") is not True:
        return {**base, "reason": "stationary_imu_calibration_rejected"}

    clock = synchronization.get("device_clock") or {}
    camera_neutral = synchronization.get("camera_neutral_reference") or {}
    if not clock.get("adequate_for_experimental_matching"):
        return {**base, "reason": "clock_synchronization_quality_inadequate", "synchronization": clock}
    if clock.get("per_sensor_acquisition_timestamps_available") is not True:
        return {**base, "reason": "per_sensor_acquisition_timestamps_unavailable", "synchronization": clock}
    if camera_neutral.get("status") != "accepted":
        return {**base, "reason": "camera_neutral_reference_unavailable", "synchronization": clock}
    if not calibration.get("alignment_configured") or not calibration.get("neutral_reference_captured"):
        return {**base, "reason": "sensor_alignment_or_imu_neutral_reference_unavailable", "synchronization": clock}
    if camera_neutral.get("angle_convention") != CAMERA_WORLD_ANGLE_CONVENTION:
        return {**base, "reason": "compatible_3d_camera_angle_not_available", "synchronization": clock}

    timing = calibration.get("synchronization_validation") or {}
    latency_correction = _finite(timing.get("receipt_latency_correction_seconds"))
    timing_uncertainty = _finite(timing.get("timing_uncertainty_seconds"))
    maximum_uncertainty = _finite(timing.get("maximum_timing_uncertainty_seconds"))
    if (
        timing.get("acquisition_sync_confirmed") is not True
        or not isinstance(timing.get("method"), str)
        or not timing["method"].strip()
        or latency_correction is None
        or timing_uncertainty is None
        or maximum_uncertainty is None
        or maximum_uncertainty <= 0
        or timing_uncertainty < 0
        or timing_uncertainty > maximum_uncertainty
    ):
        return {
            **base,
            "reason": "physical_acquisition_synchronization_and_uncertainty_bound_required",
            "synchronization_validation": timing,
            "synchronization": clock,
        }
    configured_tau = _finite(calibration.get("dbci_tolerance_degrees"))
    tolerance_source = calibration.get("dbci_tolerance_source")
    if (
        configured_tau is None
        or configured_tau <= 0
        or not isinstance(tolerance_source, str)
        or not tolerance_source.strip()
    ):
        return {**base, "reason": "predeclared_documented_dbci_tolerance_required", "synchronization": clock}
    requested_tau = _finite(tau_degrees)
    if tau_degrees is not None and requested_tau is None:
        return {**base, "reason": "requested_tolerance_is_invalid", "synchronization": clock}
    if requested_tau is not None and not math.isclose(requested_tau, configured_tau, rel_tol=0, abs_tol=1e-12):
        return {**base, "reason": "requested_tolerance_does_not_match_predeclared_configuration", "synchronization": clock}

    camera_raw = read_jsonl(directory / "camera_samples.jsonl")
    imu_raw = read_jsonl(directory / "imu_angles.jsonl")
    camera_neutral_degrees = _finite(camera_neutral.get("included_angle_mean_degrees"))
    if camera_neutral_degrees is None:
        return {**base, "reason": "camera_neutral_angle_invalid", "synchronization": clock}

    camera = []
    for row in camera_raw:
        if row.get("athlete_id") != athlete_id or row.get("session_id") != session_id or row.get("selected_arm") != session_arm:
            return {**base, "reason": "camera_sidecar_owner_session_or_arm_mismatch"}
        if row.get("world_3d_angle_convention") != CAMERA_WORLD_ANGLE_CONVENTION:
            continue
        included = _finite(row.get("elbow_angle_world_3d_included_degrees"))
        timestamp = _finite(row.get("host_monotonic_seconds"))
        if included is None or timestamp is None or not 0 <= included <= 180:
            continue
        camera.append({
            "athlete_id": athlete_id,
            "session_id": session_id,
            "host_monotonic_seconds": timestamp,
            "elbow_angle_degrees": camera_neutral_degrees - included,
            "source_angle_convention": CAMERA_WORLD_ANGLE_CONVENTION,
            "common_angle_convention": REQUIRED_ANGLE_CONVENTION,
            "valid": True,
        })
    camera.sort(key=lambda row: row["host_monotonic_seconds"])

    imu = []
    for row in imu_raw:
        if row.get("athlete_id") != athlete_id or row.get("session_id") != session_id or row.get("selected_arm") != session_arm:
            return {**base, "reason": "imu_sidecar_owner_session_or_arm_mismatch"}
        if row.get("angle_valid") is not True or row.get("angle_convention") != REQUIRED_ANGLE_CONVENTION:
            continue
        elapsed = _finite(row.get("device_acquisition_elapsed_us_extended"))
        angle = _finite(row.get("elbow_angle_degrees"))
        if elapsed is None or angle is None:
            continue
        try:
            host_time = map_device_elapsed_to_host_monotonic(elapsed, clock) - latency_correction
        except ValueError:
            continue
        imu.append({
            "athlete_id": athlete_id,
            "session_id": session_id,
            "host_monotonic_seconds": host_time,
            "elbow_angle_degrees": angle,
            "valid": True,
        })
    imu.sort(key=lambda row: row["host_monotonic_seconds"])
    pairs = _interpolate_imu(camera, imu, max_gap_seconds=MAXIMUM_INTERPOLATION_GAP_SECONDS)
    coverage = len(pairs) / len(camera) if camera else 0.0
    camera_angles = [row["camera_angle_degrees"] for row in pairs]
    imu_angles = [row["imu_angle_degrees"] for row in pairs]
    errors = [row["imu_minus_camera_degrees"] for row in pairs]
    mae = mean(abs(value) for value in errors) if errors else None
    rmse = math.sqrt(mean(value * value for value in errors)) if errors else None
    corr = _correlation(camera_angles, imu_angles)
    base.update({
        "camera_sample_count": len(camera),
        "imu_angle_sample_count": len(imu),
        "matched_sample_count": len(pairs),
        "matched_camera_coverage": coverage,
        "mean_absolute_difference_degrees": mae,
        "root_mean_square_difference_degrees": rmse,
        "correlation": corr,
        "paired_samples": pairs,
        "camera_neutral_reference": camera_neutral,
        "imu_calibration": calibration,
        "synchronization": clock,
        "alignment_configured": calibration.get("alignment_configured") is True,
        "neutral_reference_captured": calibration.get("neutral_reference_captured") is True,
        "timestamp_basis": "per_sensor_esp32_acquisition_micros_mapped_to_host_monotonic",
        "synchronization_classification": "externally latency-corrected estimate with declared uncertainty bound",
        "synchronization_validation": timing,
        "camera_angle_source": CAMERA_WORLD_ANGLE_CONVENTION,
        "imu_angle_source": REQUIRED_ANGLE_CONVENTION,
        "common_comparison_convention": REQUIRED_ANGLE_CONVENTION,
        "interpolation": "linear IMU interpolation at camera sample times; no extrapolation",
        "dbci_tau_degrees": configured_tau,
        "dbci_tau_source": tolerance_source,
    })
    if len(pairs) < MINIMUM_MATCHED_SAMPLES or coverage < MINIMUM_MATCHED_CAMERA_COVERAGE:
        return {**base, "status": "unavailable_insufficient_matched_coverage", "reason": "matched_sample_count_or_coverage_below_experimental_gate"}
    dbci = calculate_dbci(
        [
            {"athlete_id": athlete_id, "session_id": session_id,
             "host_monotonic_seconds": row["host_monotonic_seconds"],
             "elbow_angle_degrees": row["camera_angle_degrees"]}
            for row in pairs
        ],
        [
            {"athlete_id": athlete_id, "session_id": session_id,
             "host_monotonic_seconds": row["host_monotonic_seconds"],
             "elbow_angle_degrees": row["imu_angle_degrees"]}
            for row in pairs
        ],
        athlete_id=athlete_id,
        session_id=session_id,
        imu_clock_offset_seconds=0.0,
        imu_latency_seconds=0.0,
        matching_tolerance_seconds=0.001,
        normalization_tolerance_degrees=configured_tau,
        camera_angle_convention=REQUIRED_ANGLE_CONVENTION,
        imu_angle_convention=REQUIRED_ANGLE_CONVENTION,
        alignment_configured=True,
        neutral_reference_captured=True,
    )
    return {
        **base,
        "status": "available_experimental" if dbci.get("dbci") is not None else "unavailable_dbci_gate",
        "dbci": dbci.get("dbci"),
        "dbci_calculation": dbci,
        "reason": None if dbci.get("dbci") is not None else ";".join(dbci.get("reasons", [])),
    }
