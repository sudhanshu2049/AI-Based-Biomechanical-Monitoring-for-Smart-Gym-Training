import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from src.analytics.fatigue_adaptation import get_session_fas
from src.biomechanics.fatigue_adaptation import calculate_fas


def repetitions(*, durations=None, roms=None, fqs=None):
    base = datetime(2026, 11, 26, 12, 0, 0)
    values = []
    for index in range(6):
        duration = (durations or [2.0] * 6)[index]
        values.append({
            "rep_id": index + 1,
            "rep_number": index + 1,
            "duration_seconds": duration,
            "rom": (roms or [60.0] * 6)[index],
            "fqs": (fqs or [90.0] * 6)[index],
            "recorded_at": base + timedelta(seconds=(index * 3) + duration),
        })
    return values


def phase_measurements(rows, patterns=None):
    patterns = patterns or [["EXTENDED", "CURLING_UP", "TOP"]] * 6
    result = []
    for index, rep in enumerate(rows):
        end = rep["recorded_at"]
        for offset, phase in enumerate(patterns[index]):
            result.append({
                "session_id": 3,
                "recorded_at": end - timedelta(seconds=rep["duration_seconds"]) + timedelta(milliseconds=100 + offset * 400),
                "movement_phase": phase,
            })
    return result


class FatigueAdaptationCalculationTests(unittest.TestCase):
    def test_stable_complete_camera_data_scores_100(self):
        rows = repetitions()
        result = calculate_fas(rows, phase_measurements(rows))
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["version"], "camera_only")
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["early_window_rep_numbers"], [1, 2, 3])
        self.assertEqual(result["late_window_rep_numbers"], [4, 5, 6])

    def test_duration_rom_and_fqs_penalties_are_transparent(self):
        rows = repetitions(
            durations=[2, 2, 2, 3, 3, 3],
            roms=[60, 60, 60, 30, 30, 30],
            fqs=[80, 80, 80, 60, 60, 60],
        )
        result = calculate_fas(rows)
        self.assertEqual(result["components"]["duration_slowdown"]["penalty"], 1.0)
        self.assertEqual(result["components"]["rom_drop"]["penalty"], 0.5)
        self.assertAlmostEqual(result["components"]["fqs_drop"]["penalty"], 0.2)
        expected_penalty = sum(
            item["penalty"] for item in result["components"].values()
        ) / len(result["components"])
        self.assertAlmostEqual(result["score"], 100 * (1 - expected_penalty))

    def test_rom_consistency_and_movement_phase_consistency_are_included(self):
        rows = repetitions(roms=[58, 60, 62, 20, 50, 90])
        stable = ["EXTENDED", "CURLING_UP", "TOP"]
        variable = ["EXTENDED", "EXTENDED", "EXTENDED"]
        patterns = [stable] * 3 + [stable, variable, ["TOP"] * 3]
        result = calculate_fas(rows, phase_measurements(rows, patterns))
        self.assertIn("rom_consistency", result["components"])
        self.assertGreater(result["components"]["rom_consistency"]["penalty"], 0)
        self.assertIn("movement_consistency", result["components"])
        self.assertGreater(result["components"]["movement_consistency"]["penalty"], 0)

    def test_insufficient_repetitions_returns_no_score(self):
        result = calculate_fas(repetitions()[:5])
        self.assertIsNone(result["score"])
        self.assertEqual(result["status"], "insufficient_data")

    def test_missing_invalid_values_do_not_get_fabricated(self):
        rows = repetitions()
        for row in rows[:3]:
            row["duration_seconds"] = None
            row["rom"] = float("nan")
            row["fqs"] = 1000
        result = calculate_fas(rows, [
            {"recorded_at": "not-a-timestamp", "movement_phase": "TOP"},
            {"recorded_at": datetime.now(), "movement_phase": None},
        ])
        self.assertIsNone(result["score"])
        self.assertNotIn("duration_slowdown", result["components"])
        self.assertNotIn("rom_drop", result["components"])
        self.assertNotIn("fqs_drop", result["components"])

    def test_unverified_imu_is_excluded_and_verified_experimental_path_is_labeled(self):
        rows = repetitions()
        unverified = {
            "time_alignment_verified": False,
            "calibration_comparable": True,
            "angular_velocity_magnitude": {
                sensor: {"early_mean": 1, "late_mean": 2} for sensor in ("bicep", "forearm")
            },
        }
        camera = calculate_fas(rows, imu_features=unverified)
        self.assertEqual(camera["version"], "camera_only")
        verified = dict(unverified, time_alignment_verified=True)
        experimental = calculate_fas(rows, imu_features=verified)
        self.assertEqual(experimental["version"], "camera_imu_experimental")
        self.assertEqual(experimental["score"], 75.0)
        self.assertIsNotNone(experimental["experimental_imu_score"])


