"""Mocked tests for read-only athlete workout analytics."""

import unittest
from datetime import datetime
from unittest.mock import patch

from src.analytics.athlete_analytics import get_athlete_overview, get_athlete_workout_history
from src.analytics.performance_comparison import compare_athlete_sessions
from src.analytics.session_analytics import get_session_analytics, get_session_summary


T1 = datetime(2026, 1, 10, 10, 0)
T2 = datetime(2026, 1, 12, 10, 0)


class AthleteOverviewTests(unittest.TestCase):
    @patch("src.analytics.athlete_analytics.get_repetitions_by_athlete")
    @patch("src.analytics.athlete_analytics.get_sessions_by_athlete")
    @patch("src.analytics.athlete_analytics.get_record_by_id")
    def test_overview_aggregates_only_scoped_repository_results(self, profile, sessions, reps):
        profile.return_value = {"athlete_id": 4, "athlete_name": "A"}
        sessions.return_value = [
            {"session_id": 10, "athlete_id": 4, "start_time": T1, "duration_seconds": 60},
            {"session_id": 11, "athlete_id": 4, "start_time": T2, "duration_seconds": 90},
        ]
        reps.return_value = [
            {"session_id": 10, "rom": 80, "duration_seconds": 2},
            {"session_id": 11, "rom": 100, "duration_seconds": 4},
        ]
        result = get_athlete_overview(4)
        self.assertEqual(result["total_workout_sessions"], 2)
        self.assertEqual(result["total_completed_repetitions"], 2)
        self.assertEqual(result["total_workout_duration_seconds"], 150)
        self.assertEqual(result["average_rom"], 90)
        self.assertEqual((result["minimum_rom"], result["maximum_rom"]), (80, 100))
        self.assertEqual(result["average_repetition_duration_seconds"], 3)
        self.assertEqual(result["most_recent_workout_date"], T2)
        sessions.assert_called_once_with(4, limit=None)
        reps.assert_called_once_with(4, limit=None)

    @patch("src.analytics.athlete_analytics.get_record_by_id", return_value=None)
    def test_missing_athlete_and_empty_history(self, profile):
        self.assertIsNone(get_athlete_overview(99))

    @patch("src.analytics.athlete_analytics.get_repetitions_by_athlete", return_value=[])
    @patch("src.analytics.athlete_analytics.get_sessions_by_athlete", return_value=[])
    @patch("src.analytics.athlete_analytics.get_record_by_id")
    def test_athlete_without_workouts_gets_zero_totals(self, profile, sessions, reps):
        profile.return_value = {"athlete_id": 5, "athlete_name": "No History"}
        result = get_athlete_overview(5)
        self.assertEqual(result["total_workout_sessions"], 0)
        self.assertEqual(result["total_completed_repetitions"], 0)
        self.assertEqual(result["total_workout_duration_seconds"], 0)
        self.assertIsNone(result["average_rom"])
        self.assertIsNone(result["most_recent_workout_date"])


class WorkoutHistoryTests(unittest.TestCase):
    @patch("src.analytics.athlete_analytics.get_repetitions_by_athlete")
    @patch("src.analytics.athlete_analytics.get_sessions_by_athlete")
    def test_filters_and_counts_repetitions(self, sessions, reps):
        sessions.return_value = [
            {"session_id": 20, "exercise_name": "Curl", "selected_arm": "left",
             "start_time": T1, "end_time": datetime(2026, 1, 10, 10, 1)},
            {"session_id": 21, "exercise_name": "Curl", "selected_arm": "right",
             "start_time": T2, "duration_seconds": 90},
            {"session_id": 22, "exercise_name": "Press", "selected_arm": "left", "start_time": T2},
        ]
        reps.return_value = [
            {"session_id": 20}, {"session_id": 20}, {"session_id": 21}
        ]
        rows = get_athlete_workout_history(
            4, exercise_name="Curl", selected_arm="left", start_date=T1.date(), end_date=T2.date()
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["session_id"], 20)
        self.assertEqual(rows[0]["repetition_count"], 2)
        self.assertEqual(rows[0]["duration_seconds"], 60)

    @patch("src.analytics.athlete_analytics.get_repetitions_by_athlete")
    @patch("src.analytics.athlete_analytics.get_sessions_by_athlete", return_value=[])
    def test_empty_history_does_not_fetch_repetitions(self, sessions, reps):
        self.assertEqual(get_athlete_workout_history(4), [])
        reps.assert_not_called()


