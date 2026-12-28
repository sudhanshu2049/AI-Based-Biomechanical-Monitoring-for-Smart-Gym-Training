"""Synthetic synchronization and descriptive camera/IMU comparison tests."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from src.analytics.camera_imu_comparison import (
    compare_repetition_events,
    get_camera_imu_session_snapshot,
)


BASE = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)


def camera_event(seconds, rep=1, *, rom=80.0, duration=2.0, valid=True):
    return {
        "rep_number": rep,
        "recorded_at": BASE + timedelta(seconds=seconds),
        "rom": rom,
        "duration_seconds": duration,
        "valid": valid,
    }


def imu_event(seconds, rep=1, *, rom=70.0, duration=2.4, valid=True):
    return {
        "repetition_number": rep,
        "timestamp": BASE + timedelta(seconds=seconds),
        "rom_degrees": rom,
        "total_duration_seconds": duration,
        "valid": valid,
    }


class SynchronizationTests(unittest.TestCase):
    def compare(self, camera, imu, **kwargs):
        return compare_repetition_events(
            camera,
            imu,
            imu_clock_offset_seconds=0.0,
            tolerance_seconds=0.5,
            **kwargs,
        )

    def test_identical_timestamps_match_and_metrics_are_calculated(self):
        result = self.compare([camera_event(1)], [imu_event(1)])
        self.assertEqual(result["status"], "all_events_matched")
        self.assertEqual(result["matched_repetition_count"], 1)
        pair = result["matched_repetitions"][0]
        self.assertEqual(pair["synchronization_confidence"], 1.0)
        self.assertEqual(pair["camera_rom_degrees"], 80.0)
        self.assertEqual(pair["imu_rom_degrees"], 70.0)
        self.assertEqual(pair["absolute_rom_difference_degrees"], 10.0)
        self.assertEqual(pair["relative_rom_difference_percent_of_camera"], 12.5)
        self.assertAlmostEqual(pair["duration_difference_seconds_imu_minus_camera"], 0.4)
        self.assertAlmostEqual(result["mean_absolute_rom_difference_degrees"], 10.0)
        self.assertAlmostEqual(result["mean_absolute_duration_difference_seconds"], 0.4)

    def test_explicit_constant_offset_aligns_distinct_clock_times(self):
        result = compare_repetition_events(
            [camera_event(10)], [imu_event(8)],
            imu_clock_offset_seconds=2.0, tolerance_seconds=0.01,
        )
        self.assertEqual(result["matched_repetition_count"], 1)
        self.assertEqual(result["mean_timestamp_residual_seconds"], 0.0)

    def test_missing_offset_is_never_assumed_to_be_zero(self):
        result = compare_repetition_events(
            [camera_event(1)], [imu_event(1)], tolerance_seconds=1.0
        )
        self.assertEqual(result["status"], "clock_offset_unconfigured")
        self.assertEqual(result["matched_repetition_count"], 0)
        self.assertEqual(result["unmatched_camera_events"][0]["reason"], "clock_offset_unconfigured")

    def test_empty_comparison_has_no_fabricated_agreement_percentages(self):
        result = compare_repetition_events(
            [], [], imu_clock_offset_seconds=0, tolerance_seconds=0.5
        )
        self.assertEqual(result["status"], "no_repetitions")
        self.assertTrue(result["count_agrees"])
        self.assertIsNone(result["count_agreement_percentage"])
        self.assertIsNone(result["matched_repetition_percentage"])
        self.assertIsNone(result["mean_absolute_rom_difference_degrees"])

    def test_tolerance_boundary_matches_and_just_outside_does_not(self):
        inside = compare_repetition_events(
            [camera_event(1)], [imu_event(2)], imu_clock_offset_seconds=0,
            tolerance_seconds=1.0,
        )
        self.assertEqual(inside["matched_repetition_count"], 1)
        self.assertEqual(inside["mean_synchronization_confidence"], 0.0)
        outside = compare_repetition_events(
            [camera_event(1)], [imu_event(2.001)], imu_clock_offset_seconds=0,
            tolerance_seconds=1.0,
        )
        self.assertEqual(outside["matched_repetition_count"], 0)
        self.assertEqual(outside["unmatched_imu_events"][0]["reason"], "outside_tolerance_or_no_camera_match")

    def test_missing_repetition_reports_counts_and_matched_percentage(self):
        result = self.compare(
            [camera_event(1, 1), camera_event(4, 2)], [imu_event(1, 1)]
        )
        self.assertEqual(result["camera_repetition_count"], 2)
        self.assertEqual(result["imu_repetition_count"], 1)
        self.assertEqual(result["count_discrepancy_imu_minus_camera"], -1)
        self.assertFalse(result["count_agrees"])
        self.assertEqual(result["count_agreement_percentage"], 50.0)
        self.assertEqual(result["matched_repetition_percentage"], 50.0)
        self.assertEqual(result["unmatched_camera_count"], 1)

    def test_one_imu_event_cannot_be_matched_to_two_camera_repetitions(self):
        result = compare_repetition_events(
            [camera_event(0, 1), camera_event(0.8, 2)],
            [imu_event(0.7, 1)],
            imu_clock_offset_seconds=0,
            tolerance_seconds=1.0,
        )
        self.assertEqual(result["matched_repetition_count"], 1)
        self.assertEqual(result["unmatched_camera_count"], 1)
        self.assertEqual(result["unmatched_imu_count"], 0)
        # The optimal monotonic match selects the closer camera event.
        self.assertEqual(result["matched_repetitions"][0]["camera_event_id"], 2)

    def test_latency_and_clock_drift_correction_are_explicit(self):
        camera = [camera_event(9.0)]
        imu = [imu_event(10.0)]
        result = compare_repetition_events(
            camera,
            imu,
            imu_clock_offset_seconds=-0.51,
            imu_latency_seconds=0.5,
            imu_drift_ppm=1000,
            imu_drift_anchor=BASE,
            tolerance_seconds=0.001,
        )
        self.assertEqual(result["matched_repetition_count"], 1)
        self.assertAlmostEqual(result["mean_timestamp_residual_seconds"], 0.0, places=6)

    def test_elapsed_millis_requires_explicit_wall_clock_anchor(self):
        imu = [{"repetition_number": 1, "ended_at_ms": 1500, "rom_degrees": 70,
                "total_duration_seconds": 2.0}]
        result = compare_repetition_events(
            [camera_event(1.5)], imu, imu_clock_offset_seconds=0,
            imu_elapsed_anchor=BASE, tolerance_seconds=0.01,
        )
        self.assertEqual(result["matched_repetition_count"], 1)
        missing_anchor = compare_repetition_events(
            [camera_event(1.5)], imu, imu_clock_offset_seconds=0,
            tolerance_seconds=0.01,
        )
        self.assertEqual(missing_anchor["unmatched_imu_events"][0]["reason"], "invalid_or_unavailable_timestamp")

    def test_naive_timestamps_require_explicit_timezone_and_normalize_iso(self):
        camera = [{"rep_number": 1, "recorded_at": "2026-11-27T15:30:00", "rom": 80,
                   "duration_seconds": 2}]
        imu = [{"rep_number": 1, "recorded_at": "2026-11-27T10:00:00Z", "rom": 75,
                "duration_seconds": 2}]
        no_zone = compare_repetition_events(camera, imu, imu_clock_offset_seconds=0)
        self.assertEqual(no_zone["unmatched_camera_events"][0]["reason"], "invalid_or_unavailable_timestamp")
        zoned = compare_repetition_events(
            camera, imu, imu_clock_offset_seconds=0, naive_utc_offset_minutes=330,
            tolerance_seconds=0.01,
        )
        self.assertEqual(zoned["matched_repetition_count"], 1)

    def test_invalid_and_stale_events_are_rejected(self):
        result = compare_repetition_events(
            [camera_event(1, 1), camera_event(2, 2, valid=False)],
            [imu_event(1, 1)],
            imu_clock_offset_seconds=0,
            tolerance_seconds=1,
            max_event_age_seconds=10,
            reference_time=BASE + timedelta(seconds=100),
        )
        self.assertEqual(result["matched_repetition_count"], 0)
        self.assertEqual(result["unmatched_camera_count"], 2)
        self.assertIn("stale_event", {row["reason"] for row in result["unmatched_camera_events"]})
        self.assertIn("invalid_measurement", {row["reason"] for row in result["unmatched_camera_events"]})

    def test_partial_metrics_do_not_invent_missing_rom_or_duration(self):
        camera = [camera_event(1, rom=None, duration=None)]
        imu = [imu_event(1, rom=75, duration=2.2)]
        result = self.compare(camera, imu)
        pair = result["matched_repetitions"][0]
        self.assertIsNone(pair["absolute_rom_difference_degrees"])
        self.assertIsNone(pair["duration_difference_seconds_imu_minus_camera"])
        self.assertIsNone(result["mean_absolute_rom_difference_degrees"])
        self.assertIsNone(result["mean_absolute_duration_difference_seconds"])

    def test_configuration_errors_are_reported(self):
        with self.assertRaises(ValueError):
            compare_repetition_events([], [], tolerance_seconds=-1, imu_clock_offset_seconds=0)
        with self.assertRaises(ValueError):
            compare_repetition_events([], [], imu_clock_offset_seconds=0, imu_drift_ppm=1)
        with self.assertRaises(ValueError):
            compare_repetition_events([], [], max_event_age_seconds=2)


class StoredSessionSnapshotTests(unittest.TestCase):
    @patch("src.analytics.camera_imu_comparison.get_imu_sensor_data")
    @patch("src.analytics.camera_imu_comparison.get_repetition_records")
    @patch("src.analytics.camera_imu_comparison.get_record_by_id")
    def test_snapshot_keeps_camera_rows_and_marks_imu_analysis_unavailable(
        self, get_session, get_reps, get_imu
    ):
        get_session.return_value = {"session_id": 9, "athlete_id": 4}
        get_reps.return_value = [{"session_id": 9, "rep_number": 1, "rom": 80,
                                  "duration_seconds": 2.0}]
        get_imu.return_value = [{"session_id": 9, "sensor_position": "bicep",
                                 "recorded_at": BASE}]
        result = get_camera_imu_session_snapshot(4, 9)
        self.assertEqual(result["camera_repetition_count"], 1)
        self.assertTrue(result["imu_raw_samples_available"])
        self.assertIsNone(result["imu_repetition_count"])
        self.assertIsNone(result["comparison"])
        self.assertIn("unavailable", result["synchronization_status"])
        get_imu.assert_called_once_with(
            {"session_id": 9}, limit=1, order_by="recorded_at", descending=True
        )

    @patch("src.analytics.camera_imu_comparison.get_imu_sensor_data")
    @patch("src.analytics.camera_imu_comparison.get_repetition_records")
    @patch("src.analytics.camera_imu_comparison.get_record_by_id")
    def test_snapshot_rejects_other_athletes_session_before_child_queries(
        self, get_session, get_reps, get_imu
    ):
        get_session.return_value = {"session_id": 9, "athlete_id": 5}
        self.assertIsNone(get_camera_imu_session_snapshot(4, 9))
        get_reps.assert_not_called()
        get_imu.assert_not_called()


class CameraImuDashboardTests(unittest.TestCase):
    def test_dashboard_page_displays_unavailable_derived_imu_state(self):
        from streamlit.testing.v1 import AppTest

        athletes = [{"athlete_id": 4, "athlete_name": "Real Athlete", "age": 21}]
        history = [{
            "athlete_id": 4,
            "session_id": 9,
            "exercise_name": "Bicep Curl",
            "selected_arm": "right",
            "repetition_count": 1,
        }]
        snapshot = {
            "athlete_id": 4,
            "session_id": 9,
            "session": {"session_id": 9, "athlete_id": 4},
            "camera_repetition_count": 1,
            "camera_repetitions": [{
                "rep_number": 1, "rom": 80.0, "duration_seconds": 2.0,
                "recorded_at": BASE,
            }],
            "imu_raw_samples_available": True,
            "latest_imu_raw_sample": {"sensor_position": "bicep", "recorded_at": BASE},
            "imu_repetition_count": None,
            "synchronization_status": "unavailable_no_persisted_imu_angle_or_repetition_events",
            "comparison": None,
            "limitations": [],
        }
        with (
            patch("src.dashboard.app.list_athletes", return_value=athletes),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch("src.dashboard.app.get_athlete_overview", return_value={
                "athlete": athletes[0],
                "total_workout_sessions": 1,
                "total_completed_repetitions": 1,
                "total_workout_duration_seconds": 0,
                "average_rom": None,
                "minimum_rom": None,
                "maximum_rom": None,
                "average_repetition_duration_seconds": None,
                "most_recent_workout_date": None,
            }),
            patch("src.dashboard.app.get_athlete_digital_twin", return_value={
                "overview": {
                    "athlete": athletes[0],
                    "total_workout_sessions": 1,
                    "total_completed_repetitions": 1,
                    "total_workout_duration_seconds": 0,
                    "average_rom": None,
                    "minimum_rom": None,
                    "maximum_rom": None,
                    "average_repetition_duration_seconds": None,
                    "most_recent_workout_date": None,
                },
                "movement_signature": {"historical_fqs_baseline": None},
                "latest_session_tdi": None,
                "status": "insufficient_history",
            }),
            patch("src.dashboard.app.compare_persisted_session_repetitions", return_value={
                "status": "unavailable_no_imu_repetition_summaries",
                "camera_repetitions": snapshot["camera_repetitions"],
                "imu_repetitions": [],
                "comparison": None,
            }),
        ):
            app = AppTest.from_string("from src.dashboard.app import main\nmain()").run(timeout=10)
            app.sidebar.radio[0].set_value("Camera vs IMU Comparison").run(timeout=10)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("Stored valid IMU repetitions" in metric.label for metric in app.metric))
        self.assertTrue(any("No persisted IMU repetition summaries" in item.value
                            for item in app.info))
        self.assertTrue(any("No DBCI is calculated for this session" in item.value
                            for item in app.info))
        self.assertTrue(any("Stored valid IMU repetitions" in metric.label for metric in app.metric))


if __name__ == "__main__":
    unittest.main()
