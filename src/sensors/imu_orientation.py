"""Preliminary 6-axis orientation estimates for the bicep and forearm IMUs.

The filter reports unit quaternions using a body-to-reference convention:
``q`` rotates a vector expressed in a sensor frame into the arbitrary reference
frame. The reference vertical is initialized from each sensor's accelerometer.
This provides gravity-referenced tilt, but not an observed common heading.

No anatomical elbow angle is calculated here. Sensor-to-segment alignment and
physical validation are required before interpreting relative IMU orientation
as joint flexion/extension.
"""

import math
from collections.abc import Mapping

from src.sensors.imu_calibration import correct_gyroscope_bias

SENSOR_POSITIONS = ("bicep", "forearm")
UINT32_MAX = (1 << 32) - 1
UINT32_MODULUS = 1 << 32


def _vector3(values, name):
    if not isinstance(values, Mapping) or set(values) != {"x", "y", "z"}:
        raise ValueError(f"{name} must contain exactly x, y, and z")
    vector = tuple(values[axis] for axis in ("x", "y", "z"))
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in vector
    ):
        raise ValueError(f"{name} axes must be finite numbers")
    return tuple(float(value) for value in vector)


def quaternion_normalize(q):
    """Return a normalized ``(w, x, y, z)`` quaternion."""
    if len(q) != 4 or any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in q
    ):
        raise ValueError("quaternion must contain four finite numbers")
    norm = math.sqrt(sum(float(value) ** 2 for value in q))
    if norm <= 1e-12:
        raise ValueError("zero quaternion cannot be normalized")
    return tuple(float(value) / norm for value in q)


def quaternion_multiply(left, right):
    """Hamilton product of ``(w, x, y, z)`` quaternions."""
    w1, x1, y1, z1 = left
    w2, x2, y2, z2 = right
    return (
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    )


def quaternion_inverse(q):
    """Return the inverse of a unit quaternion."""
    w, x, y, z = quaternion_normalize(q)
    return (w, -x, -y, -z)


def quaternion_rotate_vector(q, vector):
    """Rotate a 3-vector by a unit quaternion."""
    w, x, y, z = quaternion_normalize(q)
    vx, vy, vz = vector
    # Expanded q * (0, v) * q^-1 avoids temporary quaternion allocations.
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    return (
        vx + w * tx + (y * tz - z * ty),
        vy + w * ty + (z * tx - x * tz),
        vz + w * tz + (x * ty - y * tx),
    )


def quaternion_from_acceleration(accel_g):
    """Initialize tilt by rotating measured up/gravity to reference +Z.

    The shortest-arc solution sets an arbitrary zero-yaw convention; gravity
    cannot determine heading. The input must be a nonzero accelerometer vector.
    """
    ax, ay, az = _vector3(accel_g, "accel_g")
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    if norm <= 1e-9:
        raise ValueError("accel_g magnitude must be nonzero to initialize tilt")
    ax, ay, az = ax / norm, ay / norm, az / norm
    dot = max(-1.0, min(1.0, az))
    if dot < -0.999999:
        return (0.0, 1.0, 0.0, 0.0)
    # q maps the sensor-frame accelerometer vector onto reference +Z.
    return quaternion_normalize((1.0 + dot, ay, -ax, 0.0))


class SixAxisComplementaryFilter:
    """Mahony-style proportional gravity correction plus gyro integration.

    Gyro input is in degrees/second; accelerometer input is in g. The filter
    assumes acceleration is dominated by gravity when applying tilt correction.
    ``kp`` is the correction gain in inverse seconds. There is no magnetometer
    or integral gyro-bias estimator; calibrated gyro input should be supplied.
    """

    def __init__(self, *, kp=2.0, initial_quaternion=(1.0, 0.0, 0.0, 0.0)):
        if (
            isinstance(kp, bool)
            or not isinstance(kp, (int, float))
            or not math.isfinite(kp)
            or kp < 0
        ):
            raise ValueError("kp must be a finite non-negative number")
        self.kp = float(kp)
        self.quaternion = quaternion_normalize(initial_quaternion)

    def initialize_from_acceleration(self, accel_g):
        """Reset orientation to gravity-derived tilt with arbitrary yaw."""
        self.quaternion = quaternion_from_acceleration(accel_g)
        return self.quaternion

    def update(self, accel_g, gyro_dps, dt_seconds):
        """Integrate one sample and return the updated unit quaternion.

        ``dt_seconds`` must be finite and positive. A caller should reject or
        explicitly reinitialize after a long/missing-sample gap rather than
        integrating a stale interval.
        """
        acceleration = _vector3(accel_g, "accel_g")
        gyro = _vector3(gyro_dps, "gyro_dps")
        if (
            isinstance(dt_seconds, bool)
            or not isinstance(dt_seconds, (int, float))
            or not math.isfinite(dt_seconds)
            or dt_seconds <= 0
        ):
            raise ValueError("dt_seconds must be a finite positive number")

        ax, ay, az = acceleration
        accel_norm = math.sqrt(ax * ax + ay * ay + az * az)
        gx, gy, gz = (math.radians(value) for value in gyro)

        if accel_norm > 1e-9:
            measured = (ax / accel_norm, ay / accel_norm, az / accel_norm)
            # q maps sensor -> reference; inverse(q) maps reference +Z into
            # the sensor frame, which is the predicted stationary accel vector.
            predicted = quaternion_rotate_vector(
                quaternion_inverse(self.quaternion), (0.0, 0.0, 1.0)
            )
            error = (
                measured[1] * predicted[2] - measured[2] * predicted[1],
                measured[2] * predicted[0] - measured[0] * predicted[2],
                measured[0] * predicted[1] - measured[1] * predicted[0],
            )
            gx += self.kp * error[0]
            gy += self.kp * error[1]
            gz += self.kp * error[2]

        qdot = quaternion_multiply(self.quaternion, (0.0, gx, gy, gz))
        dt = float(dt_seconds) * 0.5
        self.quaternion = quaternion_normalize(
            tuple(q + derivative * dt for q, derivative in zip(self.quaternion, qdot))
        )
        return self.quaternion


