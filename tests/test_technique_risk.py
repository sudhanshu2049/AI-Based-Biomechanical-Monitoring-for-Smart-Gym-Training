import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from src.analytics.technique_risk import get_session_technique_risk
from src.biomechanics.technique_risk import calculate_technique_risk_indicator


def make_repetitions(*, rom=None, durations=None, fqs=None, count=6):
    start = datetime(2026, 11, 26, 12, 0)
    rows = []
    for index in range(count):
        duration = (durations or [2.0] * count)[index]
        rows.append({
            "rep_id": index + 1,
            "rep_number": index + 1,
            "rom": (rom or [60.0] * count)[index],
            "duration_seconds": duration,
            "fqs": (fqs or [80.0] * count)[index],
            "recorded_at": start + timedelta(seconds=3 * index + duration),
        })
    return rows


def make_measurements(repetitions, patterns=None):
    default = ["EXTENDED", "CURLING_UP", "TOP"]
    patterns = patterns or [default] * len(repetitions)
    rows = []
    for rep, phases in zip(repetitions, patterns):
        start = rep["recorded_at"] - timedelta(seconds=rep["duration_seconds"])
        for index, phase in enumerate(phases):
            rows.append({
                "recorded_at": start + timedelta(milliseconds=100 + 400 * index),
                "movement_phase": phase,
            })
    return rows


class TechniqueRiskCalculationTests(unittest.TestCase):
    def test_stable_windows_have_zero_observed_pattern_index(self):
        reps = make_repetitions()
        result = calculate_technique_risk_indicator(reps, make_measurements(reps))
        self.assertEqual(result["status"], "available_experimental")
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["version"], "experimental_camera_only")
        self.assertEqual(result["prior_rep_numbers"], [1, 2, 3])
        self.assertEqual(result["recent_rep_numbers"], [4, 5, 6])

    def test_rom_fqs_duration_variation_and_phase_factors_are_transparent(self):
        reps = make_repetitions(
            rom=[60, 60, 60, 45, 45, 45],
            durations=[2, 2, 2, 2, 2.5, 3],
            fqs=[80, 80, 80, 60, 60, 60],
        )
        stable = ["EXTENDED", "CURLING_UP", "TOP"]
        variable_patterns = [stable, stable, stable, stable, ["EXTENDED"] * 3, ["TOP"] * 3]
        result = calculate_technique_risk_indicator(reps, make_measurements(reps, variable_patterns))
        self.assertAlmostEqual(result["factors"]["rom_reduction"]["value"], 0.25)
        self.assertAlmostEqual(result["factors"]["fqs_deterioration"]["value"], 0.2)
        self.assertGreater(result["factors"]["duration_variation"]["value"], 0)
        self.assertGreater(result["factors"]["movement_phase_inconsistency"]["value"], 0)
        self.assertAlmostEqual(
            result["score"],
            100 * sum(factor["value"] for factor in result["factors"].values()) / len(result["factors"]),
            places=2,
        )

    def test_rolling_trend_compares_newer_windows_without_probability_label(self):
        reps = make_repetitions(
            count=8,
            rom=[60, 60, 60, 55, 55, 55, 45, 45],
            durations=[2, 2, 2, 2, 2.1, 2.2, 2.2, 2.5],
            fqs=[90, 90, 90, 85, 80, 75, 70, 65],
        )
        result = calculate_technique_risk_indicator(reps, make_measurements(reps))
        self.assertGreaterEqual(len(result["trend"]), 2)
        self.assertEqual(result["trend"][-1]["through_rep_number"], 8)
        self.assertIn("not a future-failure prediction", result["interpretation"])

    def test_fewer_than_six_repetitions_is_insufficient(self):
        result = calculate_technique_risk_indicator(make_repetitions(count=5))
        self.assertIsNone(result["score"])
        self.assertEqual(result["status"], "insufficient_data")

    def test_missing_and_invalid_data_are_not_imputed(self):
        reps = make_repetitions()
        for rep in reps:
            rep["fqs"] = None
        for rep in reps[:3]:
            rep["rom"] = float("nan")
        result = calculate_technique_risk_indicator(reps, [])
        self.assertIsNone(result["score"])
        self.assertNotIn("rom_reduction", result["factors"])
        self.assertNotIn("fqs_deterioration", result["factors"])
        self.assertNotIn("movement_phase_inconsistency", result["factors"])

    def test_timestamp_free_measurements_do_not_create_phase_factor(self):
        reps = make_repetitions()
        measurements = [{"movement_phase": "TOP"} for _ in range(30)]
        result = calculate_technique_risk_indicator(reps, measurements)
        self.assertNotIn("movement_phase_inconsistency", result["factors"])


