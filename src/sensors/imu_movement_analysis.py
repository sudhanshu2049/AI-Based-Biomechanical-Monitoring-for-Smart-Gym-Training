"""Independent preliminary IMU movement analysis for bicep curls.

Consumes only valid, configured-axis angle results from ``imu_articulation``.
It does not estimate angles, access hardware/database state, or interact with
the camera repetition counter.
"""

import math


class ImuMovementAnalyzer:
    """Debounced flexion/extension phases and complete-cycle rep summaries.

    ``flexion_sign`` is mandatory because Stage 4's positive axis direction is
    not inherently flexion. Pass +1 or -1 only after checking the configured
    hinge axis and movement direction. Angles are labeled preliminary sensor-
    derived measurements, never clinically validated anatomical values.
    """

    REST = "REST"
    FLEXION = "FLEXION"
    EXTENSION = "EXTENSION"

    def __init__(
        self,
        *,
        flexion_sign,
        flexion_start_degrees=20.0,
        extension_return_degrees=15.0,
        minimum_peak_degrees=60.0,
        minimum_velocity_dps=5.0,
        debounce_samples=2,
        max_pair_skew_ms=50.0,
        max_sample_gap_ms=250,
        session_id=None,
        initial_repetition_count=0,
    ):
        if isinstance(flexion_sign, bool) or not isinstance(flexion_sign, int) or flexion_sign not in (-1, 1):
            raise ValueError("flexion_sign must be explicitly configured as +1 or -1")
        self.flexion_sign = flexion_sign
        self.flexion_start_degrees = self._positive(flexion_start_degrees, "flexion_start_degrees")
        self.extension_return_degrees = self._nonnegative(
            extension_return_degrees, "extension_return_degrees"
        )
        self.minimum_peak_degrees = self._positive(minimum_peak_degrees, "minimum_peak_degrees")
        if not self.extension_return_degrees < self.flexion_start_degrees:
            raise ValueError("extension_return_degrees must be below flexion_start_degrees")
        if not self.minimum_peak_degrees > self.flexion_start_degrees:
            raise ValueError("minimum_peak_degrees must exceed flexion_start_degrees")
        self.minimum_velocity_dps = self._positive(minimum_velocity_dps, "minimum_velocity_dps")
        if (
            isinstance(debounce_samples, bool)
            or not isinstance(debounce_samples, int)
            or debounce_samples < 1
        ):
            raise ValueError("debounce_samples must be a positive integer")
        self.debounce_samples = debounce_samples
        self.max_pair_skew_ms = self._positive(max_pair_skew_ms, "max_pair_skew_ms")
        if isinstance(max_sample_gap_ms, bool) or not isinstance(max_sample_gap_ms, int) or max_sample_gap_ms <= 0:
            raise ValueError("max_sample_gap_ms must be a positive integer")
        self.max_sample_gap_ms = max_sample_gap_ms
        self.reset(
            session_id=session_id,
            completed_repetition_count=initial_repetition_count,
        )

    @staticmethod
    def _positive(value, name):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a finite positive number")
        return float(value)

    @staticmethod
    def _nonnegative(value, name):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be a finite non-negative number")
        return float(value)

    @property
    def repetition_count(self):
        return self._repetition_count

    @property
    def phase(self):
        return self._phase

    def reset(self, *, session_id=None, completed_repetition_count=0):
        """Start a fresh session, clearing phase, timing, candidate, and count."""
        if (
            isinstance(completed_repetition_count, bool)
            or not isinstance(completed_repetition_count, int)
            or completed_repetition_count < 0
        ):
            raise ValueError("completed_repetition_count must be a non-negative integer")
        self.session_id = session_id
        self._phase = self.REST
        self._repetition_count = completed_repetition_count
        self._last_timestamp_ms = None
        self._last_wrapped_angle = None
        self._last_angle = None
        self._last_velocity = None
        self._pending_transition = None
        self._pending_count = 0
        self._candidate = None
        self._last_rest_point = None
        self._return_count = 0

    def _clear_candidate(self):
        self._candidate = None
        self._pending_transition = None
        self._pending_count = 0
        self._return_count = 0
        self._phase = self.REST

    def _invalid(self, status, *, reset_clock=False):
        self._clear_candidate()
        if reset_clock:
            self._last_timestamp_ms = None
            self._last_wrapped_angle = None
            self._last_angle = None
            self._last_velocity = None
            self._last_rest_point = None
        return {
            "valid": False,
            "status": status,
            "phase": self._phase,
            "repetition_count": self._repetition_count,
            "completed_repetition": None,
            "session_id": self.session_id,
            "measurement_kind": "preliminary_sensor_derived_not_clinically_validated",
        }

    @staticmethod
    def _read_angle_result(result):
        if result is None:
            return None
        if not isinstance(result, dict):
            raise ValueError("stage4_result must be a mapping or None")
        if result.get("valid") is not True or result.get("angle_valid") is not True:
            return None
        if (
            result.get("status") != "preliminary_configured_axis_estimate"
            or result.get("angle_kind") != "unvalidated_configured_hinge_axis_rotation"
            or result.get("anatomical_angle_validated") is not False
        ):
            return None
        timestamp = result.get("elapsed_ms_extended")
        skew = result.get("pair_skew_ms")
        angle = result.get("signed_angle_degrees")
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp < 0:
            raise ValueError("valid Stage 4 result requires non-negative elapsed_ms_extended")
        if isinstance(skew, bool) or not isinstance(skew, (int, float)) or not math.isfinite(skew) or skew < 0:
            raise ValueError("valid Stage 4 result requires finite non-negative pair_skew_ms")
        if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle):
            raise ValueError("valid Stage 4 result requires finite signed_angle_degrees")
        return int(timestamp), float(skew), float(angle)

    @staticmethod
    def _unwrap(previous, wrapped):
        delta = (wrapped - previous + 180.0) % 360.0 - 180.0
        # Resolve the exact half-turn consistently with the observed sign.
        if math.isclose(delta, -180.0) and wrapped - previous > 0:
            delta = 180.0
        return previous + delta

    def update(self, stage4_result):
        """Consume one Stage 4 result and return the current phase/rep event.

        Invalid/missing Stage 4 results abort an in-progress candidate, so a
        repetition cannot bridge an unobserved interval. A completed-rep event
        is included only on the sample that finishes a full cycle.
        """
        parsed = self._read_angle_result(stage4_result)
        if parsed is None:
            status = "missing_angle" if stage4_result is None else "angle_unavailable"
            if isinstance(stage4_result, dict) and stage4_result.get("valid") is False:
                upstream_status = stage4_result.get("status")
                if isinstance(upstream_status, str) and upstream_status:
                    status = f"stage4_{upstream_status}"
            return self._invalid(status, reset_clock=True)
        timestamp, skew, signed_angle = parsed
        if skew > self.max_pair_skew_ms:
            return self._invalid("unsynchronized", reset_clock=True)
        if self._last_timestamp_ms is not None:
            dt_ms = timestamp - self._last_timestamp_ms
            if dt_ms <= 0:
                return self._invalid("stale_timestamp", reset_clock=True)
            if dt_ms > self.max_sample_gap_ms:
                return self._invalid("timestamp_gap", reset_clock=True)
            wrapped = self.flexion_sign * signed_angle
            angle = self._unwrap(self._last_angle, wrapped)
            velocity = (angle - self._last_angle) / (dt_ms / 1000.0)
        else:
            dt_ms = None
            angle = self.flexion_sign * signed_angle
            velocity = 0.0

        point = {"timestamp_ms": timestamp, "angle": angle}
        completed = None

        if self._phase == self.REST:
            if angle <= self.extension_return_degrees:
                self._last_rest_point = point
            rising = dt_ms is not None and velocity >= self.minimum_velocity_dps
            condition = angle >= self.flexion_start_degrees and rising
            if condition:
                if self._pending_transition != self.FLEXION:
                    self._pending_transition = self.FLEXION
                    self._pending_count = 1
                    self._pending_start = self._last_rest_point or point
                else:
                    self._pending_count += 1
                if self._pending_count >= self.debounce_samples:
                    start = self._pending_start
                    self._candidate = {
                        "started_at_ms": start["timestamp_ms"],
                        "minimum_angle": min(start["angle"], angle),
                        "maximum_angle": max(start["angle"], angle),
                        "peak_angle": max(start["angle"], angle),
                        "peak_timestamp_ms": timestamp if angle >= start["angle"] else start["timestamp_ms"],
                        "flexion_start_degrees": self.flexion_start_degrees,
                    }
                    self._phase = self.FLEXION
                    self._pending_transition = None
                    self._pending_count = 0
            else:
                self._pending_transition = None
                self._pending_count = 0

        elif self._phase == self.FLEXION:
            self._update_candidate(point)
            falling = velocity <= -self.minimum_velocity_dps and angle < self._candidate["peak_angle"]
            if falling:
                if self._pending_transition != self.EXTENSION:
                    self._pending_transition = self.EXTENSION
                    self._pending_count = 1
                    self._pending_fall_time_ms = timestamp
                else:
                    self._pending_count += 1
                if self._pending_count >= self.debounce_samples:
                    self._candidate["extension_started_at_ms"] = self._pending_fall_time_ms
                    self._phase = self.EXTENSION
                    self._pending_transition = None
                    self._pending_count = 0
            else:
                self._pending_transition = None
                self._pending_count = 0

        elif self._phase == self.EXTENSION:
            self._update_candidate(point)
            if velocity >= self.minimum_velocity_dps and angle > self.extension_return_degrees:
                if self._pending_transition != self.FLEXION:
                    self._pending_transition = self.FLEXION
                    self._pending_count = 1
                else:
                    self._pending_count += 1
                if self._pending_count >= self.debounce_samples:
                    self._phase = self.FLEXION
                    self._pending_transition = None
                    self._pending_count = 0
            else:
                self._pending_transition = None
                self._pending_count = 0

            if self._phase == self.EXTENSION and angle <= self.extension_return_degrees:
                self._return_count += 1
            else:
                self._return_count = 0
            if self._phase == self.EXTENSION and self._return_count >= self.debounce_samples:
                if self._candidate["peak_angle"] >= self.minimum_peak_degrees:
                    completed = self._summarize_candidate(timestamp)
                    self._repetition_count += 1
                    completed["repetition_number"] = self._repetition_count
                    completed["session_id"] = self.session_id
                self._clear_candidate()
                if angle <= self.extension_return_degrees:
                    self._last_rest_point = point

        self._last_timestamp_ms = timestamp
        self._last_wrapped_angle = self.flexion_sign * signed_angle
        self._last_angle = angle
        self._last_velocity = velocity
        return {
            "valid": True,
            "status": "ok",
            "timestamp_ms": timestamp,
            "angle_degrees": angle,
            "phase": self._phase,
            "repetition_count": self._repetition_count,
            "completed_repetition": completed,
            "session_id": self.session_id,
            "measurement_kind": "preliminary_sensor_derived_not_clinically_validated",
        }

    def _update_candidate(self, point):
        candidate = self._candidate
        if candidate is None:
            return
        angle = point["angle"]
        candidate["minimum_angle"] = min(candidate["minimum_angle"], angle)
        candidate["maximum_angle"] = max(candidate["maximum_angle"], angle)
        if angle > candidate["peak_angle"]:
            candidate["peak_angle"] = angle
            candidate["peak_timestamp_ms"] = point["timestamp_ms"]

    def _summarize_candidate(self, ended_at_ms):
        candidate = self._candidate
        start = candidate["started_at_ms"]
        peak = candidate["peak_timestamp_ms"]
        total_ms = ended_at_ms - start
        concentric_ms = peak - start
        eccentric_ms = ended_at_ms - peak
        rom = candidate["maximum_angle"] - candidate["minimum_angle"]
        return {
            "valid": True,
            "status": "complete_cycle",
            "measurement_kind": "preliminary_sensor_derived_not_clinically_validated",
            "started_at_ms": start,
            "peak_at_ms": peak,
            "ended_at_ms": ended_at_ms,
            "minimum_angle_degrees": candidate["minimum_angle"],
            "maximum_angle_degrees": candidate["maximum_angle"],
            "peak_angle_degrees": candidate["peak_angle"],
            "rom_degrees": rom,
            "concentric_duration_seconds": concentric_ms / 1000.0,
            "eccentric_duration_seconds": eccentric_ms / 1000.0,
            "total_duration_seconds": total_ms / 1000.0,
            "concentric_speed_degrees_per_second": (
                rom / (concentric_ms / 1000.0) if concentric_ms > 0 else None
            ),
            "eccentric_speed_degrees_per_second": (
                rom / (eccentric_ms / 1000.0) if eccentric_ms > 0 else None
            ),
            "mean_speed_degrees_per_second": (
                rom / (total_ms / 1000.0) if total_ms > 0 else None
            ),
        }
