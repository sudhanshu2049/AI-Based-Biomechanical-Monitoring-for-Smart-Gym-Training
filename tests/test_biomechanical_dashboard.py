"""Mocked rendering checks for the Phase 5 dashboard views."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


class BiomechanicalDashboardTests(unittest.TestCase):
    def _app(self, page, athlete_id=7):
        app = AppTest.from_string("from src.dashboard.app import main\nmain()")
        app.session_state["dashboard_view"] = page
        app.session_state["selected_athlete_id"] = athlete_id
        return app

    def test_technique_analysis_view_renders_fqs_tdi_and_shoulder_charts(self):
        stamp = datetime(2026, 1, 1)
        session = {"session_id": 19, "athlete_id": 7, "exercise_name": "Bicep Curl",
                   "selected_arm": "left", "start_time": stamp, "end_time": stamp + timedelta(seconds=8)}
        history = [{"session_id": 19, "athlete_id": 7, "exercise_name": "Bicep Curl",
                    "selected_arm": "left", "start_time": stamp, "repetition_count": 4}]
        repetitions, measurements = [], []
        for number in range(1, 5):
            ended = stamp + timedelta(seconds=number * 2)
            repetitions.append({
                "session_id": 19, "rep_id": 100 + number, "rep_number": number,
                "rom": 60, "duration_seconds": 2, "recorded_at": ended,
            })
            for step in (0.5, 1.0, 1.5):
                measurements.append({
                    "session_id": 19,
                    "recorded_at": ended - timedelta(seconds=step),
                    "elbow_angle": 100,
                    "shoulder_angle": 10,
                    "movement_phase": "CURLING_UP",
                })
        analytics = {"session": session, "repetitions": repetitions,
                     "biomechanical_measurements": measurements}
        with (
            patch("src.dashboard.app.list_athletes", return_value=[{
                "athlete_id": 7, "athlete_name": "Athlete Seven", "age": None,
                "height_cm": None, "weight_kg": None,
            }]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch("src.dashboard.app.get_session_analytics", return_value=analytics),
        ):
            app = self._app("Technique Analysis").run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("Biomechanical Intelligence" in row.value for row in app.subheader))
        self.assertTrue(any("Research index implementation status" in row.label for row in app.expander))
        self.assertEqual(len(app.get("plotly_chart")), 3)
        self.assertTrue(any("100.0 / 100" in metric.value for metric in app.metric))
        self.assertTrue(any(metric.label == "Session repetition-duration CV" for metric in app.metric))

    def test_digital_twin_empty_history_renders_insufficient_state(self):
        twin = {
            "athlete": {"athlete_id": 7, "athlete_name": "Athlete Seven", "age": None,
                        "height_cm": None, "weight_kg": None},
            "status": "insufficient_history",
            "movement_signature": {
                "status": "insufficient_history",
                "typical_elbow_rom_degrees": {"average": None, "minimum": None, "maximum": None, "count": 0},
                "typical_shoulder_excursion_degrees": {"average": None, "minimum": None, "maximum": None, "count": 0},
                "average_repetition_duration_seconds": None,
                "historical_fqs_baseline": None,
                "historical_fqs_sample_count": 0,
                "repetition_duration_cv": None,
                "left_arm": {"session_count": 0},
                "right_arm": {"session_count": 0},
                "data_note": "Derived from stored records.",
            },
            "latest_session_tdi": None,
            "historical_development": {
                "session_trends": [],
                "first_to_latest_changes": {},
                "latest_vs_prior_sessions": {
                    key: {"latest_session_value": None, "prior_session_baseline": None,
                          "difference_latest_minus_baseline": None, "prior_sessions_used": 0,
                          "status": "insufficient_history"}
                    for key in ("average_rom", "average_duration_seconds", "average_fqs", "tdi")
                },
                "left_right_comparison": {
                    "interpretation": "Descriptive only", "left": {"session_count": 0},
                    "right": {"session_count": 0},
                },
            },
        }
        with (
            patch("src.dashboard.app.list_athletes", return_value=[{
                "athlete_id": 7, "athlete_name": "Athlete Seven", "age": None,
                "height_cm": None, "weight_kg": None,
            }]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=[]),
            patch("src.dashboard.app.get_athlete_digital_twin", return_value=twin),
        ):
            app = self._app("Digital Twin Profile").run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("Insufficient history" in row.value for row in app.info))
        self.assertTrue(any("Athlete Digital Twin Profile" in row.value for row in app.header))

    def test_session_details_labels_analyzed_and_original_stored_durations(self):
        stamp = datetime(2026, 11, 26, 12, 0, 0)
        session = {"session_id": 21, "athlete_id": 7, "exercise_name": "Bicep Curl",
                   "selected_arm": "right", "start_time": stamp, "end_time": stamp + timedelta(seconds=110)}
        repetitions = [{"session_id": 21, "rep_id": 1, "rep_number": 1, "rom": 108.07,
                        "duration_seconds": 102.445, "recorded_at": stamp + timedelta(seconds=102.445)}]
        measurements = [{"session_id": 21, "recorded_at": stamp + timedelta(seconds=100.218),
                         "elbow_angle": 95.0, "shoulder_angle": 10.0, "movement_phase": "CURLING_UP"}]
        analytics = {
            "session": session, "repetitions": repetitions, "biomechanical_measurements": measurements,
            "repetition_count": 1,
            "rom": {"average": 108.07, "minimum": 108.07, "maximum": 108.07, "count": 1},
            "repetition_duration_seconds": {"average": 102.445, "minimum": 102.445, "maximum": 102.445, "count": 1},
            "elbow_angle_measurements": [], "shoulder_angle_measurements": [],
            "movement_phase_distribution": {},
        }
        history = [{"session_id": 21, "athlete_id": 7, "exercise_name": "Bicep Curl",
                    "selected_arm": "right", "start_time": stamp, "repetition_count": 1}]
        with (
            patch("src.dashboard.app.list_athletes", return_value=[{
                "athlete_id": 7, "athlete_name": "Athlete Seven", "age": None,
                "height_cm": None, "weight_kg": None,
            }]),
            patch("src.dashboard.app.get_athlete_workout_history", return_value=history),
            patch("src.dashboard.app.get_session_analytics", return_value=analytics),
        ):
            app = self._app("Session details", athlete_id=7).run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        values = {metric.label: metric.value for metric in app.metric}
        self.assertEqual(values["Analyzed mean repetition duration"], "2.23 s")
        self.assertEqual(values["Original stored mean repetition duration"], "102.44 s")
        self.assertTrue(any("phase-reconstructed" in row.value for row in app.caption))


if __name__ == "__main__":
    unittest.main()
