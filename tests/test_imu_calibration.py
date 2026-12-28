"""Unit tests for preliminary right-arm gyro bias subtraction."""

import unittest
from datetime import datetime

from src.sensors.imu_calibration import (
    RIGHT_ARM_GYRO_BIAS_DPS,
    calibrate_sample_packet,
    correct_gyroscope_bias,
)
from src.sensors.imu_reader import packet_to_record


class ImuCalibrationTests(unittest.TestCase):
    def test_bicep_bias_is_subtracted_axis_by_axis(self):
        corrected = correct_gyroscope_bias(
            "bicep", {"x": 3.0, "y": 1.0, "z": -1.0}
        )
        self.assertAlmostEqual(corrected["x"], 1.0619)
        self.assertAlmostEqual(corrected["y"], 1.2273)
        self.assertAlmostEqual(corrected["z"], -0.4377)

    def test_forearm_bias_is_subtracted_axis_by_axis(self):
        corrected = correct_gyroscope_bias(
            "forearm", {"x": 1.0, "y": 2.0, "z": 3.0}
        )
        self.assertAlmostEqual(corrected["x"], 4.5553)
        self.assertAlmostEqual(corrected["y"], 2.7308)
        self.assertAlmostEqual(corrected["z"], 2.7076)

    def test_zero_raw_values_yield_negative_bias(self):
        for position, bias in RIGHT_ARM_GYRO_BIAS_DPS.items():
            with self.subTest(position=position):
                corrected = correct_gyroscope_bias(
                    position, {"x": 0.0, "y": 0.0, "z": 0.0}
                )
                for axis in ("x", "y", "z"):
                    self.assertAlmostEqual(corrected[axis], -bias[axis])

    def test_profiles_are_selected_by_sensor_position(self):
        raw = {"x": 0.0, "y": 0.0, "z": 0.0}
        self.assertNotEqual(
            correct_gyroscope_bias("bicep", raw),
            correct_gyroscope_bias("forearm", raw),
        )

    def test_missing_or_invalid_sensor_position_is_rejected(self):
        raw = {"x": 0.0, "y": 0.0, "z": 0.0}
        for position in (None, [], {}, "", "left_bicep", "unknown"):
            with self.subTest(position=position), self.assertRaises(ValueError):
                correct_gyroscope_bias(position, raw)

    def test_invalid_axes_and_non_finite_values_are_rejected(self):
        with self.assertRaises(ValueError):
            correct_gyroscope_bias("bicep", {"x": 0, "y": 0})
        with self.assertRaises(ValueError):
            correct_gyroscope_bias("forearm", {"x": 0, "y": 0, "z": float("nan")})

    def test_sample_enrichment_preserves_raw_gyro_for_database_mapping(self):
        sample = {
            "type": "sample",
            "sensor_position": "bicep",
            "gyro_dps": {"x": 1.9381, "y": -0.2273, "z": -0.5623},
            "accel_g": {"x": 0.0, "y": 0.0, "z": 1.0},
        }
        enriched = calibrate_sample_packet(sample, selected_arm="right")
        self.assertEqual(sample["gyro_dps"]["x"], 1.9381)
        self.assertEqual(enriched["gyro_dps"], sample["gyro_dps"])
        self.assertEqual(enriched["gyro_corrected_dps"], {"x": 0.0, "y": 0.0, "z": 0.0})
        self.assertNotIn("gyro_corrected_dps", sample)
        row = packet_to_record(enriched, 15, datetime(2026, 11, 26))
        self.assertEqual(row["gyroscope_x"], 1.9381)
        self.assertEqual(row["gyroscope_y"], -0.2273)
        self.assertEqual(row["gyroscope_z"], -0.5623)

    def test_packet_calibration_rejects_left_or_unknown_arm(self):
        sample = {
            "type": "sample",
            "sensor_position": "bicep",
            "gyro_dps": {"x": 0, "y": 0, "z": 0},
        }
        for selected_arm in ("left", None, "unknown"):
            with self.subTest(selected_arm=selected_arm), self.assertRaises(ValueError):
                calibrate_sample_packet(sample, selected_arm=selected_arm)


if __name__ == "__main__":
    unittest.main()