class TechniqueRiskServiceTests(unittest.TestCase):
    @patch("src.analytics.technique_risk.get_session_analytics")
    def test_unowned_session_is_rejected_before_analysis(self, session_analytics):
        session_analytics.return_value = None
        with patch("src.analytics.technique_risk.analyze_bicep_curl_records") as analysis:
            self.assertIsNone(get_session_technique_risk(5, 999))
        analysis.assert_not_called()

    @patch("src.analytics.technique_risk.get_session_analytics")
    def test_existing_fqs_scores_feed_owner_scoped_camera_indicator(self, session_analytics):
        reps = make_repetitions()
        session_analytics.return_value = {
            "session": {
                "session_id": 77,
                "athlete_id": 5,
                "exercise_name": "Bicep Curl",
                "selected_arm": "right",
            },
            "repetitions": reps,
            "biomechanical_measurements": make_measurements(reps),
        }
        with patch("src.analytics.technique_risk.analyze_bicep_curl_records") as analyze:
            analyze.return_value = {"repetitions": reps}
            result = get_session_technique_risk(5, 77)
        self.assertEqual(result["athlete_id"], 5)
        self.assertEqual(result["session_id"], 77)
        self.assertFalse(result["imu_included"])
        self.assertEqual(result["score"], 0.0)

    @patch("src.analytics.technique_risk.get_session_analytics")
    def test_service_passes_analyzed_duration_to_etrI_and_preserves_stored_value(self, session_analytics):
        stored = make_repetitions()
        analyzed = [
            {**row, "duration_seconds": index + 1.0,
             "stored_duration_seconds": row["duration_seconds"],
             "duration_source": "movement_phase_timestamp"}
            for index, row in enumerate(stored)
        ]
        session_analytics.return_value = {
            "session": {"session_id": 21, "athlete_id": 5, "exercise_name": "Bicep Curl", "selected_arm": "right"},
            "repetitions": stored,
            "biomechanical_measurements": [],
        }
        with (
            patch("src.analytics.technique_risk.analyze_bicep_curl_records", return_value={
                "repetitions": analyzed, "duration_provenance": {"source_counts": {"movement_phase_timestamp": 6}},
                "data_quality": {"duration_reconstruction_note": "timestamp-based"},
            }),
            patch("src.analytics.technique_risk.calculate_technique_risk_indicator", return_value={"score": 1}) as calculate,
        ):
            result = get_session_technique_risk(5, 21)
        passed = calculate.call_args.args[0]
        self.assertEqual([row["duration_seconds"] for row in passed], [1, 2, 3, 4, 5, 6])
        self.assertEqual(passed[0]["stored_duration_seconds"], stored[0]["duration_seconds"])
        self.assertEqual(result["duration_provenance"]["source_counts"], {"movement_phase_timestamp": 6})


class TechniqueRiskDashboardTests(unittest.TestCase):
    def _run_page(self, history, result=None):
        from streamlit.testing.v1 import AppTest

        with (
            patch("src.dashboard.app.list_athletes", return_value=[{"athlete_id": 5, "athlete_name": "Test Athlete"}]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch("src.dashboard.app.get_session_technique_risk", return_value=result),
        ):
            app = AppTest.from_string("from src.dashboard.app import main\nmain()")
            app.session_state["dashboard_view"] = "Experimental Technique Risk Indicator"
            app.session_state["selected_athlete_id"] = 5
            app.run(timeout=20)
            return app

    def test_empty_session_history_is_handled(self):
        app = self._run_page([])
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("no labeled failure outcomes" in item.value for item in app.warning))
        self.assertTrue(any("No Bicep Curl sessions" in item.value for item in app.info))

    def test_populated_page_calls_indicator_and_renders_trend(self):
        history = [{
            "athlete_id": 5,
            "session_id": 77,
            "exercise_name": "Bicep Curl",
            "selected_arm": "right",
            "repetition_count": 6,
        }]
        result = {
            "score": 24.0,
            "status": "available_experimental",
            "name": "Experimental Technique Risk Indicator",
            "version": "experimental_camera_only",
            "repetition_count": 6,
            "prior_rep_numbers": [1, 2, 3],
            "recent_rep_numbers": [4, 5, 6],
            "factors": {"rom_reduction": {"value": 0.2, "prior_mean_degrees": 60, "recent_mean_degrees": 48}},
            "trend": [{"through_rep_number": 6, "score": 24.0}],
            "selected_arm": "right",
            "imu_exclusion_reason": "Raw gyro is not elbow angle.",
        }
        app = self._run_page(history, result)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any(metric.label == "Experimental pattern index · not probability" for metric in app.metric))
        self.assertEqual(len(app.get("plotly_chart")), 1)


if __name__ == "__main__":
    unittest.main()
