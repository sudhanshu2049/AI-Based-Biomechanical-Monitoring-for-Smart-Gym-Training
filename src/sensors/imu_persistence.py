"""Transactional persistence adapter for completed Stage 5 IMU repetitions."""

from collections.abc import Mapping
from datetime import datetime
import json
import math

from sqlalchemy.exc import IntegrityError

from src.database.database import session_scope
from src.database.data_logger import save_imu_repetition_record
from src.database.queries import (
    get_imu_repetition_record_by_session_rep,
    get_record_by_id,
)
from src.sensors.imu_articulation import ElbowHingeAxis, SensorSegmentAlignment


RIGHT_ARM_CALIBRATION_PROFILE = "right_arm_stationary_session_15_2026-11-26"


def _positive_id(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _finite(value, name, *, positive=False):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or (value <= 0 if positive else value < 0)
    ):
        qualifier = "positive" if positive else "non-negative"
        raise ValueError(f"{name} must be finite and {qualifier}")
    return float(value)


def _elapsed(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _validate_stage4_angle(angle_result):
    if not isinstance(angle_result, Mapping):
        raise ValueError("a valid Stage 4 angle result is required")
    if (
        angle_result.get("valid") is not True
        or angle_result.get("angle_valid") is not True
        or angle_result.get("status") != "preliminary_configured_axis_estimate"
        or angle_result.get("angle_kind") != "unvalidated_configured_hinge_axis_rotation"
        or angle_result.get("anatomical_angle_validated") is not False
    ):
        raise ValueError("only valid, preliminary, unvalidated Stage 4 angle results can be persisted")
    _elapsed(angle_result.get("elapsed_ms_extended"), "elapsed_ms_extended")
    _finite(angle_result.get("pair_skew_ms"), "pair_skew_ms")


def _validate_repetition(repetition):
    if not isinstance(repetition, Mapping):
        raise ValueError("completed_repetition must be a mapping")
    if (
        repetition.get("valid") is not True
        or repetition.get("status") != "complete_cycle"
        or repetition.get("measurement_kind") != "preliminary_sensor_derived_not_clinically_validated"
    ):
        raise ValueError("only valid complete Stage 5 IMU repetition summaries can be persisted")
    values = {
        "minimum_angle_degrees": _finite(repetition.get("minimum_angle_degrees"), "minimum_angle_degrees"),
        "maximum_angle_degrees": _finite(repetition.get("maximum_angle_degrees"), "maximum_angle_degrees"),
        "peak_angle_degrees": _finite(repetition.get("peak_angle_degrees"), "peak_angle_degrees"),
        "rom_degrees": _finite(repetition.get("rom_degrees"), "rom_degrees"),
        "concentric_duration_seconds": _finite(repetition.get("concentric_duration_seconds"), "concentric_duration_seconds", positive=True),
        "eccentric_duration_seconds": _finite(repetition.get("eccentric_duration_seconds"), "eccentric_duration_seconds"),
        "total_duration_seconds": _finite(repetition.get("total_duration_seconds"), "total_duration_seconds", positive=True),
    }
    if values["maximum_angle_degrees"] < values["minimum_angle_degrees"]:
        raise ValueError("maximum angle must not be below minimum angle")
    if not values["minimum_angle_degrees"] <= values["peak_angle_degrees"] <= values["maximum_angle_degrees"]:
        raise ValueError("peak angle must be within the observed minimum/maximum")
    if not math.isclose(
        values["rom_degrees"],
        values["maximum_angle_degrees"] - values["minimum_angle_degrees"],
        rel_tol=1e-5,
        abs_tol=1e-4,
    ):
        raise ValueError("ROM must match maximum angle minus minimum angle")
    if not math.isclose(
        values["total_duration_seconds"],
        values["concentric_duration_seconds"] + values["eccentric_duration_seconds"],
        rel_tol=0.02,
        abs_tol=0.02,
    ):
        raise ValueError("total duration must agree with concentric plus eccentric duration")
    for field in (
        "concentric_speed_degrees_per_second",
        "eccentric_speed_degrees_per_second",
        "mean_speed_degrees_per_second",
    ):
        value = repetition.get(field)
        values[field] = None if value is None else _finite(value, field)
    values["elapsed_start_ms"] = _elapsed(repetition.get("started_at_ms"), "started_at_ms")
    values["elapsed_peak_ms"] = _elapsed(repetition.get("peak_at_ms"), "peak_at_ms")
    values["elapsed_end_ms"] = _elapsed(repetition.get("ended_at_ms"), "ended_at_ms")
    if not values["elapsed_start_ms"] <= values["elapsed_peak_ms"] <= values["elapsed_end_ms"]:
        raise ValueError("repetition elapsed timestamps must be monotonic")
    if values["elapsed_end_ms"] <= values["elapsed_start_ms"]:
        raise ValueError("repetition must have a positive elapsed duration")
    return values


def _serialize_configs(alignment, hinge_axis):
    if not isinstance(alignment, SensorSegmentAlignment):
        raise ValueError("explicit SensorSegmentAlignment is required")
    if not isinstance(hinge_axis, ElbowHingeAxis):
        raise ValueError("explicit ElbowHingeAxis is required")
    alignment_json = {
        "frame_definition": "q_segment_from_sensor",
        "q_bicep_segment_from_sensor": list(alignment.q_segment_from_sensor["bicep"]),
        "q_forearm_segment_from_sensor": list(alignment.q_segment_from_sensor["forearm"]),
    }
    hinge_json = {
        "frame_definition": "axis_in_bicep_segment_frame",
        "axis_bicep_segment": list(hinge_axis.axis_bicep_segment),
        "positive_rotation_sign": hinge_axis.positive_rotation_sign,
    }
    # Fail early if a future transform object stops being JSON-serializable.
    json.dumps(alignment_json, allow_nan=False)
    json.dumps(hinge_json, allow_nan=False)
    return alignment_json, hinge_json


def persist_completed_imu_repetition(
    completed_repetition,
    *,
    athlete_id,
    session_id,
    arm,
    calibration_profile,
    alignment,
    hinge_axis,
    stage4_angle_result,
    recorded_at=None,
):
    """Save one validated Stage 5 event, idempotent by session and rep number.

    ``recorded_at`` is an optional host-wall-clock mapping for the IMU event.
    Pass ``None`` when no reliable mapping is available; such a record remains
    reviewable but cannot be clock-matched to camera repetitions.
    """
    _positive_id(athlete_id, "athlete_id")
    _positive_id(session_id, "session_id")
    if arm not in ("left", "right"):
        raise ValueError("arm must be 'left' or 'right'")
    if not isinstance(calibration_profile, str) or not calibration_profile.strip() or len(calibration_profile) > 128:
        raise ValueError("calibration_profile must be a non-empty descriptive label")
    if arm == "left" and calibration_profile == RIGHT_ARM_CALIBRATION_PROFILE:
        raise ValueError("right-arm calibration cannot be associated with a left-arm session")
    if recorded_at is not None and not isinstance(recorded_at, datetime):
        raise ValueError("recorded_at must be a datetime or None")

    _validate_stage4_angle(stage4_angle_result)
    metrics = _validate_repetition(completed_repetition)
    alignment_json, hinge_json = _serialize_configs(alignment, hinge_axis)
    rep_number = completed_repetition.get("repetition_number")
    _positive_id(rep_number, "repetition_number")

    with session_scope() as db_session:
        workout = get_record_by_id("workout_sessions", session_id, session=db_session)
        if workout is None:
            raise ValueError(f"session_id {session_id} does not exist")
        if workout.get("athlete_id") != athlete_id:
            raise ValueError("session_id does not belong to the supplied athlete_id")
        if workout.get("selected_arm") != arm:
            raise ValueError("arm does not match the workout session selected_arm")

        existing = get_imu_repetition_record_by_session_rep(
            session_id, rep_number, session=db_session
        )
        if existing is not None:
            return {"imu_rep_id": existing["imu_rep_id"], "created": False}

        row = {
            "athlete_id": athlete_id,
            "session_id": session_id,
            "arm": arm,
            "rep_number": rep_number,
            "elapsed_start_ms": metrics["elapsed_start_ms"],
            "elapsed_peak_ms": metrics["elapsed_peak_ms"],
            "elapsed_end_ms": metrics["elapsed_end_ms"],
            "recorded_at": recorded_at,
            "minimum_angle_degrees": metrics["minimum_angle_degrees"],
            "maximum_angle_degrees": metrics["maximum_angle_degrees"],
            "peak_angle_degrees": metrics["peak_angle_degrees"],
            "rom_degrees": metrics["rom_degrees"],
            "concentric_duration_seconds": metrics["concentric_duration_seconds"],
            "eccentric_duration_seconds": metrics["eccentric_duration_seconds"],
            "total_duration_seconds": metrics["total_duration_seconds"],
            "concentric_speed_degrees_per_second": metrics["concentric_speed_degrees_per_second"],
            "eccentric_speed_degrees_per_second": metrics["eccentric_speed_degrees_per_second"],
            "mean_speed_degrees_per_second": metrics["mean_speed_degrees_per_second"],
            "source_modality": "imu",
            "is_valid": True,
            "measurement_status": "preliminary_unvalidated",
            "calibration_profile": calibration_profile,
            "sensor_alignment_config": alignment_json,
            "hinge_axis_config": hinge_json,
        }
        try:
            # The migration's unique key is the race-safe idempotency boundary.
            with db_session.begin_nested():
                primary_key = save_imu_repetition_record(row, session=db_session)
        except IntegrityError:
            existing = get_imu_repetition_record_by_session_rep(
                session_id, rep_number, session=db_session
            )
            if existing is None:
                raise
            return {"imu_rep_id": existing["imu_rep_id"], "created": False}
        return {"imu_rep_id": primary_key[0], "created": True}
