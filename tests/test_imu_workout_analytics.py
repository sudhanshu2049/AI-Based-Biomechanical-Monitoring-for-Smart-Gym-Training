"""Analytics and dashboard checks for persisted IMU rep summaries."""

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from src.analytics.imu_workout_analytics import (
    compare_persisted_session_repetitions,
    get_athlete_imu_workout_history,
)


STAMP = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)


def imu_row(*, athlete_id=4, session_id=9, arm="right", rep_number=1, recorded_at=STAMP,
            is_valid=True, measurement_status="preliminary_unvalidated"):
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "arm": arm,
        "rep_number": rep_number,
        "recorded_at": recorded_at,
        "is_valid": is_valid,
        "measurement_status": measurement_status,
        "source_modality": "imu",
        "rom_degrees": 80.0,
        "minimum_angle_degrees": 5.0,
        "maximum_angle_degrees": 85.0,
        "peak_angle_degrees": 85.0,
        "concentric_duration_seconds": 1.0,
        "eccentric_duration_seconds": 1.2,
        "total_duration_seconds": 2.2,
    }


class ImuHistoryAnalyticsTests(unittest.TestCase):
    @patch("src.analytics.imu_workout_analytics.get_imu_repetition_records_by_athlete")
    @patch("src.analytics.imu_workout_analytics.get_sessions_by_athlete")
    def test_history_is_scoped_to_athlete_sessions_and_arm(self, get_sessions, get_reps):
        get_sessions.return_value = [
            {"session_id": 9, "athlete_id": 4, "selected_arm": "right", "start_time": STAMP,
             "exercise_name": "Bicep Curl"},
            {"session_id": 10, "athlete_id": 4, "selected_arm": "left", "start_time": STAMP,
             "exercise_name": "Bicep Curl"},
        ]
        get_reps.return_value = [
            imu_row(),
            imu_row(session_id=10, arm="left", rep_number=2),
            imu_row(athlete_id=7, session_id=99),  # must not escape the athlete boundary
        ]
        result = get_athlete_imu_workout_history(4, session_ids=[9], arm="right")
        self.assertEqual([row["session_id"] for row in result["repetitions"]], [9])
        self.assertEqual(result["session_summaries"][0]["imu_repetition_count"], 1)
        get_reps.assert_called_once_with(
            4, session_ids=[9], arm="right", measurement_status=None,
            limit=None, order_by="recorded_at", descending=False,
        )

    @patch("src.analytics.imu_workout_analytics.get_imu_repetition_records_by_athlete")
    @patch("src.analytics.imu_workout_analytics.get_sessions_by_athlete", return_value=[])
    def test_empty_history_returns_empty_collections_without_child_query(self, get_sessions, get_reps):
        result = get_athlete_imu_workout_history(4)
        self.assertEqual(result["repetitions"], [])
        self.assertEqual(result["session_summaries"], [])
        get_reps.assert_not_called()

    @patch("src.analytics.imu_workout_analytics.get_imu_repetition_records_by_athlete")
    @patch("src.analytics.imu_workout_analytics.get_repetition_records")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_comparison_available_only_with_both_valid_timestamped_modalities_and_offset(
        self, get_session, get_camera, get_imu
    ):
        get_session.return_value = {"session_id": 9, "athlete_id": 4, "selected_arm": "right"}
        get_camera.return_value = [{
            "rep_number": 1, "recorded_at": STAMP, "rom": 75.0,
            "duration_seconds": 2.0,
        }]
        get_imu.return_value = [imu_row()]
        missing_offset = compare_persisted_session_repetitions(4, 9)
        self.assertEqual(missing_offset["status"], "unavailable_clock_offset_unconfigured")
        self.assertIsNone(missing_offset["comparison"])
        available = compare_persisted_session_repetitions(
            4, 9, imu_clock_offset_seconds=0.0, tolerance_seconds=0.5
        )
        self.assertEqual(available["status"], "available")
        self.assertEqual(available["comparison"]["matched_repetition_count"], 1)
        self.assertEqual(available["comparison"]["mean_absolute_rom_difference_degrees"], 5.0)

    @patch("src.analytics.imu_workout_analytics.get_imu_repetition_records_by_athlete")
    @patch("src.analytics.imu_workout_analytics.get_repetition_records")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_empty_invalid_and_unusable_timestamps_are_unavailable(self, get_session, get_camera, get_imu):
        get_session.return_value = {"session_id": 9, "athlete_id": 4, "selected_arm": "right"}
        get_camera.return_value = [{"rep_number": 1, "recorded_at": STAMP,
                                    "rom": 75.0, "duration_seconds": 2.0}]
        get_imu.return_value = []
        self.assertEqual(
            compare_persisted_session_repetitions(4, 9, imu_clock_offset_seconds=0)["status"],
            "unavailable_no_imu_repetition_summaries",
        )
        get_imu.return_value = [imu_row(is_valid=False)]
        self.assertEqual(
            compare_persisted_session_repetitions(4, 9, imu_clock_offset_seconds=0)["status"],
            "unavailable_invalid_imu_measurement",
        )
        get_imu.return_value = [imu_row(recorded_at=None)]
        self.assertEqual(
            compare_persisted_session_repetitions(4, 9, imu_clock_offset_seconds=0)["status"],
            "unavailable_timestamps_unusable",
        )

    @patch("src.analytics.imu_workout_analytics.get_imu_repetition_records_by_athlete")
    @patch("src.analytics.imu_workout_analytics.get_repetition_records")
    @patch("src.analytics.imu_workout_analytics.get_record_by_id")
    def test_session_isolation_prevents_other_athletes_data_queries(self, get_session, get_camera, get_imu):
        get_session.return_value = {"session_id": 9, "athlete_id": 7}
        self.assertIsNone(compare_persisted_session_repetitions(4, 9, imu_clock_offset_seconds=0))
        get_camera.assert_not_called()
        get_imu.assert_not_called()


