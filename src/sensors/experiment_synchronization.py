"""Estimate ESP32-to-host monotonic clock mapping from receipt observations."""

from __future__ import annotations

import math
from statistics import median

from src.sensors.imu_orientation import UINT32_MAX, UINT32_MODULUS


class DeviceMillisUnwrapper:
    """Extend uint32 ESP32 millis values and distinguish wrap from reboot."""

    def __init__(self):
        self.previous = None
        self.wraps = 0
        self.reset_detected = False

    def update(self, elapsed_ms):
        if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or not 0 <= elapsed_ms <= UINT32_MAX:
            raise ValueError("elapsed_ms must be an unsigned 32-bit integer")
        if self.previous is not None and elapsed_ms < self.previous:
            if self.previous > 0xF0000000 and elapsed_ms < 0x0FFFFFFF:
                self.wraps += UINT32_MODULUS
            else:
                self.reset_detected = True
                return None
        self.previous = elapsed_ms
        return elapsed_ms + self.wraps


def _percentile(values, percentile):
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


class DeviceClockSynchronizer:
    """Fit device elapsed time to Python's host monotonic clock.

    Residuals describe serial queue and receipt jitter in the observed stream;
    they are not a hardware-verified end-to-end timing bound.
    """

    def __init__(self):
        self.unwrapper = DeviceMillisUnwrapper()
        self.micros_unwrapper = DeviceMillisUnwrapper()
        self.observations = []
        self._receipts_by_tick = {}
        self._receipts_by_loop_ms = {}
        self.timestamp_unit = None
        self.mixed_timestamp_sources = False
        self._acquisitions_by_loop_ms = {}

    def observe(self, elapsed_ms, host_monotonic_seconds, sensor_position, *, acquired_at_us=None):
        if sensor_position not in ("bicep", "forearm"):
            raise ValueError("sensor_position must be bicep or forearm")
        if (
            isinstance(host_monotonic_seconds, bool)
            or not isinstance(host_monotonic_seconds, (int, float))
            or not math.isfinite(host_monotonic_seconds)
            or host_monotonic_seconds < 0
        ):
            raise ValueError("host_monotonic_seconds must be finite and non-negative")
        extended_ms = self.unwrapper.update(elapsed_ms)
        if extended_ms is None:
            return {"status": "device_clock_reset", "elapsed_ms_extended": None}
        if acquired_at_us is None:
            unit = "milliseconds"
            tick = extended_ms
            extended_us = None
        else:
            if isinstance(acquired_at_us, bool) or not isinstance(acquired_at_us, int) or not 0 <= acquired_at_us <= UINT32_MAX:
                raise ValueError("acquired_at_us must be an unsigned 32-bit micros() value")
            extended_us = self.micros_unwrapper.update(acquired_at_us)
            if extended_us is None:
                return {"status": "device_clock_reset", "elapsed_ms_extended": extended_ms}
            unit = "microseconds"
            tick = extended_us
            self._acquisitions_by_loop_ms.setdefault(extended_ms, {})[sensor_position] = extended_us
        if self.timestamp_unit is None:
            self.timestamp_unit = unit
        elif unit != self.timestamp_unit:
            self.mixed_timestamp_sources = True
            return {
                "status": "mixed_timestamp_sources",
                "elapsed_ms_extended": extended_ms,
                "acquired_at_us_extended": extended_us,
            }
        receipt = float(host_monotonic_seconds)
        self.observations.append((tick, receipt, sensor_position))
        self._receipts_by_tick.setdefault(tick, {})[sensor_position] = receipt
        self._receipts_by_loop_ms.setdefault(extended_ms, {})[sensor_position] = receipt
        return {
            "status": "observed",
            "elapsed_ms_extended": extended_ms,
            "acquired_at_us_extended": extended_us,
        }

    def fit(
        self,
        *,
        minimum_observations=50,
        minimum_span_seconds=5.0,
        maximum_p95_residual_seconds=0.05,
        maximum_abs_drift_ppm=5000.0,
    ):
        """Fit linear clock mapping and report explicit adequacy conditions."""
        reasons = []
        if self.unwrapper.reset_detected or self.micros_unwrapper.reset_detected:
            reasons.append("esp32_millis_reset_detected")
        if self.mixed_timestamp_sources:
            reasons.append("mixed_timestamp_sources")
        count = len(self.observations)
        if count < minimum_observations:
            reasons.append("too_few_clock_observations")
        if count < 2:
            return {
                "status": "inadequate",
                "adequate_for_experimental_matching": False,
                "reasons": reasons + ["at_least_two_clock_observations_required"],
                "observation_count": count,
                "slope_seconds_per_device_second": None,
                "drift_ppm": None,
                "p50_residual_seconds": None,
                "p95_residual_seconds": None,
                "max_residual_seconds": None,
                "pair_receipt_skew_p95_seconds": None,
            }
        unit = self.timestamp_unit or "milliseconds"
        seconds_per_tick = 1e-6 if unit == "microseconds" else 1e-3
        x_origin = self.observations[0][0]
        x = [(elapsed - x_origin) * seconds_per_tick for elapsed, _, _ in self.observations]
        y = [receipt for _, receipt, _ in self.observations]
        x_mean, y_mean = sum(x) / count, sum(y) / count
        denominator = sum((value - x_mean) ** 2 for value in x)
        if denominator <= 1e-12:
            reasons.append("device_clock_span_too_small")
            slope = None
            intercept_at_origin = None
            residuals = []
            span = 0.0
        else:
            slope = sum((a - x_mean) * (b - y_mean) for a, b in zip(x, y)) / denominator
            intercept = y_mean - slope * x_mean
            intercept_at_origin = intercept
            residuals = [abs(receipt - (intercept + slope * value)) for value, receipt in zip(x, y)]
            span = max(x) - min(x)
        if span < minimum_span_seconds:
            reasons.append("insufficient_device_clock_span")
        p50 = _percentile(residuals, 0.50)
        p95 = _percentile(residuals, 0.95)
        maximum = max(residuals) if residuals else None
        drift_ppm = (slope - 1.0) * 1_000_000 if slope is not None else None
        if p95 is not None and p95 > maximum_p95_residual_seconds:
            reasons.append("serial_receipt_residual_exceeds_limit")
        if drift_ppm is not None and abs(drift_ppm) > maximum_abs_drift_ppm:
            reasons.append("estimated_clock_drift_exceeds_limit")
        pair_skews = [
            abs(pair["bicep"] - pair["forearm"])
            for pair in self._receipts_by_loop_ms.values()
            if "bicep" in pair and "forearm" in pair
        ]
        read_completion_skews_ms = [
            abs(pair["bicep"] - pair["forearm"]) / 1000.0
            for pair in self._acquisitions_by_loop_ms.values()
            if "bicep" in pair and "forearm" in pair
        ]
        return {
            "status": "adequate_experimental" if not reasons else "inadequate",
            "synchronization_classification": "estimated",
            "acquisition_synchronization_established": False,
            "per_sensor_acquisition_timestamps_available": unit == "microseconds",
            "adequate_for_experimental_matching": not reasons,
            "method": f"least_squares_linear_fit_device_{unit}_to_host_monotonic_receipt",
            "timestamp_source": (
                "per-sensor ESP32 micros() sampled after register read, regressed against host receipt time"
                if unit == "microseconds" else
                "ESP32 loop timestamp before sequential I2C reads, regressed against host receipt time"
            ),
            "estimated_host_minus_device_offset_seconds": (
                intercept_at_origin - slope * (x_origin * seconds_per_tick)
                if slope is not None else None
            ),
            "reasons": reasons,
            "observation_count": count,
            "paired_device_ticks": len(pair_skews),
            "paired_receipt_loop_timestamps": len(pair_skews),
            "paired_loop_timestamps": len(read_completion_skews_ms),
            "i2c_read_completion_skew_p95_ms": _percentile(read_completion_skews_ms, 0.95),
            "i2c_read_completion_skew_max_ms": max(read_completion_skews_ms) if read_completion_skews_ms else None,
            "i2c_read_skew_interpretation": (
                "Difference between firmware micros() read-completion stamps; this is not proof that the two IMU internal samples were latched simultaneously."
                if unit == "microseconds" else "Unavailable without per-sensor acquisition timestamps."
            ),
            "device_time_unit": unit,
            "device_time_origin": x_origin,
            "device_elapsed_origin_ms": x_origin if unit == "milliseconds" else None,
            "device_elapsed_origin_us": x_origin if unit == "microseconds" else None,
            "host_monotonic_at_device_origin_seconds": intercept_at_origin,
            "slope_seconds_per_device_second": slope,
            "drift_ppm": drift_ppm,
            "device_span_seconds": span,
            "p50_residual_seconds": p50,
            "p95_residual_seconds": p95,
            "max_residual_seconds": maximum,
            "receipt_residual_p50_seconds": p50,
            "receipt_residual_p95_seconds": p95,
            "receipt_residual_max_seconds": maximum,
            "receipt_residuals_are_not_acquisition_uncertainty": True,
            "pair_receipt_skew_p95_seconds": _percentile(pair_skews, 0.95),
            "limits": {
                "minimum_observations": minimum_observations,
                "minimum_span_seconds": minimum_span_seconds,
                "maximum_p95_residual_seconds": maximum_p95_residual_seconds,
                "maximum_abs_drift_ppm": maximum_abs_drift_ppm,
            },
            "interpretation": (
                "Receipt-time fit estimates a common host-monotonic mapping; residuals include "
                "transport/queue jitter and are not independent synchronization validation."
            ),
        }


def map_device_elapsed_to_host_monotonic(elapsed_ms_extended, fit_result):
    """Map an extended ESP32 tick through a valid fitted model."""
    if not isinstance(fit_result, dict) or fit_result.get("slope_seconds_per_device_second") is None:
        raise ValueError("a fitted device clock mapping is required")
    unit = fit_result.get("device_time_unit", "milliseconds")
    origin = fit_result.get("device_time_origin")
    if origin is None:
        origin = fit_result.get("device_elapsed_origin_us" if unit == "microseconds" else "device_elapsed_origin_ms")
    intercept = fit_result.get("host_monotonic_at_device_origin_seconds")
    slope = fit_result["slope_seconds_per_device_second"]
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
           for value in (elapsed_ms_extended, origin, intercept, slope)):
        raise ValueError("clock mapping values must be finite numbers")
    scale = 1e-6 if unit == "microseconds" else 1e-3
    return float(intercept + slope * (elapsed_ms_extended - origin) * scale)
