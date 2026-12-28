"""Fresh stationary-window bias calibration for one dual-MPU experiment."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from statistics import mean, pstdev

from src.sensors.imu_orientation import UINT32_MAX, UINT32_MODULUS


class StationaryCalibrationWindow:
    """Collect 3–5 seconds of stationary raw samples for both sensors.

    A single static orientation identifies gyro mean bias and can assess
    accelerometer norm/variance. It cannot identify independent per-axis
    accelerometer biases without multi-orientation gravity references.
    """

    def __init__(
        self,
        *,
        duration_seconds=4.0,
        max_gyro_axis_std_dps=2.0,
        max_gyro_mean_magnitude_dps=20.0,
        max_accel_axis_std_g=0.05,
        max_accel_norm_std_g=0.04,
        accel_norm_range_g=(0.85, 1.15),
        minimum_samples_per_sensor=20,
    ):
        if not 3.0 <= float(duration_seconds) <= 5.0:
            raise ValueError("duration_seconds must be between 3 and 5 seconds")
        for name, value in (
            ("max_gyro_axis_std_dps", max_gyro_axis_std_dps),
            ("max_gyro_mean_magnitude_dps", max_gyro_mean_magnitude_dps),
            ("max_accel_axis_std_g", max_accel_axis_std_g),
            ("max_accel_norm_std_g", max_accel_norm_std_g),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        lower, upper = accel_norm_range_g
        if not 0 < lower < upper:
            raise ValueError("accel_norm_range_g must be an increasing positive pair")
        if isinstance(minimum_samples_per_sensor, bool) or not isinstance(minimum_samples_per_sensor, int) or minimum_samples_per_sensor < 2:
            raise ValueError("minimum_samples_per_sensor must be an integer of at least 2")
        self.duration_seconds = float(duration_seconds)
        self.thresholds = {
            "max_gyro_axis_std_dps": float(max_gyro_axis_std_dps),
            "max_gyro_mean_magnitude_dps": float(max_gyro_mean_magnitude_dps),
            "max_accel_axis_std_g": float(max_accel_axis_std_g),
            "max_accel_norm_std_g": float(max_accel_norm_std_g),
            "accel_norm_range_g": [float(lower), float(upper)],
            "minimum_samples_per_sensor": minimum_samples_per_sensor,
        }
        self._previous_elapsed = None
        self._wraps = 0
        self._previous_acquired_us = None
        self._acquired_us_wraps = 0
        self.start_acquired_at_us_extended = None
        self.end_acquired_at_us_extended = None
        self.start_elapsed_ms = None
        self.end_elapsed_ms = None
        self.start_host_monotonic_seconds = None
        self.end_host_monotonic_seconds = None
        self.started_at_utc = None
        self.samples = {"bicep": [], "forearm": []}
        self.clock_reset_detected = False

    @property
    def complete(self):
        return self.end_elapsed_ms is not None

    def add(self, packet, *, host_monotonic_seconds, host_wall_utc=None):
        """Add one validated packet; return collecting/complete state."""
        if self.complete:
            return "complete"
        if not isinstance(packet, dict) or packet.get("type") != "sample":
            return "ignored"
        position = packet.get("sensor_position")
        if position not in self.samples:
            raise ValueError("packet sensor_position must be bicep or forearm")
        elapsed = packet.get("elapsed_ms")
        if isinstance(elapsed, bool) or not isinstance(elapsed, int) or not 0 <= elapsed <= UINT32_MAX:
            raise ValueError("packet elapsed_ms must be an unsigned 32-bit integer")
        if self._previous_elapsed is None:
            extended = elapsed
            self.start_elapsed_ms = extended
            self.start_host_monotonic_seconds = float(host_monotonic_seconds)
            self.started_at_utc = host_wall_utc or datetime.now(timezone.utc)
        elif elapsed < self._previous_elapsed:
            wrapped = self._previous_elapsed > 0xF0000000 and elapsed < 0x0FFFFFFF
            if wrapped:
                self._wraps += UINT32_MODULUS
            else:
                self.clock_reset_detected = True
                return "device_clock_reset"
            extended = elapsed + self._wraps
        else:
            extended = elapsed + self._wraps
        self._previous_elapsed = elapsed
        acquired_raw = packet.get("acquired_at_us")
        acquired_extended = None
        if acquired_raw is not None:
            if isinstance(acquired_raw, bool) or not isinstance(acquired_raw, int) or not 0 <= acquired_raw <= UINT32_MAX:
                raise ValueError("packet acquired_at_us must be an unsigned 32-bit integer")
            if self._previous_acquired_us is None:
                acquired_extended = acquired_raw
                self.start_acquired_at_us_extended = acquired_extended
            elif acquired_raw < self._previous_acquired_us:
                wrapped = self._previous_acquired_us > 0xF0000000 and acquired_raw < 0x0FFFFFFF
                if not wrapped:
                    self.clock_reset_detected = True
                    return "device_clock_reset"
                self._acquired_us_wraps += UINT32_MODULUS
                acquired_extended = acquired_raw + self._acquired_us_wraps
            else:
                acquired_extended = acquired_raw + self._acquired_us_wraps
            self._previous_acquired_us = acquired_raw
        if extended - self.start_elapsed_ms > self.duration_seconds * 1000:
            self.end_elapsed_ms = self.start_elapsed_ms + int(self.duration_seconds * 1000)
            self.end_acquired_at_us_extended = acquired_extended
            self.end_host_monotonic_seconds = float(host_monotonic_seconds)
            return "complete"

        accel = packet.get("accel_g") or {}
        gyro = packet.get("gyro_dps") or {}
        values = tuple(accel.get(axis) for axis in ("x", "y", "z")) + tuple(
            gyro.get(axis) for axis in ("x", "y", "z")
        )
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
            raise ValueError("calibration packet axes must be finite numbers")
        self.samples[position].append({
            "elapsed_ms_extended": extended,
            "acquired_at_us_extended": acquired_extended,
            "host_monotonic_seconds": float(host_monotonic_seconds),
            "accel_g": {axis: float(accel[axis]) for axis in ("x", "y", "z")},
            "gyro_dps": {axis: float(gyro[axis]) for axis in ("x", "y", "z")},
        })
        if extended - self.start_elapsed_ms >= self.duration_seconds * 1000:
            self.end_elapsed_ms = self.start_elapsed_ms + int(self.duration_seconds * 1000)
            self.end_acquired_at_us_extended = acquired_extended
            self.end_host_monotonic_seconds = float(host_monotonic_seconds)
            return "complete"
        return "collecting"

    def evaluate(self, *, session_id, athlete_id, selected_arm, alignment_config):
        """Return calibration metadata with per-sensor bias and quality gates."""
        if not self.complete:
            raise RuntimeError("stationary calibration window is not complete")
        if selected_arm not in ("left", "right"):
            raise ValueError("selected_arm must be left or right")
        reasons = []
        estimates = {}
        for position, samples in self.samples.items():
            minimum = self.thresholds["minimum_samples_per_sensor"]
            if len(samples) < minimum:
                reasons.append(f"{position}:too_few_samples")
                continue
            accel_axes = {
                axis: [row["accel_g"][axis] for row in samples] for axis in ("x", "y", "z")
            }
            gyro_axes = {
                axis: [row["gyro_dps"][axis] for row in samples] for axis in ("x", "y", "z")
            }
            accel_norms = [math.sqrt(sum(row["accel_g"][axis] ** 2 for axis in ("x", "y", "z"))) for row in samples]
            gyro_bias = {axis: mean(gyro_axes[axis]) for axis in ("x", "y", "z")}
            gyro_std = {axis: pstdev(gyro_axes[axis]) for axis in ("x", "y", "z")}
            accel_mean = {axis: mean(accel_axes[axis]) for axis in ("x", "y", "z")}
            accel_std = {axis: pstdev(accel_axes[axis]) for axis in ("x", "y", "z")}
            norm_mean, norm_std = mean(accel_norms), pstdev(accel_norms)
            gyro_mean_magnitude = math.sqrt(sum(value * value for value in gyro_bias.values()))
            if max(gyro_std.values()) > self.thresholds["max_gyro_axis_std_dps"]:
                reasons.append(f"{position}:gyro_variation_exceeds_stationary_limit")
            if gyro_mean_magnitude > self.thresholds["max_gyro_mean_magnitude_dps"]:
                reasons.append(f"{position}:mean_gyro_magnitude_exceeds_stationary_limit")
            if max(accel_std.values()) > self.thresholds["max_accel_axis_std_g"]:
                reasons.append(f"{position}:acceleration_axis_variation_exceeds_stationary_limit")
            if norm_std > self.thresholds["max_accel_norm_std_g"]:
                reasons.append(f"{position}:acceleration_norm_variation_exceeds_stationary_limit")
            lower, upper = self.thresholds["accel_norm_range_g"]
            if not lower <= norm_mean <= upper:
                reasons.append(f"{position}:acceleration_norm_outside_gravity_range")
            estimates[position] = {
                "sensor_placement": "upper_arm_bicep" if position == "bicep" else "forearm",
                "i2c_address": "0x68" if position == "bicep" else "0x69",
                "gyro_bias_dps": gyro_bias,
                "gyro_axis_std_dps": gyro_std,
                "gyro_mean_magnitude_dps": gyro_mean_magnitude,
                "accel_mean_g": accel_mean,
                "accel_axis_std_g": accel_std,
                "accel_norm_mean_g": norm_mean,
                "accel_norm_std_g": norm_std,
                "accelerometer_axis_bias_g": None,
                "accelerometer_bias_note": (
                    "Not identifiable from one stationary pose without known multi-orientation gravity references."
                ),
                "accel_norm_scale_factor": 1.0 / norm_mean if norm_mean > 0 else None,
            }
        accepted = not reasons and set(estimates) == {"bicep", "forearm"} and not self.clock_reset_detected
        if self.clock_reset_detected:
            reasons.append("esp32_millis_reset_during_calibration")
        return {
            "status": "accepted" if accepted else "rejected",
            "accepted": accepted,
            "session_id": session_id,
            "athlete_id": athlete_id,
            "selected_arm": selected_arm,
            "calibrated_at_utc": datetime.now(timezone.utc).isoformat(),
            "calibration_started_at_utc": self.started_at_utc.isoformat() if self.started_at_utc else None,
            "duration_seconds": self.duration_seconds,
            "device_elapsed_start_ms": self.start_elapsed_ms,
            "device_elapsed_end_ms": self.end_elapsed_ms,
            "device_acquisition_start_us": self.start_acquired_at_us_extended,
            "device_acquisition_end_us": self.end_acquired_at_us_extended,
            "host_monotonic_start_seconds": self.start_host_monotonic_seconds,
            "host_monotonic_end_seconds": self.end_host_monotonic_seconds,
            "sensor_placement": {"bicep": "upper arm", "forearm": "forearm"},
            "alignment_config": alignment_config,
            "thresholds": self.thresholds,
            "sensor_estimates": estimates,
            "quality": {"status": "accepted" if accepted else "rejected", "reasons": reasons},
            "limitations": [
                "Gyroscope biases are stationary-window sample means, separately estimated per sensor.",
                "Accelerometer axis biases are not estimated from a single unknown static orientation.",
                "Accelerometer values are checked for gravity norm and stationarity only.",
                "This is not full orientation or anatomical calibration.",
            ],
        }
