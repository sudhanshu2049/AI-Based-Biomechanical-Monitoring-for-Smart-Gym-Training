"""Configurable sensor alignment and neutral-relative elbow-axis estimation.

Quaternions use ``(w, x, y, z)`` Hamilton form. The orientation estimator
provides ``q_reference_from_sensor`` (sensor coordinates -> its arbitrary
gravity-referenced frame). Anatomical angle output is disabled unless the
caller explicitly supplies both sensor-to-segment rotations and a hinge axis.
Even then, the result is an unvalidated configured-axis sensor estimate, not a
validated anatomical elbow angle.
"""

import math
from collections.abc import Mapping

from src.sensors.imu_orientation import (
    quaternion_inverse,
    quaternion_multiply,
    quaternion_normalize,
)


def _axis_vector(axis):
    if isinstance(axis, Mapping):
        if set(axis) != {"x", "y", "z"}:
            raise ValueError("axis mapping must contain exactly x, y, and z")
        axis = (axis["x"], axis["y"], axis["z"])
    if not isinstance(axis, (tuple, list)) or len(axis) != 3:
        raise ValueError("axis must be a three-element vector")
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in axis
    ):
        raise ValueError("axis values must be finite numbers")
    vector = tuple(float(value) for value in axis)
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 1e-12:
        raise ValueError("axis must have nonzero magnitude")
    return tuple(value / norm for value in vector)


def _sample_orientations(orientation_result):
    if orientation_result is None:
        return None
    if not isinstance(orientation_result, Mapping):
        raise ValueError("orientation_result must be a mapping or None")
    try:
        q_bicep_sensor = quaternion_normalize(orientation_result["q_bicep"])
        q_forearm_sensor = quaternion_normalize(orientation_result["q_forearm"])
    except KeyError as exc:
        raise ValueError(f"orientation_result is missing {exc.args[0]}") from exc

    if "pair_skew_ms" not in orientation_result:
        raise ValueError("orientation_result must include pair_skew_ms")
    skew_ms = orientation_result["pair_skew_ms"]
    if (
        isinstance(skew_ms, bool)
        or not isinstance(skew_ms, (int, float))
        or not math.isfinite(skew_ms)
        or skew_ms < 0
    ):
        raise ValueError("pair_skew_ms must be a finite non-negative number")

    if "elapsed_ms_extended" not in orientation_result:
        raise ValueError("orientation_result must include elapsed_ms_extended")
    timestamp_ms = orientation_result["elapsed_ms_extended"]
    if (
        isinstance(timestamp_ms, bool)
        or not isinstance(timestamp_ms, (int, float))
        or not math.isfinite(timestamp_ms)
        or timestamp_ms < 0
    ):
        raise ValueError("elapsed_ms_extended must be a finite non-negative number of milliseconds")
    return q_bicep_sensor, q_forearm_sensor, float(skew_ms), float(timestamp_ms)


def relative_quaternion(q_bicep, q_forearm):
    """Return forearm orientation relative to bicep: inverse(bicep) * forearm."""
    return quaternion_normalize(
        quaternion_multiply(quaternion_inverse(q_bicep), quaternion_normalize(q_forearm))
    )


def _twist_and_swing_degrees(quaternion, axis):
    q = quaternion_normalize(quaternion)
    w, x, y, z = q
    projection = x * axis[0] + y * axis[1] + z * axis[2]
    twist_norm = math.hypot(w, projection)
    if twist_norm <= 1e-10:
        raise ValueError("twist about the configured axis is undefined for this rotation")

    # q and -q encode the same rotation. Canonicalize to the shortest twist.
    if w < 0:
        w = -w
        projection = -projection
    q_twist = quaternion_normalize(
        (w, projection * axis[0], projection * axis[1], projection * axis[2])
    )
    q_swing = quaternion_normalize(
        quaternion_multiply(q, quaternion_inverse(q_twist))
    )
    signed_twist = math.degrees(2.0 * math.atan2(projection, w))
    swing_angle = math.degrees(2.0 * math.acos(max(-1.0, min(1.0, abs(q_swing[0])))))
    return signed_twist, swing_angle


