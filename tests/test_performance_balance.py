"""PBS calculation, repository shaping and mocked dashboard tests."""

import unittest
from decimal import Decimal
from unittest.mock import patch

from src.analytics.performance_balance import calculate_pbs
from src.analytics.pbs_service import get_pbs_session_features


def session_features(
    *, session_id, arm, athlete_id=5, repetitions=10,
    rom=100.0, rom_coverage=1.0, fqs=90.0, fqs_coverage=1.0,
    duration=2.0, duration_coverage=1.0,
):
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "exercise_name": "Bicep Curl",
        "selected_arm": arm,
        "repetition_count": repetitions,
        "average_rom_degrees": rom,
        "rom_coverage": rom_coverage,
        "average_fqs": fqs,
        "fqs_coverage": fqs_coverage,
        "average_repetition_duration_seconds": duration,
        "duration_coverage": duration_coverage,
        "imu_raw_sensor_positions_available": {"bicep": False, "forearm": False},
        "imu_raw_available": False,
        "imu_angle_available": False,
    }


class PerformanceBalanceCalculationTests(unittest.TestCase):
    def setUp(self):
        self.left = session_features(session_id=12, arm="left")
        self.right = session_features(session_id=11, arm="right")

    def test_equal_inputs_return_perfect_camera_pbs(self):
        result = calculate_pbs(self.left, self.right, comparison_context_confirmed=True)
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["score_basis"], "camera_only")
        self.assertEqual(result["camera_components"]["rom"]["balance_score"], 100.0)
        self.assertEqual(result["camera_components"]["fqs"]["balance_score"], 100.0)

    def test_normalized_components_are_transparent_and_averaged(self):
        self.left.update({"average_rom_degrees": 90, "average_fqs": 80,
                          "average_repetition_duration_seconds": 2})
        self.right.update({"average_rom_degrees": 100, "average_fqs": 90,
                           "average_repetition_duration_seconds": 4})
        result = calculate_pbs(self.left, self.right, comparison_context_confirmed=True)
        self.assertEqual(result["camera_components"]["rom"]["balance_score"], 90.0)
        self.assertEqual(result["camera_components"]["fqs"]["balance_score"], 90.0)
        self.assertEqual(result["camera_components"]["duration"]["balance_score"], 50.0)
        self.assertEqual(result["camera_balance_score"], 76.67)

    def test_duration_is_omitted_when_coverage_is_insufficient(self):
        self.left["duration_coverage"] = 0.2
        result = calculate_pbs(self.left, self.right, comparison_context_confirmed=True)
        self.assertIsNotNone(result["score"])
        self.assertNotIn("duration", result["camera_components"])
        self.assertTrue(any("duration" in reason for reason in result["excluded_components"]))

    def test_imu_added_only_with_complete_comparable_bilateral_sensor_features(self):
        imu = {
            "time_aligned": True,
            "calibration_comparable": True,
            "left": {"bicep": 2.0, "forearm": 4.0},
            "right": {"bicep": 2.0, "forearm": 2.0},
        }
        result = calculate_pbs(
            self.left, self.right,
            comparison_context_confirmed=True,
            imu_features=imu,
        )
        self.assertEqual(result["imu_balance_score"], 75.0)
        self.assertEqual(result["score"], 87.5)
        self.assertEqual(result["score_basis"], "camera_and_imu_equal_modality_weight")
        self.assertIn("angular-speed", result["interpretation"] or "")

    def test_no_score_without_comparison_confirmation_or_core_data(self):
        unconfirmed = calculate_pbs(self.left, self.right)
        self.assertIsNone(unconfirmed["score"])
        self.assertEqual(unconfirmed["status"], "comparison_context_unconfirmed")

        self.left["fqs_coverage"] = 0.5
        insufficient = calculate_pbs(self.left, self.right, comparison_context_confirmed=True)
        self.assertIsNone(insufficient["score"])
        self.assertEqual(insufficient["status"], "insufficient_data")

    def test_invalid_pair_and_low_rep_count_are_rejected(self):
        with self.assertRaises(ValueError):
            calculate_pbs(
                self.left,
                {**self.right, "athlete_id": 6},
                comparison_context_confirmed=True,
            )
        with self.assertRaises(ValueError):
            calculate_pbs(
                self.left,
                {**self.right, "selected_arm": "left"},
                comparison_context_confirmed=True,
            )
        self.left["repetition_count"] = 2
        result = calculate_pbs(self.left, self.right, comparison_context_confirmed=True)
        self.assertIsNone(result["score"])

    def test_invalid_imu_comparability_does_not_enter_score(self):
        result = calculate_pbs(
            self.left,
            self.right,
            comparison_context_confirmed=True,
            imu_features={
                "time_aligned": True,
                "calibration_comparable": False,
                "left": {"bicep": 2.0, "forearm": 2.0},
                "right": {"bicep": 2.0, "forearm": 2.0},
            },
        )
        self.assertEqual(result["score_basis"], "camera_only")
        self.assertIsNone(result["imu_balance_score"])


