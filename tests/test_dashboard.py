"""Offline tests for dashboard selection and chart behavior."""

import unittest
from datetime import datetime
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.dashboard.components import (
    scoped_sessions,
    session_label,
    valid_comparison_selection,
    valid_session_selection,
)
from src.dashboard.visualizations import angle_measurement_figure, comparison_figures


class DashboardSelectionTests(unittest.TestCase):
    def setUp(self):
        self.history = [
            {
                "athlete_id": 7,
                "session_id": 101,
                "exercise_name": "Bicep Curl",
                "selected_arm": "left",
                "start_time": datetime(2026, 11, 20, 10, 30),
                "repetition_count": 8,
            },
            {"athlete_id": 8, "session_id": 201, "exercise_name": "Bicep Curl"},
            {"session_id": 999, "exercise_name": "Unassigned legacy session"},
            {"athlete_id": 7, "session_id": None, "exercise_name": "Invalid row"},
        ]

    def test_isolates_sessions_to_selected_athlete(self):
        rows = scoped_sessions(self.history, 7)
        self.assertEqual([row["session_id"] for row in rows], [101])
        self.assertTrue(valid_session_selection(self.history, 7, 101))
        self.assertFalse(valid_session_selection(self.history, 7, 201))
        self.assertFalse(valid_session_selection(self.history, 7, 999))

    def test_empty_history_and_invalid_selections_are_handled(self):
        self.assertEqual(scoped_sessions([], 7), [])
        self.assertFalse(valid_session_selection([], 7, 101))
        self.assertFalse(valid_comparison_selection([], 7, 101, 102))

    def test_comparison_requires_two_distinct_sessions_in_scoped_list(self):
        history = self.history + [
            {"athlete_id": 7, "session_id": 102, "exercise_name": "Bicep Curl"}
        ]
        self.assertTrue(valid_comparison_selection(history, 7, 101, 102))
        self.assertFalse(valid_comparison_selection(history, 7, 101, 101))
        self.assertFalse(valid_comparison_selection(history, 7, 101, 201))

    def test_session_label_is_readable_and_includes_real_id(self):
        label = session_label(self.history[0])
        self.assertIn("Bicep Curl", label)
        self.assertIn("2026-11-20 10:30", label)
        self.assertIn("Session 101", label)


class DashboardChartTests(unittest.TestCase):
    def test_angle_chart_uses_timestamps_angle_axis_and_session_context(self):
        stamp = datetime(2026, 11, 20, 10, 30)
        figure = angle_measurement_figure(
            [{"session_id": 101, "recorded_at": stamp, "elbow_angle": 92}],
            angle_column="elbow_angle",
            title="Measured elbow angle",
            session_id=101,
        )
        self.assertIsNotNone(figure)
        self.assertEqual(figure.layout.xaxis.title.text, "Timestamp")
        self.assertEqual(figure.layout.yaxis.title.text, "Measured elbow angle (degrees)")
        self.assertIn("Session 101", figure.layout.title.text)
        self.assertTrue(str(figure.data[0].x[0]).startswith(stamp.isoformat()))

    def test_missing_angle_series_returns_no_chart(self):
        self.assertIsNone(
            angle_measurement_figure(
                [], angle_column="shoulder_angle", title="Measured shoulder angle", session_id=4
            )
        )

    def test_comparison_charts_separate_measured_values_and_differences(self):
        result = {
            "first_session": {
                "session_id": 1,
                "elbow_angle_pattern_by_phase": {"UP": 60.0},
            },
            "second_session": {
                "session_id": 2,
                "elbow_angle_pattern_by_phase": {"UP": 66.0},
            },
            "changes_second_minus_first": {
                "elbow_angle_pattern_by_phase_degrees": {"UP": 6.0}
            },
        }
        measured, difference = comparison_figures(result)
        self.assertIn("Measured", measured.layout.title.text)
        self.assertIn("Calculated", difference.layout.title.text)
        self.assertEqual(difference.data[0].y[0], 6.0)


class DashboardEmptyStateTests(unittest.TestCase):
    def test_empty_athlete_list_shows_empty_state(self):
        with patch("src.dashboard.app.list_athletes", return_value=[]):
            app = AppTest.from_string(
                "from src.dashboard.app import main\nmain()"
            ).run(timeout=10)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("No athlete profiles" in item.value for item in app.info))

    def test_database_error_shows_safe_message(self):
        with patch("src.dashboard.app.list_athletes", side_effect=RuntimeError("offline")):
            app = AppTest.from_string(
                "from src.dashboard.app import main\nmain()"
            ).run(timeout=10)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("could not be loaded" in item.value for item in app.error))


if __name__ == "__main__":
    unittest.main()