def signed_twist_about_axis_degrees(quaternion, axis):
    """Extract generic signed twist about an explicitly supplied unit axis.

    ``axis`` is normalized here and is expressed in the same frame as the
    quaternion delta. Positive values follow the right-hand rule. This is a
    generic component, not inherently elbow flexion/extension.
    """
    return _twist_and_swing_degrees(quaternion, _axis_vector(axis))[0]


class SensorSegmentAlignment:
    """Configured sensor-to-segment transforms for upper arm and forearm.

    ``q_segment_from_sensor`` maps vectors expressed in native MPU sensor axes
    into the chosen anatomical segment axes. Each configured value is a unit
    quaternion ``(w, x, y, z)``. These transforms must come from an explicit
    physical alignment procedure; this class does not infer them from gravity.
    """

    def __init__(self, *, q_bicep_segment_from_sensor, q_forearm_segment_from_sensor):
        self.q_segment_from_sensor = {
            "bicep": quaternion_normalize(q_bicep_segment_from_sensor),
            "forearm": quaternion_normalize(q_forearm_segment_from_sensor),
        }

    def orientations_in_segment_frames(self, q_bicep_reference_from_sensor,
                                       q_forearm_reference_from_sensor):
        """Convert sensor->reference orientations to segment->reference.

        If ``q_A_from_S`` maps sensor vectors to segment vectors and
        ``q_W_from_S`` maps sensor vectors to reference, then
        ``q_W_from_A = q_W_from_S * inverse(q_A_from_S)``.
        """
        q_reference_from_bicep_segment = quaternion_normalize(
            quaternion_multiply(
                quaternion_normalize(q_bicep_reference_from_sensor),
                quaternion_inverse(self.q_segment_from_sensor["bicep"]),
            )
        )
        q_reference_from_forearm_segment = quaternion_normalize(
            quaternion_multiply(
                quaternion_normalize(q_forearm_reference_from_sensor),
                quaternion_inverse(self.q_segment_from_sensor["forearm"]),
            )
        )
        return q_reference_from_bicep_segment, q_reference_from_forearm_segment


class ElbowHingeAxis:
    """Explicit hinge axis in the anatomical bicep-segment coordinate frame.

    ``positive_rotation_sign`` is +1 for the right-hand convention about the
    supplied axis, or -1 to invert it after a physical direction check. It does
    not itself label positive rotation as flexion.
    """

    def __init__(self, axis_bicep_segment, *, positive_rotation_sign=1):
        if (
            isinstance(positive_rotation_sign, bool)
            or positive_rotation_sign not in (-1, 1)
        ):
            raise ValueError("positive_rotation_sign must be +1 or -1")
        self.axis_bicep_segment = _axis_vector(axis_bicep_segment)
        self.positive_rotation_sign = positive_rotation_sign


