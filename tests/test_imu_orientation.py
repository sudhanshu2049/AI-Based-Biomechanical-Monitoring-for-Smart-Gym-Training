"""Synthetic checks for preliminary dual-IMU orientation estimation."""

import math
import unittest

from src.sensors.imu_calibration import RIGHT_ARM_GYRO_BIAS_DPS
from src.sensors.imu_orientation import (
    RelativeOrientationEstimator,
    SixAxisComplementaryFilter,
    UINT32_MODULUS,
    quaternion_inverse,
    quaternion_rotate_vector,
)


def sample(position, elapsed_ms, accel, corrected_gyro, arm="right", acquired_at_us=None):
    bias = RIGHT_ARM_GYRO_BIAS_DPS[position] if arm == "right" else {"x": 0, "y": 0, "z": 0}
    corrected_gyro = (
        corrected_gyro
        if isinstance(corrected_gyro, dict)
        else dict(zip(("x", "y", "z"), corrected_gyro))
    )
    raw_gyro = {
        axis: corrected_gyro[axis] + bias[axis]
        for axis in ("x", "y", "z")
    }
    packet = {
        "type": "sample",
        "sensor_position": position,
        "i2c_address": "0x68" if position == "bicep" else "0x69",
        "elapsed_ms": elapsed_ms,
        "accel_g": dict(zip(("x", "y", "z"), accel)),
        "gyro_dps": raw_gyro,
    }
    if acquired_at_us is not None:
        packet["acquired_at_us"] = acquired_at_us
    return packet