class ImuWorkoutDashboardTests(unittest.TestCase):
    def run_history_page(self, repetitions):
        from streamlit.testing.v1 import AppTest

        athlete = {"athlete_id": 4, "athlete_name": "Real Athlete", "age": 21}
        history = [{"athlete_id": 4, "session_id": 9, "exercise_name": "Bicep Curl",
                    "selected_arm": "right", "start_time": STAMP, "repetition_count": 1}]
        overview = {
            "athlete": athlete,
            "total_workout_sessions": 1,
            "total_completed_repetitions": 1,
            "total_workout_duration_seconds": 10,
            "average_rom": 70.0,
            "minimum_rom": 70.0,
            "maximum_rom": 70.0,
            "average_repetition_duration_seconds": 2.0,
            "most_recent_workout_date": STAMP,
        }
        result = {
            "athlete_id": 4,
            "sessions": [history[0]],
            "repetitions": repetitions,
            "session_summaries": ([{"session_id": 9, "imu_repetition_count": len(repetitions)}]
                                  if repetitions else []),
        }
        with (
            patch("src.dashboard.app.list_athletes", return_value=[athlete]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch("src.dashboard.app.get_athlete_digital_twin", return_value={
                "overview": overview,
                "movement_signature": {"historical_fqs_baseline": None},
                "latest_session_tdi": None,
                "status": "insufficient_history",
            }),
            patch("src.dashboard.app.get_athlete_imu_workout_history", return_value=result),
            patch("src.dashboard.app.get_session_imu_movement_analysis", return_value={
                "status": "empty", "athlete_id": 4, "session_id": 9,
                "raw_sample_count": 0, "sensors": {}, "time_series": [],
            }),
        ):
            app = AppTest.from_string("from src.dashboard.app import main\nmain()").run(timeout=15)
            app.sidebar.radio[0].set_value("IMU Workout History").run(timeout=15)
        self.assertEqual(len(app.exception), 0)
        return app

    def test_empty_imu_history_has_clear_empty_state(self):
        app = self.run_history_page([])
        self.assertTrue(any("No valid persisted IMU repetitions" in item.value for item in app.info))

    def test_populated_imu_history_renders_repetition_metrics(self):
        app = self.run_history_page([imu_row()])
        self.assertTrue(any("IMU repetitions" in item.value for item in app.subheader))
        self.assertGreaterEqual(len(app.dataframe), 2)


if __name__ == "__main__":
    unittest.main()
