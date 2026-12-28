"""Focused checks for raw IMU movement magnitudes and athlete/session scoping."""

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from src.analytics.imu_workout_analytics import (
    get_session_imu_movement_analysis,
    vector_magnitude,
)


STAMP = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)


class RawImuMovementTests(unittest.TestCase):
    def test_vector_magnitude_calculations_and_invalid_values(self):
        self.assertEqual(vector_magnitude(1, 2, 2), 3.0)
        self.assertEqual(vector_magnitude(3, 4, 0), 5.0)
        self.assertIsNone(vector_magnitude(None, 0, 0))
        self.assertIsNone(vector_magnitude(float("nan"), 0, 0))
        self.assertIsNone(vector_magnitude(True, 0, 0))

    @patch("src.analytics.imu_workout_analytics.get_imu_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_raw_metrics_grouped_per_sensor_and_invalid_axes_ignored(self, get_session, get_rows):
        get_session.return_value = {"session_id": 9, "athlete_id": 4}
        get_rows.return_value = [
            {"sensor_position": "bicep", "recorded_at": STAMP,
             "accelerometer_x": 1, "accelerometer_y": 2, "accelerometer_z": 2,
             "gyroscope_x": 3, "gyroscope_y": 4, "gyroscope_z": 0},
            {"sensor_position": "bicep", "recorded_at": STAMP,
             "accelerometer_x": 0, "accelerometer_y": 0, "accelerometer_z": 2,
             "gyroscope_x": None, "gyroscope_y": 4, "gyroscope_z": 0},
            {"sensor_position": "forearm", "recorded_at": STAMP,
             "accelerometer_x": 0, "accelerometer_y": 0, "accelerometer_z": 1,
             "gyroscope_x": 0, "gyroscope_y": 0, "gyroscope_z": 2},
        ]
        result = get_session_imu_movement_analysis(4, 9)
        self.assertEqual(result["status"], "available")
        bicep = result["sensors"]["bicep"]
        self.assertEqual(bicep["average_acceleration_magnitude_g"], 2.5)
        self.assertEqual(bicep["peak_acceleration_magnitude_g"], 3.0)
        self.assertEqual(bicep["average_angular_velocity_magnitude_dps"], 5.0)
        self.assertEqual(bicep["peak_angular_velocity_magnitude_dps"], 5.0)
        self.assertEqual(bicep["invalid_gyroscope_samples"], 1)
        self.assertEqual(result["sensors"]["forearm"]["peak_angular_velocity_magnitude_dps"], 2.0)
        get_rows.assert_called_once_with(
            {"session_id": 9}, limit=None, order_by="recorded_at", descending=False
        )

    @patch("src.analytics.imu_workout_analytics.get_imu_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_empty_raw_data_is_reported_without_fabricated_metrics(self, get_session, get_rows):
        get_session.return_value = {"session_id": 9, "athlete_id": 4}
        get_rows.return_value = []
        result = get_session_imu_movement_analysis(4, 9)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["raw_sample_count"], 0)
        for sensor in result["sensors"].values():
            self.assertIsNone(sensor["average_acceleration_magnitude_g"])
            self.assertIsNone(sensor["peak_angular_velocity_magnitude_dps"])
        self.assertEqual(result["time_series"], [])

    @patch("src.analytics.imu_workout_analytics.get_imu_sensor_data")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_wrong_athlete_cannot_read_session_sensor_rows(self, get_session, get_rows):
        get_session.return_value = {"session_id": 9, "athlete_id": 7}
        self.assertIsNone(get_session_imu_movement_analysis(4, 9))
        get_rows.assert_not_called()


if __name__ == "__main__":
    unittest.main()