class ImuOrientationTests(unittest.TestCase):
    def test_per_sensor_acquisition_microseconds_determine_pair_skew(self):
        estimator = RelativeOrientationEstimator(selected_arm="left", kp=0.0)
        estimator.update(sample("bicep", 10, (0, 0, 1), (0, 0, 0), arm="left", acquired_at_us=100_000))
        result = estimator.update(sample("forearm", 10, (0, 0, 1), (0, 0, 0), arm="left", acquired_at_us=103_500))
        self.assertEqual(result["pair_skew_ms"], 3.5)
        self.assertEqual(result["elapsed_us_extended"], 103_500)
        self.assertEqual(result["timestamp_source"], "microseconds")

    def test_stationary_calibrated_sensors_remain_still_and_relative_identity(self):
        estimator = RelativeOrientationEstimator(selected_arm="right")
        result = None
        for elapsed_ms in range(0, 1010, 10):
            result = estimator.update(sample("bicep", elapsed_ms, (0, 0, 1), (0, 0, 0)))
            result = estimator.update(sample("forearm", elapsed_ms, (0, 0, 1), (0, 0, 0)))
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["q_relative"][0], 1.0, places=5)
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in result["q_bicep"])), 1.0)
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in result["q_forearm"])), 1.0)

    def test_controlled_forearm_z_rotation_integrates_to_approximately_90_degrees(self):
        estimator = RelativeOrientationEstimator(selected_arm="right", kp=0.0)
        result = None
        for elapsed_ms in range(0, 1010, 10):
            result = estimator.update(sample("bicep", elapsed_ms, (0, 0, 1), (0, 0, 0)))
            rate = 90.0 if elapsed_ms > 0 else 0.0
            result = estimator.update(
                sample("forearm", elapsed_ms, (0, 0, 1), (0, 0, rate))
            )
        self.assertIsNotNone(result)
        q = result["q_relative"]
        angle = 2 * math.atan2(q[3], q[0])
        self.assertAlmostEqual(math.degrees(angle), 90.0, delta=1.0)

    def test_accelerometer_gravity_correction_reduces_tilt_error(self):
        filt = SixAxisComplementaryFilter(kp=2.0)
        tilt = math.radians(20)
        measured_up = (0.0, math.sin(tilt), math.cos(tilt))
        for _ in range(400):
            filt.update(
                dict(zip(("x", "y", "z"), measured_up)),
                {"x": 0, "y": 0, "z": 0},
                0.01,
            )
        estimated_up = quaternion_rotate_vector(
            quaternion_inverse(filt.quaternion), (0, 0, 1)
        )
        dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(measured_up, estimated_up))))
        self.assertLess(math.degrees(math.acos(dot)), 1.0)

    def test_relative_quaternion_is_inverse_bicep_times_forearm(self):
        estimator = RelativeOrientationEstimator(selected_arm="left", kp=0.0)
        angle = math.radians(30)
        # Gravity gives these filters known initial x-axis tilts. The test
        # compares the public relative output to its documented quaternion rule.
        accel_forearm = (0.0, math.sin(angle), math.cos(angle))
        estimator.update(sample("bicep", 10, (0, 0, 1), (0, 0, 0), arm="left"))
        result = estimator.update(
            sample("forearm", 10, accel_forearm, (0, 0, 0), arm="left")
        )
        self.assertIsNotNone(result)
        expected = (math.cos(angle / 2), math.sin(angle / 2), 0.0, 0.0)
        for actual, wanted in zip(result["q_relative"], expected):
            self.assertAlmostEqual(actual, wanted)

    def test_missing_invalid_stale_and_delayed_samples_are_safe(self):
        estimator = RelativeOrientationEstimator(selected_arm="right")
        self.assertIsNone(estimator.update(None))
        with self.assertRaises(ValueError):
            estimator.update({"type": "sample", "sensor_position": "wrist"})
        estimator.update(sample("bicep", 100, (0, 0, 1), (0, 0, 0)))
        self.assertIsNone(estimator.update(sample("bicep", 90, (0, 0, 1), (0, 0, 0))))
        # A > max-gap sample reinitializes tilt and does not integrate stale dt.
        self.assertIsNone(estimator.update(sample("bicep", 1000, (0, 0, 1), (0, 0, 0))))
        self.assertEqual(estimator.last_status, "gap_reinitialized")
        self.assertIsNone(estimator.update(sample("forearm", 1000, (0, 0, 1), (0, 0, 0))))
        self.assertEqual(estimator.last_status, "pair_suppressed_after_gap")

    def test_millis_wrap_keeps_the_sampling_interval_small(self):
        estimator = RelativeOrientationEstimator(selected_arm="left", kp=0.0)
        result = None
        for elapsed_ms in (0xFFFFFFF0, 0xFFFFFFFA, 4):
            result = estimator.update(
                sample("bicep", elapsed_ms, (0, 0, 1), (0, 0, 0), arm="left")
            )
            result = estimator.update(
                sample("forearm", elapsed_ms, (0, 0, 1), (0, 0, 0), arm="left")
            )
        self.assertIsNotNone(result)
        self.assertEqual(result["elapsed_ms"], 4)
        self.assertEqual(result["elapsed_ms_extended"], UINT32_MODULUS + 4)
        self.assertEqual(result["pair_skew_ms"], 0)

    def test_relative_output_waits_until_sensor_pair_is_synchronized(self):
        estimator = RelativeOrientationEstimator(
            selected_arm="left", kp=0.0, max_pair_skew_seconds=0.015
        )
        self.assertIsNone(
            estimator.update(sample("bicep", 100, (0, 0, 1), (0, 0, 0), arm="left"))
        )
        self.assertIsNone(
            estimator.update(sample("forearm", 140, (0, 0, 1), (0, 0, 0), arm="left"))
        )
        self.assertEqual(estimator.last_status, "sensor_pair_out_of_sync")
        result = estimator.update(
            sample("bicep", 150, (0, 0, 1), (0, 0, 0), arm="left")
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["pair_skew_ms"], 10)

    def test_right_arm_calibration_is_used_before_gyro_integration(self):
        estimator = RelativeOrientationEstimator(selected_arm="right", kp=0.0)
        estimator.update(sample("bicep", 100, (0, 0, 1), (0, 0, 0)))
        estimator.update(sample("forearm", 100, (0, 0, 1), (0, 0, 0)))
        estimator.update(sample("bicep", 110, (0, 0, 1), (0, 0, 0)))
        result = estimator.update(sample("forearm", 110, (0, 0, 1), (0, 0, 0)))
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["q_forearm"][0], 1.0, places=6)
        self.assertAlmostEqual(result["q_forearm"][3], 0.0, places=6)


if __name__ == "__main__":
    unittest.main()