class RelativeOrientationEstimator:
    """Track separate bicep/forearm orientations and return their relative pose.

    Feed validated sample packets one at a time to :meth:`update`. Results are
    withheld until both sensors have recent samples within ``max_pair_skew``.
    Samples separated by more than ``max_gap`` reinitialize tilt and suppress
    one relative result to avoid integrating a long, unobserved interval.

    ``selected_arm="right"`` enables the existing right-arm gyro calibration.
    Use ``left`` or ``None`` to integrate uncorrected gyro data; the right-arm
    profile is never applied to another arm.
    """

    def __init__(
        self,
        *,
        selected_arm=None,
        gyro_biases=None,
        kp=2.0,
        max_gap_seconds=0.25,
        max_pair_skew_seconds=0.05,
    ):
        if selected_arm not in (None, "left", "right"):
            raise ValueError("selected_arm must be 'left', 'right', or None")
        for name, value in (
            ("max_gap_seconds", max_gap_seconds),
            ("max_pair_skew_seconds", max_pair_skew_seconds),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be a finite positive number")
        self.selected_arm = selected_arm
        self.gyro_biases = self._validate_gyro_biases(gyro_biases)
        # Validate the same gain contract used by each sensor filter now,
        # rather than deferring a configuration error until the first packet.
        self.kp = SixAxisComplementaryFilter(kp=kp).kp
        self.max_gap_seconds = float(max_gap_seconds)
        self.max_pair_skew_seconds = float(max_pair_skew_seconds)
        self._states = {}
        self._suppress_next_pair = False
        self.last_status = "waiting_for_samples"

    @staticmethod
    def _validate_gyro_biases(gyro_biases):
        if gyro_biases is None:
            return None
        if not isinstance(gyro_biases, Mapping) or set(gyro_biases) != set(SENSOR_POSITIONS):
            raise ValueError("gyro_biases must define bicep and forearm profiles")
        profiles = {}
        for position, axes in gyro_biases.items():
            profiles[position] = _vector3(axes, f"gyro_biases.{position}")
        return profiles

    def reset(self):
        """Discard both orientation histories, e.g. after ESP32 reboot."""
        self._states.clear()
        self._suppress_next_pair = False
        self.last_status = "waiting_for_samples"

    def _gyro_for_integration(self, packet):
        raw_gyro = _vector3(packet.get("gyro_dps"), "gyro_dps")
        if self.gyro_biases is not None:
            bias = self.gyro_biases[packet["sensor_position"]]
            return dict(zip(
                ("x", "y", "z"),
                (value - offset for value, offset in zip(raw_gyro, bias)),
            ))
        if self.selected_arm != "right":
            return dict(zip(("x", "y", "z"), raw_gyro))

        corrected = packet.get("gyro_corrected_dps")
        if corrected is not None:
            axes = _vector3(corrected, "gyro_corrected_dps")
            return dict(zip(("x", "y", "z"), axes))
        return correct_gyroscope_bias(packet.get("sensor_position"), packet["gyro_dps"])

    def update(self, packet):
        """Consume a sample packet; return relative quaternion or ``None``.

        ``None`` input, duplicate/out-of-order samples, long gaps, or unsynced
        sensor pairs produce no relative result. Malformed packets raise
        ``ValueError`` without changing estimator state.
        """
        if packet is None:
            self.last_status = "missing_packet"
            return None
        if not isinstance(packet, Mapping) or packet.get("type") != "sample":
            raise ValueError("packet must be an IMU sample packet")
        position = packet.get("sensor_position")
        if position not in SENSOR_POSITIONS:
            raise ValueError("sensor_position must be 'bicep' or 'forearm'")
        elapsed_ms = packet.get("elapsed_ms")
        if (
            isinstance(elapsed_ms, bool)
            or not isinstance(elapsed_ms, int)
            or not 0 <= elapsed_ms <= UINT32_MAX
        ):
            raise ValueError("elapsed_ms must be an unsigned 32-bit integer")
        acquired_at_us = packet.get("acquired_at_us")
        if acquired_at_us is not None and (
            isinstance(acquired_at_us, bool)
            or not isinstance(acquired_at_us, int)
            or not 0 <= acquired_at_us <= UINT32_MAX
        ):
            raise ValueError("acquired_at_us must be an unsigned 32-bit micros() value")
        time_unit = "microseconds" if acquired_at_us is not None else "milliseconds"
        raw_time = acquired_at_us if acquired_at_us is not None else elapsed_ms
        time_scale_seconds = 1e-6 if time_unit == "microseconds" else 1e-3
        time_scale_ms = 1e-3 if time_unit == "microseconds" else 1.0

        acceleration = _vector3(packet.get("accel_g"), "accel_g")
        # Validate gyro before touching state, even if right-arm correction is
        # already attached to the packet.
        _vector3(packet.get("gyro_dps"), "gyro_dps")
        gyro = self._gyro_for_integration(packet)
        state = self._states.get(position)

        if state is None:
            filter_ = SixAxisComplementaryFilter(
                kp=self.kp,
                initial_quaternion=quaternion_from_acceleration(
                    dict(zip(("x", "y", "z"), acceleration))
                ),
            )
            self._states[position] = {
                "filter": filter_,
                "elapsed_ms": elapsed_ms,
                "extended_ms": raw_time * time_scale_ms,
                "time_raw": raw_time,
                "time_extended": raw_time,
                "time_unit": time_unit,
            }
            self.last_status = "initializing_orientation"
            return self._make_relative_result()

        if state["time_unit"] != time_unit:
            self.last_status = "timestamp_source_mismatch"
            return None
        previous_raw = state["time_raw"]
        wraps = state["time_extended"] - previous_raw
        if raw_time < previous_raw:
            is_wrap = previous_raw > 0xF0000000 and raw_time < 0x0FFFFFFF
            if not is_wrap:
                self.last_status = "stale_or_reordered_packet"
                return None
            wraps += UINT32_MODULUS
        extended_time = raw_time + wraps
        dt_seconds = (extended_time - state["time_extended"]) * time_scale_seconds
        if dt_seconds <= 0:
            self.last_status = "duplicate_or_stale_packet"
            return None

        if dt_seconds > self.max_gap_seconds:
            state["filter"].initialize_from_acceleration(
                dict(zip(("x", "y", "z"), acceleration))
            )
            state["elapsed_ms"] = elapsed_ms
            state["extended_ms"] = extended_time * time_scale_ms
            state["time_raw"] = raw_time
            state["time_extended"] = extended_time
            self._suppress_next_pair = True
            self.last_status = "gap_reinitialized"
            return None

        state["filter"].update(
            dict(zip(("x", "y", "z"), acceleration)), gyro, dt_seconds
        )
        state["elapsed_ms"] = elapsed_ms
        state["extended_ms"] = extended_time * time_scale_ms
        state["time_raw"] = raw_time
        state["time_extended"] = extended_time
        return self._make_relative_result()

    def _make_relative_result(self):
        if any(position not in self._states for position in SENSOR_POSITIONS):
            self.last_status = "waiting_for_both_sensors"
            return None
        bicep = self._states["bicep"]
        forearm = self._states["forearm"]
        if bicep["time_unit"] != forearm["time_unit"]:
            self.last_status = "timestamp_source_mismatch"
            return None
        skew_ms = abs(bicep["extended_ms"] - forearm["extended_ms"])
        if skew_ms / 1000.0 > self.max_pair_skew_seconds:
            self.last_status = "sensor_pair_out_of_sync"
            return None
        if self._suppress_next_pair:
            self._suppress_next_pair = False
            self.last_status = "pair_suppressed_after_gap"
            return None

        q_bicep = bicep["filter"].quaternion
        q_forearm = forearm["filter"].quaternion
        q_relative = quaternion_normalize(
            quaternion_multiply(quaternion_inverse(q_bicep), q_forearm)
        )
        newest = bicep if bicep["extended_ms"] >= forearm["extended_ms"] else forearm
        self.last_status = "ok"
        return {
            "q_bicep": q_bicep,
            "q_forearm": q_forearm,
            "q_relative": q_relative,
            "elapsed_ms": newest["elapsed_ms"],
            "elapsed_ms_extended": max(bicep["extended_ms"], forearm["extended_ms"]),
            "elapsed_us_extended": (
                max(bicep["time_extended"], forearm["time_extended"])
                if bicep["time_unit"] == "microseconds" else None
            ),
            "timestamp_source": newest["time_unit"],
            "sensor_elapsed_ms": {
                "bicep": bicep["elapsed_ms"],
                "forearm": forearm["elapsed_ms"],
            },
            "pair_skew_ms": skew_ms,
            "selected_arm": self.selected_arm,
            "yaw_observable": False,
        }
