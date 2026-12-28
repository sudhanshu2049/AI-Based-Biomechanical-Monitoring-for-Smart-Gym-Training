"""Preliminary right-arm gyroscope bias calibration.

Calibration source: stationary IMU readings stored in MySQL workout session 15.
Calibration date: 26 November 2026. These are gyroscope bias offsets only;
they do not provide complete orientation calibration or sensor fusion.
"""

import math
from collections.abc import Mapping
from types import MappingProxyType


RIGHT_ARM_GYRO_BIAS_DPS = MappingProxyType(
    {
        "bicep": MappingProxyType({"x": 1.9381, "y": -0.2273, "z": -0.5623}),
        "forearm": MappingProxyType({"x": -3.5553, "y": -0.7308, "z": 0.2924}),
    }
)


def correct_gyroscope_bias(sensor_position, gyro_dps):
    """Subtract the right-arm profile bias from raw gyro axes (degrees/second).

    ``sensor_position`` must be ``bicep`` or ``forearm``. The input must map
    exactly the x/y/z axes to finite numeric values. Returns a new dictionary;
    neither input nor calibration profile is modified.
    """
    if not isinstance(sensor_position, str) or sensor_position not in RIGHT_ARM_GYRO_BIAS_DPS:
        raise ValueError("sensor_position must be 'bicep' or 'forearm'")
    if not isinstance(gyro_dps, Mapping) or set(gyro_dps) != {"x", "y", "z"}:
        raise ValueError("gyro_dps must contain exactly x, y, and z")

    bias = RIGHT_ARM_GYRO_BIAS_DPS[sensor_position]
    corrected = {}
    for axis in ("x", "y", "z"):
        raw_value = gyro_dps[axis]
        if (
            isinstance(raw_value, bool)
            or not isinstance(raw_value, (int, float))
            or not math.isfinite(raw_value)
        ):
            raise ValueError(f"gyro_dps.{axis} must be a finite number")
        corrected[axis] = float(raw_value) - bias[axis]
    return corrected


def calibrate_sample_packet(packet, *, selected_arm):
    """Return a sample packet enriched with corrected axes in memory.

    The original ``gyro_dps`` field remains raw for database logging. Corrected
    axes are added separately under ``gyro_corrected_dps`` for downstream
    Python processing. The right-arm profile is rejected for any other or
    unknown selected arm.
    """
    if not isinstance(packet, Mapping) or packet.get("type") != "sample":
        raise ValueError("packet must be a sample packet")
    if selected_arm != "right":
        raise ValueError("right-arm calibration can only be applied to right-arm sessions")
    calibrated = dict(packet)
    calibrated["gyro_corrected_dps"] = correct_gyroscope_bias(
        packet.get("sensor_position"), packet.get("gyro_dps")
    )
    return calibrated