class PerformanceBalanceServiceTests(unittest.TestCase):
    @patch("src.analytics.pbs_service.get_imu_sensor_data")
    @patch("src.analytics.pbs_service.get_session_analytics")
    def test_service_uses_existing_fqs_analysis_and_reports_raw_imu_presence(self, get_analytics, get_imu):
        get_analytics.return_value = {
            "session": {"athlete_id": 5, "session_id": 11,
                        "exercise_name": "Bicep Curl", "selected_arm": "right"},
            "repetitions": [
                {"session_id": 11, "rom": Decimal("100.0"), "duration_seconds": Decimal("2.0")}
                for _ in range(4)
            ],
            "biomechanical_measurements": [],
        }
        get_imu.side_effect = [[{"sensor_position": "bicep"}], []]
        result = get_pbs_session_features(5, 11)
        self.assertEqual(result["rom_coverage"], 1.0)
        self.assertEqual(result["average_rom_degrees"], 100.0)
        self.assertEqual(result["average_repetition_duration_seconds"], 2.0)
        self.assertTrue(result["imu_raw_sensor_positions_available"]["bicep"])
        self.assertFalse(result["imu_raw_sensor_positions_available"]["forearm"])
        self.assertFalse(result["imu_angle_available"])

    @patch("src.analytics.pbs_service.get_imu_sensor_data", return_value=[])
    @patch("src.analytics.pbs_service.get_session_analytics")
    def test_service_uses_analyzed_duration_values_and_keeps_stored_summary(self, get_analytics, _imu):
        stored = [102.445, 3.0, None, 5.0]
        analyzed_values = [2.227, 2.0, 4.0, 5.0]
        get_analytics.return_value = {
            "session": {"athlete_id": 5, "session_id": 21, "exercise_name": "Bicep Curl", "selected_arm": "right"},
            "repetitions": [
                {"session_id": 21, "rep_number": i + 1, "rom": 100, "duration_seconds": d}
                for i, d in enumerate(stored)
            ],
            "biomechanical_measurements": [],
        }
        analyzed = [
            {"session_id": 21, "rep_number": i + 1, "rom": 100, "duration_seconds": d}
            for i, d in enumerate(analyzed_values)
        ]
        with patch("src.analytics.pbs_service.analyze_bicep_curl_records") as analysis:
            analysis.return_value = {"repetitions": analyzed, "duration_provenance": {}, "data_quality": {}}
            result = get_pbs_session_features(5, 21)
        self.assertAlmostEqual(result["average_repetition_duration_seconds"], 3.30675)
        self.assertEqual(result["duration_coverage"], 1.0)
        self.assertAlmostEqual(result["stored_average_repetition_duration_seconds"], 36.815)
        self.assertEqual(result["stored_duration_coverage"], 0.75)

    @patch("src.analytics.pbs_service.get_session_analytics", return_value=None)
    def test_service_rejects_unowned_or_missing_session(self, get_analytics):
        self.assertIsNone(get_pbs_session_features(5, 999))


class PerformanceBalanceDashboardTests(unittest.TestCase):
    def _run_pbs_page(self, history, *, confirm=False):
        from streamlit.testing.v1 import AppTest

        athlete = {"athlete_id": 5, "athlete_name": "Test Athlete"}
        features = {
            12: session_features(session_id=12, arm="left"),
            11: session_features(session_id=11, arm="right"),
        }
        with (
            patch("src.dashboard.app.list_athletes", return_value=[athlete]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch(
                "src.dashboard.app.get_pbs_session_features",
                side_effect=lambda athlete_id, session_id: features[session_id],
            ),
        ):
            app = AppTest.from_string("from src.dashboard.app import main\nmain()")
            app.session_state["dashboard_view"] = "Performance Balance Score"
            app.session_state["selected_athlete_id"] = 5
            app.run(timeout=20)
            if confirm:
                app.checkbox[0].set_value(True).run(timeout=20)
            return app

    def test_dashboard_has_explicit_empty_state_when_opposite_arm_missing(self):
        history = [{
            "athlete_id": 5, "session_id": 11, "exercise_name": "Bicep Curl",
            "selected_arm": "right", "repetition_count": 10,
        }]
        app = self._run_pbs_page(history)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("need at least one left-arm and one right-arm" in row.value for row in app.info))

    def test_dashboard_renders_confirmed_camera_only_score(self):
        history = [
            {"athlete_id": 5, "session_id": 12, "exercise_name": "Bicep Curl",
             "selected_arm": "left", "start_time": "2026-11-25 23:57"},
            {"athlete_id": 5, "session_id": 11, "exercise_name": "Bicep Curl",
             "selected_arm": "right", "start_time": "2026-11-25 23:55"},
        ]
        app = self._run_pbs_page(history, confirm=True)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(
            any(metric.label == "PBS" and metric.value == "100.0 / 100" for metric in app.metric),
            f"metrics={[(metric.label, metric.value) for metric in app.metric]} "
            f"info={[row.value for row in app.info]} warnings={[row.value for row in app.warning]}",
        )
        self.assertEqual(len(app.get("plotly_chart")), 1)


if __name__ == "__main__":
    unittest.main()