class SessionAnalyticsTests(unittest.TestCase):
    @patch("src.analytics.session_analytics.get_biomechanical_measurements")
    @patch("src.analytics.session_analytics.get_repetition_records")
    @patch("src.analytics.session_analytics.get_record_by_id")
    def test_session_stats_preserve_timestamp_and_session_id(self, session_row, reps, measurements):
        session_row.return_value = {"session_id": 30, "athlete_id": 4, "exercise_name": "Curl"}
        reps.return_value = [
            {"session_id": 30, "rep_number": 1, "rom": 75, "duration_seconds": 2.5},
            {"session_id": 30, "rep_number": 2, "rom": 95, "duration_seconds": 3.5},
        ]
        stamp = datetime(2026, 1, 10, 10, 0, 0, 250000)
        measurements.return_value = [
            {"measurement_id": 5, "session_id": 30, "recorded_at": stamp,
             "elbow_angle": 90, "shoulder_angle": 12, "movement_phase": "UP"},
            {"measurement_id": 6, "session_id": 30, "recorded_at": stamp,
             "elbow_angle": 80, "shoulder_angle": None, "movement_phase": "UP"},
        ]
        result = get_session_analytics(4, 30)
        self.assertEqual(result["rom"]["average"], 85)
        self.assertEqual(result["rom"]["minimum"], 75)
        self.assertEqual(result["rom"]["maximum"], 95)
        self.assertEqual(result["repetition_duration_seconds"]["average"], 3)
        self.assertEqual(result["elbow_angle_measurements"][0]["recorded_at"], stamp)
        self.assertEqual(result["elbow_angle_measurements"][0]["session_id"], 30)
        self.assertEqual(result["shoulder_angle_measurements"][0]["shoulder_angle"], 12)
        self.assertEqual(result["movement_phase_distribution"]["UP"]["count"], 2)

    @patch("src.analytics.session_analytics.get_biomechanical_measurements", return_value=[])
    @patch("src.analytics.session_analytics.get_repetition_records", return_value=[])
    @patch("src.analytics.session_analytics.get_record_by_id")
    def test_no_measurements_returns_empty_series_and_zero_stats(self, session_row, reps, measures):
        session_row.return_value = {"session_id": 31, "athlete_id": 4}
        result = get_session_analytics(4, 31)
        self.assertEqual(result["biomechanical_measurements"], [])
        self.assertEqual(result["rom"]["count"], 0)
        self.assertEqual(result["movement_phase_distribution"], {})

    @patch("src.analytics.session_analytics.get_record_by_id", return_value={"session_id": 32, "athlete_id": 8})
    def test_rejects_session_owned_by_another_athlete(self, session_row):
        self.assertIsNone(get_session_analytics(4, 32))

    @patch("src.analytics.session_analytics.get_biomechanical_measurements", return_value=[])
    @patch("src.analytics.session_analytics.get_repetition_records", return_value=[])
    @patch("src.analytics.session_analytics.get_record_by_id")
    def test_summary_contains_session_identity_and_details(self, session_row, reps, measures):
        session_row.return_value = {"session_id": 33, "athlete_id": 4, "selected_arm": "left"}
        summary = get_session_summary(4, 33)
        self.assertEqual(summary["session_id"], 33)
        self.assertEqual(summary["selected_arm"], "left")
        self.assertEqual(summary["repetition_count"], 0)


class PerformanceComparisonTests(unittest.TestCase):
    @patch("src.analytics.performance_comparison.get_biomechanical_measurements_by_athlete")
    @patch("src.analytics.performance_comparison.get_repetitions_by_athlete")
    @patch("src.analytics.performance_comparison.get_sessions_by_athlete")
    def test_comparison_is_athlete_scoped_and_descriptive(self, sessions, reps, measures):
        sessions.return_value = [
            {"session_id": 40, "athlete_id": 4, "selected_arm": "left"},
            {"session_id": 41, "athlete_id": 4, "selected_arm": "right"},
            {"session_id": 49, "athlete_id": 9, "selected_arm": "left"},
        ]
        reps.return_value = [
            {"session_id": 40, "rom": 80, "duration_seconds": 2},
            {"session_id": 41, "rom": 90, "duration_seconds": 3},
        ]
        measures.return_value = [
            {"session_id": 40, "movement_phase": "UP", "elbow_angle": 70},
            {"session_id": 41, "movement_phase": "UP", "elbow_angle": 75},
        ]
        result = compare_athlete_sessions(4, 40, 41)
        self.assertEqual(result["changes_second_minus_first"]["average_rom"], 10)
        self.assertEqual(
            result["changes_second_minus_first"]["elbow_angle_pattern_by_phase_degrees"]["UP"], 5
        )
        self.assertEqual(result["left_vs_right_arm"]["left"]["repetition_count"], 1)
        self.assertEqual(result["left_vs_right_arm"]["right"]["average_rom"], 90)
        self.assertIn("no fatigue", result["interpretation"])

    @patch("src.analytics.performance_comparison.get_sessions_by_athlete", return_value=[])
    def test_does_not_compare_unassigned_or_other_athlete_sessions(self, sessions):
        self.assertIsNone(compare_athlete_sessions(4, 100, 101))


if __name__ == "__main__":
    unittest.main()