class FatigueAdaptationServiceTests(unittest.TestCase):
    @patch("src.analytics.fatigue_adaptation.get_imu_sensor_data", return_value=[])
    @patch("src.analytics.fatigue_adaptation.get_session_analytics")
    def test_session_ownership_and_camera_only_calculation(self, get_session, _imu):
        get_session.return_value = {
            "session": {"session_id": 30, "athlete_id": 5, "exercise_name": "Bicep Curl", "selected_arm": "left"},
            "repetitions": repetitions(),
            "biomechanical_measurements": [],
        }
        with patch("src.analytics.fatigue_adaptation.analyze_bicep_curl_records") as analysis:
            analysis.return_value = {"repetitions": repetitions()}
            result = get_session_fas(5, 30)
        self.assertEqual(result["athlete_id"], 5)
        self.assertEqual(result["session_id"], 30)
        self.assertEqual(result["version"], "camera_only")
        self.assertFalse(result["imu_included"])

    @patch("src.analytics.fatigue_adaptation.get_imu_sensor_data", return_value=[])
    @patch("src.analytics.fatigue_adaptation.get_session_analytics")
    def test_analyzed_durations_feed_fas_and_stored_values_remain_separate(self, get_session, _imu):
        stored = repetitions(durations=[102.445, 3.867, 6.920, 2.647, 2.557, 2.896])
        analyzed = [
            {**row, "duration_seconds": value, "stored_duration_seconds": row["duration_seconds"],
             "duration_source": "movement_phase_timestamp"}
            for row, value in zip(stored, [2.227, 2.720, 2.105, 2.095, 1.966, 1.911])
        ]
        get_session.return_value = {
            "session": {"session_id": 21, "athlete_id": 5, "exercise_name": "Bicep Curl", "selected_arm": "right"},
            "repetitions": stored,
            "biomechanical_measurements": [],
        }
        with patch("src.analytics.fatigue_adaptation.analyze_bicep_curl_records") as analysis:
            analysis.return_value = {
                "repetitions": analyzed,
                "duration_provenance": {"source_counts": {"movement_phase_timestamp": 6}, "repetitions": []},
                "data_quality": {"duration_reconstruction_note": "phase timestamp reconstruction"},
            }
            result = get_session_fas(5, 21)
        self.assertEqual(result["components"]["duration_slowdown"]["early_mean_seconds"], 2.3506666666666667)
        self.assertAlmostEqual(result["components"]["duration_slowdown"]["late_mean_seconds"], 1.9906666666666666)
        self.assertEqual(analyzed[0]["stored_duration_seconds"], 102.445)
        self.assertEqual(analyzed[0]["duration_seconds"], 2.227)
        self.assertEqual(result["duration_provenance"]["source_counts"], {"movement_phase_timestamp": 6})

    @patch("src.analytics.fatigue_adaptation.get_session_analytics", return_value=None)
    def test_session_from_another_athlete_is_unavailable(self, _get_session):
        self.assertIsNone(get_session_fas(5, 99))


class FatigueAdaptationDashboardTests(unittest.TestCase):
    def test_empty_fas_history_shows_empty_state(self):
        from streamlit.testing.v1 import AppTest

        with (
            patch("src.dashboard.app.list_athletes", return_value=[{"athlete_id": 5, "athlete_name": "Test Athlete"}]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=[]),
        ):
            app = AppTest.from_string("from src.dashboard.app import main\nmain()")
            app.session_state["dashboard_view"] = "Fatigue Adaptation Score"
            app.session_state["selected_athlete_id"] = 5
            app.run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("No Bicep Curl sessions" in item.value for item in app.info))

    def test_dashboard_renders_camera_only_score_and_explanation(self):
        from streamlit.testing.v1 import AppTest

        history = [{
            "athlete_id": 5,
            "session_id": 30,
            "exercise_name": "Bicep Curl",
            "selected_arm": "left",
            "repetition_count": 6,
        }]
        result = {
            "score": 90.0,
            "status": "available",
            "version": "camera_only",
            "repetition_count": 6,
            "early_window_rep_numbers": [1, 2, 3],
            "late_window_rep_numbers": [4, 5, 6],
            "selected_arm": "left",
            "components": {"duration_slowdown": {"penalty": 0.1, "early_mean_seconds": 2, "late_mean_seconds": 2.1}},
            "excluded_components": [],
            "imu_raw_sensor_positions_available": {"bicep": False, "forearm": False},
        }
        with (
            patch("src.dashboard.app.list_athletes", return_value=[{"athlete_id": 5, "athlete_name": "Test Athlete"}]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch("src.dashboard.app.get_session_fas", return_value=result),
        ):
            app = AppTest.from_string("from src.dashboard.app import main\nmain()")
            app.session_state["dashboard_view"] = "Fatigue Adaptation Score"
            app.session_state["selected_athlete_id"] = 5
            app.run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any(metric.label == "Camera-only performance retention" for metric in app.metric))
        self.assertEqual(len(app.get("plotly_chart")), 1)
        self.assertTrue(any("does not measure physiological fatigue" in item.value for item in app.caption))


if __name__ == "__main__":
    unittest.main()