class NeutralPoseReference:
    """Capture synchronized neutral pose and estimate configured-axis rotation.

    Without ``alignment`` and ``hinge_axis``, this class only exposes relative
    sensor orientation and neutral-relative sensor rotation. Angle fields are
    deliberately omitted. With both explicitly configured, it computes
    relative segment orientation and a preliminary hinge-axis twist component.
    """

    def __init__(self, *, max_pair_skew_ms=50.0, max_sample_gap_ms=250.0,
                 alignment=None, hinge_axis=None):
        for name, value in (
            ("max_pair_skew_ms", max_pair_skew_ms),
            ("max_sample_gap_ms", max_sample_gap_ms),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a finite positive number")
        if alignment is not None and not isinstance(alignment, SensorSegmentAlignment):
            raise ValueError("alignment must be a SensorSegmentAlignment")
        if hinge_axis is not None and not isinstance(hinge_axis, ElbowHingeAxis):
            raise ValueError("hinge_axis must be an ElbowHingeAxis")
        if hinge_axis is not None and alignment is None:
            raise ValueError("a hinge axis requires explicit sensor-to-segment alignment")

        self.max_pair_skew_ms = float(max_pair_skew_ms)
        self.max_sample_gap_ms = float(max_sample_gap_ms)
        self.alignment = alignment
        self.hinge_axis = hinge_axis
        self.q_bicep_neutral = None
        self.q_forearm_neutral = None
        self.q_relative_neutral = None
        self.q_bicep_segment_neutral = None
        self.q_forearm_segment_neutral = None
        self.q_relative_segment_neutral = None
        self._last_timestamp_ms = None

    @property
    def calibrated(self):
        return self.q_relative_neutral is not None

    def capture_neutral(self, orientation_result):
        """Store neutral sensor orientations and, if configured, segment pose."""
        sample = _sample_orientations(orientation_result)
        if sample is None:
            raise ValueError("a synchronized orientation sample is required")
        q_bicep, q_forearm, skew_ms, timestamp_ms = sample
        if skew_ms > self.max_pair_skew_ms:
            raise ValueError("orientation sensors exceed the neutral-pose sync limit")

        q_relative = relative_quaternion(q_bicep, q_forearm)
        if self.alignment is not None:
            q_bicep_segment, q_forearm_segment = self.alignment.orientations_in_segment_frames(
                q_bicep, q_forearm
            )
            q_relative_segment = relative_quaternion(q_bicep_segment, q_forearm_segment)
        else:
            q_bicep_segment = q_forearm_segment = q_relative_segment = None

        self.q_bicep_neutral = q_bicep
        self.q_forearm_neutral = q_forearm
        self.q_relative_neutral = q_relative
        self.q_bicep_segment_neutral = q_bicep_segment
        self.q_forearm_segment_neutral = q_forearm_segment
        self.q_relative_segment_neutral = q_relative_segment
        self._last_timestamp_ms = timestamp_ms
        return q_relative_segment if q_relative_segment is not None else q_relative

    def capture_neutral_window(self, orientation_results, *, minimum_pairs=10):
        """Capture a stationary neutral reference from synchronized orientation pairs.

        Quaternion components are averaged after hemisphere alignment, then
        normalized. Duplicate device timestamps are collapsed to the latest
        pair. A gap, excessive pair skew, invalid quaternion, or too few unique
        pairs rejects the complete calibration window.
        """
        if isinstance(minimum_pairs, bool) or not isinstance(minimum_pairs, int) or minimum_pairs < 2:
            raise ValueError("minimum_pairs must be an integer of at least 2")
        latest_by_time = {}
        for result in orientation_results:
            sample = _sample_orientations(result)
            if sample is None:
                continue
            _, _, skew_ms, timestamp_ms = sample
            if skew_ms > self.max_pair_skew_ms:
                raise ValueError("orientation sensors exceed the neutral-pose sync limit")
            latest_by_time[timestamp_ms] = result
        ordered = [latest_by_time[key] for key in sorted(latest_by_time)]
        if len(ordered) < minimum_pairs:
            raise ValueError("neutral calibration window has too few synchronized orientation pairs")
        previous_timestamp = None
        parsed = []
        max_skew = 0.0
        for result in ordered:
            q_bicep, q_forearm, skew_ms, timestamp_ms = _sample_orientations(result)
            if previous_timestamp is not None and timestamp_ms - previous_timestamp > self.max_sample_gap_ms:
                raise ValueError("neutral calibration window contains an excessive timestamp gap")
            previous_timestamp = timestamp_ms
            max_skew = max(max_skew, skew_ms)
            parsed.append((q_bicep, q_forearm, timestamp_ms))

        def average_quaternions(quaternions):
            anchor = quaternions[0]
            total = [0.0, 0.0, 0.0, 0.0]
            for quaternion in quaternions:
                sign = -1.0 if sum(a * b for a, b in zip(anchor, quaternion)) < 0 else 1.0
                for index, value in enumerate(quaternion):
                    total[index] += sign * value
            return quaternion_normalize(total)

        q_bicep = average_quaternions([row[0] for row in parsed])
        q_forearm = average_quaternions([row[1] for row in parsed])
        timestamp_ms = parsed[-1][2]
        self.capture_neutral({
            "q_bicep": q_bicep,
            "q_forearm": q_forearm,
            "pair_skew_ms": max_skew,
            "elapsed_ms_extended": timestamp_ms,
        })
        return {
            "pair_count": len(parsed),
            "maximum_pair_skew_ms": max_skew,
            "elapsed_ms_extended": timestamp_ms,
            "relative_reference_quaternion": (
                self.q_relative_segment_neutral
                if self.q_relative_segment_neutral is not None
                else self.q_relative_neutral
            ),
        }

    def clear(self):
        """Remove neutral reference and timestamp history."""
        self.q_bicep_neutral = None
        self.q_forearm_neutral = None
        self.q_relative_neutral = None
        self.q_bicep_segment_neutral = None
        self.q_forearm_segment_neutral = None
        self.q_relative_segment_neutral = None
        self._last_timestamp_ms = None

    def _invalid(self, status, timestamp_ms=None):
        if timestamp_ms is not None and status != "stale_timestamp":
            self._last_timestamp_ms = timestamp_ms
        return {
            "valid": False,
            "angle_valid": False,
            "status": status,
            "angle_kind": "configured_axis_twist_not_validated_anatomical_angle",
        }

    def analyze(self, orientation_result):
        """Return relative pose and optional configured-axis estimate.

        Missing result returns ``None``. Out-of-sync pairs, stale timestamps,
        or long gaps return an invalid status without any angle value. Invalid
        quaternion/sample structures raise ``ValueError``.
        """
        sample = _sample_orientations(orientation_result)
        if sample is None:
            return None
        if not self.calibrated:
            raise RuntimeError("capture a neutral pose before analyzing orientation")

        q_bicep, q_forearm, skew_ms, timestamp_ms = sample
        if self._last_timestamp_ms is not None:
            dt_ms = timestamp_ms - self._last_timestamp_ms
            if dt_ms <= 0:
                return self._invalid("stale_timestamp")
            if dt_ms > self.max_sample_gap_ms:
                return self._invalid("timestamp_gap", timestamp_ms)
        if skew_ms > self.max_pair_skew_ms:
            return self._invalid("unsynchronized", timestamp_ms)
        self._last_timestamp_ms = timestamp_ms

        q_relative_sensor = relative_quaternion(q_bicep, q_forearm)
        q_delta_sensor = quaternion_normalize(
            quaternion_multiply(q_relative_sensor, quaternion_inverse(self.q_relative_neutral))
        )
        result = {
            "valid": True,
            "angle_valid": False,
            "status": "sensor_alignment_unavailable",
            "angle_kind": "relative_sensor_rotation_not_anatomical_angle",
            "q_bicep": q_bicep,
            "q_forearm": q_forearm,
            "q_relative": q_relative_sensor,
            "q_relative_neutral": self.q_relative_neutral,
            "q_delta_bicep": q_delta_sensor,
            "pair_skew_ms": skew_ms,
            "elapsed_ms_extended": timestamp_ms,
        }

        if self.alignment is None:
            return result

        q_bicep_segment, q_forearm_segment = self.alignment.orientations_in_segment_frames(
            q_bicep, q_forearm
        )
        q_relative_segment = relative_quaternion(q_bicep_segment, q_forearm_segment)
        q_delta_segment = quaternion_normalize(
            quaternion_multiply(
                q_relative_segment,
                quaternion_inverse(self.q_relative_segment_neutral),
            )
        )
        result.update(
            {
                "status": "hinge_axis_unavailable",
                "angle_kind": "relative_segment_rotation_not_anatomical_angle",
                "q_bicep_segment": q_bicep_segment,
                "q_forearm_segment": q_forearm_segment,
                "q_relative_segment": q_relative_segment,
                "q_relative_segment_neutral": self.q_relative_segment_neutral,
                "q_delta_bicep_segment": q_delta_segment,
            }
        )
        if self.hinge_axis is None:
            return result

        try:
            twist_degrees, swing_degrees = _twist_and_swing_degrees(
                q_delta_segment, self.hinge_axis.axis_bicep_segment
            )
        except ValueError:
            return self._invalid("hinge_twist_undefined", timestamp_ms)

        signed_degrees = twist_degrees * self.hinge_axis.positive_rotation_sign
        tolerance = 1e-6
        direction = (
            "positive" if signed_degrees > tolerance
            else "negative" if signed_degrees < -tolerance
            else "neutral"
        )
        result.update(
            {
                "valid": True,
                "angle_valid": True,
                "status": "preliminary_configured_axis_estimate",
                "angle_kind": "unvalidated_configured_hinge_axis_rotation",
                "signed_angle_degrees": signed_degrees,
                "absolute_angle_degrees": abs(signed_degrees),
                "rotation_direction": direction,
                "off_axis_rotation_degrees": swing_degrees,
                "hinge_axis_bicep_segment": self.hinge_axis.axis_bicep_segment,
                "positive_rotation_sign": self.hinge_axis.positive_rotation_sign,
                "anatomical_angle_validated": False,
            }
        )
        return result
