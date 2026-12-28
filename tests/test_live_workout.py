"""Mocked repository checks for the read-only live workout snapshot."""

import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from src.analytics.live_workout import get_live_workout_snapshot


NOW = datetime(2026, 11, 25, 12, 0, 0)


class LiveWorkoutSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.db_session = object()
        session_context = MagicMock()
        session_context.__enter__.return_value = self.db_session
        self.session_scope = self.stack.enter_context(
            patch("src.analytics.live_workout.session_scope", return_value=session_context)
        )
        self.get_records = self.stack.enter_context(
            patch("src.analytics.live_workout.get_records", return_value=[])
        )
        self.get_sessions = self.stack.enter_context(
            patch("src.analytics.live_workout.get_sessions_by_athlete", return_value=[])
        )
        self.get_record = self.stack.enter_context(
            patch("src.analytics.live_workout.get_record_by_id", return_value=None)
        )
        self.get_repetitions = self.stack.enter_context(
            patch("src.analytics.live_workout.get_repetition_records", return_value=[])
        )
        self.get_measurements = self.stack.enter_context(
            patch("src.analytics.live_workout.get_biomechanical_measurements", return_value=[])
        )
        self.get_imu = self.stack.enter_context(
            patch("src.analytics.live_workout.get_imu_sensor_data", return_value=[])
        )

    def set_open_sessions(self, rows):
        self.get_records.return_value = rows
        self.get_sessions.return_value = rows

    def test_live_updates_use_latest_values_and_bounded_session_window(self):
        active = {
            "session_id": 51,
            "athlete_id": 7,
            "start_time": NOW - timedelta(seconds=20),
            "end_time": None,
        }
        self.set_open_sessions([active])
        self.get_repetitions.side_effect = [
            [{"session_id": 51, "rep_number": 2}],
            [{"session_id": 51, "rep_number": 3}],
        ]
        self.get_measurements.side_effect = [
            [{"session_id": 51, "recorded_at": NOW - timedelta(seconds=2),
              "elbow_angle": 94.0, "movement_phase": "CURLING_UP"}],
            [{"session_id": 51, "recorded_at": NOW - timedelta(seconds=1),
              "elbow_angle": 88.0, "movement_phase": "TOP"}],
        ]
        first = get_live_workout_snapshot(7, now=NOW, measurement_window=12)
        second = get_live_workout_snapshot(7, first["session_id"], now=NOW, measurement_window=12)

        self.assertEqual(first["status"], "Recording")
        self.assertEqual(first["repetition_count"], 2)
        self.assertEqual(first["latest_elbow_angle"], 94.0)
        self.assertEqual(first["latest_movement_phase"], "CURLING_UP")
        self.assertEqual(second["repetition_count"], 3)
        self.assertEqual(second["latest_elbow_angle"], 88.0)
        self.assertEqual(second["latest_movement_phase"], "TOP")
        self.assertEqual(second["last_measurement_timestamp"], NOW - timedelta(seconds=1))
        self.assertEqual(second["session_duration_seconds"], 20.0)
        self.assertEqual(second["session_id"], 51)
        self.assertFalse(second["imu_available"])
        self.assertTrue(all(call.kwargs["limit"] == 12 for call in self.get_measurements.call_args_list))
        self.assertTrue(all(call.args[0] == {"session_id": 51} for call in self.get_measurements.call_args_list))

    def test_stale_measurement_waits_without_claiming_camera_disconnect(self):
        active = {"session_id": 52, "athlete_id": 7, "start_time": NOW, "end_time": None}
        self.set_open_sessions([active])
        self.get_measurements.return_value = [
            {"session_id": 52, "recorded_at": NOW - timedelta(seconds=30),
             "elbow_angle": 100.0, "movement_phase": "TOP"}
        ]
        snapshot = get_live_workout_snapshot(7, 52, now=NOW)
        self.assertEqual(snapshot["status"], "Waiting for Measurements")
        self.assertEqual(snapshot["latest_elbow_angle"], 100.0)

    def test_multiple_open_sessions_require_explicit_selection(self):
        open_sessions = [
            {"session_id": 61, "athlete_id": 7, "end_time": None},
            {"session_id": 62, "athlete_id": 7, "end_time": None},
        ]
        self.set_open_sessions(open_sessions)
        snapshot = get_live_workout_snapshot(7, now=NOW)
        self.assertTrue(snapshot["needs_session_selection"])
        self.assertIsNone(snapshot["session_id"])
        self.assertIsNone(snapshot["status"])
        self.get_repetitions.assert_not_called()
        self.get_measurements.assert_not_called()

        selected = get_live_workout_snapshot(7, 62, now=NOW)
        self.assertEqual(selected["session_id"], 62)
        self.assertEqual(selected["session"]["session_id"], 62)

    def test_rejects_session_owned_by_another_athlete_before_child_reads(self):
        self.get_record.return_value = {
            "session_id": 71,
            "athlete_id": 8,
            "start_time": NOW,
            "end_time": None,
        }
        snapshot = get_live_workout_snapshot(7, 71, now=NOW)
        self.assertFalse(snapshot["valid_session"])
        self.assertIsNone(snapshot["session"])
        self.assertEqual(snapshot["athlete_id"], 7)
        self.get_repetitions.assert_not_called()
        self.get_measurements.assert_not_called()
        self.get_imu.assert_not_called()

    def test_empty_data_reports_no_active_workout_and_no_imu(self):
        snapshot = get_live_workout_snapshot(7, now=NOW)
        self.assertEqual(snapshot["status"], "No Active Workout")
        self.assertEqual(snapshot["repetition_count"], None)
        self.assertEqual(snapshot["measurements"], [])
        self.assertFalse(snapshot["imu_available"])

    def test_completed_session_status_and_duration(self):
        completed = {
            "session_id": 81,
            "athlete_id": 7,
            "start_time": NOW - timedelta(seconds=90),
            "end_time": NOW - timedelta(seconds=10),
            "duration_seconds": 80.0,
        }
        self.get_record.return_value = completed
        self.get_repetitions.return_value = [{"session_id": 81, "rep_number": 4}]
        snapshot = get_live_workout_snapshot(7, 81, now=NOW)
        self.assertEqual(snapshot["status"], "Completed")
        self.assertEqual(snapshot["session_duration_seconds"], 80.0)
        self.assertEqual(snapshot["repetition_count"], 4)

    def test_missing_imu_is_unavailable_not_fabricated(self):
        active = {"session_id": 91, "athlete_id": 7, "start_time": NOW, "end_time": None}
        self.set_open_sessions([active])
        self.get_measurements.return_value = [
            {"session_id": 91, "recorded_at": NOW, "elbow_angle": 80.0,
             "movement_phase": "TOP"}
        ]
        self.get_imu.return_value = []
        snapshot = get_live_workout_snapshot(7, 91, now=NOW)
        self.assertFalse(snapshot["imu_available"])
        self.assertIsNone(snapshot["imu_last_recorded_at"])


if __name__ == "__main__":
    unittest.main()
