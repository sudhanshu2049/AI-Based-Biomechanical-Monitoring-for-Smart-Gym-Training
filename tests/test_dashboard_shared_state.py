"""Dashboard state and rendered dataframe checks with mocked data services."""

import unittest
from unittest.mock import patch

import pyarrow
from streamlit.testing.v1 import AppTest

from src.dashboard.components import ATHLETE_SELECTION_KEY


ATHLETES = [
    {"athlete_id": 2, "athlete_name": "A Demo Athlete", "age": None,
     "height_cm": None, "weight_kg": None},
    {"athlete_id": 4, "athlete_name": "Demo Athlete", "age": 26,
     "height_cm": 178.0, "weight_kg": 74.0},
]


def _overview(athlete_id):
    return {
        "athlete": next(row for row in ATHLETES if row["athlete_id"] == athlete_id),
        "athlete_id": athlete_id,
        "total_workout_sessions": 2,
        "total_completed_repetitions": 26,
        "total_workout_duration_seconds": 1200,
        "average_rom": 100.0,
        "minimum_rom": 80.0,
        "maximum_rom": 120.0,
        "average_repetition_duration_seconds": 2.5,
        "most_recent_workout_date": "2026-11-25",
    }


def _history(athlete_id, **kwargs):
    if athlete_id != 4:
        return []
    return [
        {"athlete_id": 4, "session_id": 9, "exercise_name": "Bicep Curl",
         "selected_arm": "left", "start_time": None, "duration_seconds": 300,
         "repetition_count": 10},
        {"athlete_id": 4, "session_id": 10, "exercise_name": "Bicep Curl",
         "selected_arm": "right", "start_time": None, "duration_seconds": 360,
         "repetition_count": 16},
    ]


def _digital_twin(athlete_id):
    return {
        "athlete_id": athlete_id,
        "status": "insufficient_history",
        "overview": {
            "total_workout_sessions": 0,
            "total_completed_repetitions": 0,
            "total_workout_duration_seconds": 0,
            "average_rom": None,
            "minimum_rom": None,
            "maximum_rom": None,
            "average_repetition_duration_seconds": None,
            "most_recent_workout_date": None,
        },
        "movement_signature": {"historical_fqs_baseline": None},
        "latest_session_tdi": None,
    }


class DashboardSharedStateTests(unittest.TestCase):
    def test_athlete_selection_is_shared_with_live_and_dataframe_pages_render(self):
        active = {
            "session_id": 20,
            "athlete_id": 4,
            "exercise_name": "Bicep Curl",
            "selected_arm": "right",
            "start_time": None,
            "end_time": None,
        }
        live_snapshot = {
            "athlete_id": 4,
            "session_id": 20,
            "session": active,
            "valid_session": True,
            "open_sessions": [active],
            "recent_workouts": [active],
            "status": "Recording",
            "repetition_count": 16,
            "latest_elbow_angle": 87.0,
            "latest_movement_phase": "TOP",
            "last_measurement_timestamp": None,
            "session_duration_seconds": 25.0,
            "measurements": [],
            "imu_available": False,
            "imu_last_recorded_at": None,
            "needs_session_selection": False,
        }
        app_script = "from src.dashboard.app import main\nmain()"
        with (
            patch("src.dashboard.app.list_athletes", return_value=ATHLETES),
            patch("src.dashboard.app.get_athlete_overview", side_effect=_overview) as overview,
            patch("src.dashboard.app.get_athlete_workout_history", side_effect=_history) as history,
            patch("src.dashboard.app.get_athlete_digital_twin", side_effect=_digital_twin),
            patch("src.dashboard.app.get_live_workout_snapshot", return_value=live_snapshot) as live,
        ):
            app = AppTest.from_string(app_script).run(timeout=20)
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(pyarrow.__version__, "25.0.1")

            athlete_widget = next(item for item in app.selectbox if item.label == "Athlete")
            athlete_widget.set_value(4).run(timeout=20)
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(app.session_state[ATHLETE_SELECTION_KEY], 4)
            overview.assert_called_with(4)
            history.assert_called_with(
                4, exercise_name=None, selected_arm=None, start_date=None, end_date=None
            )
            # This renders the Athlete Overview history table through Streamlit/Arrow.
            self.assertEqual(len(app.dataframe), 1)

            app.radio[0].set_value("Workout history").run(timeout=20)
            self.assertEqual(len(app.exception), 0)
            # This separately renders the Workout History dataframe.
            self.assertEqual(len(app.dataframe), 1)
            self.assertEqual(app.session_state[ATHLETE_SELECTION_KEY], 4)

            app.radio[0].set_value("Live Workout").run(timeout=20)
            self.assertEqual(len(app.exception), 0)
            live.assert_called_with(4, None)
            live_athlete_widget = next(item for item in app.selectbox if item.label == "Athlete")
            self.assertEqual(live_athlete_widget.value, 4)
            self.assertEqual(app.session_state[ATHLETE_SELECTION_KEY], 4)

    def test_removed_athlete_does_not_silently_fall_back_to_another(self):
        app_script = "from src.dashboard.app import main\nmain()"
        with (
            patch("src.dashboard.app.list_athletes", return_value=ATHLETES),
            patch("src.dashboard.app.get_athlete_overview", side_effect=_overview),
            patch("src.dashboard.app.get_athlete_workout_history", side_effect=_history),
            patch("src.dashboard.app.get_athlete_digital_twin", side_effect=_digital_twin),
        ):
            app = AppTest.from_string(app_script).run(timeout=20)
            next(item for item in app.selectbox if item.label == "Athlete").set_value(4).run(timeout=20)

            with patch("src.dashboard.app.list_athletes", return_value=[ATHLETES[0]]):
                app.run(timeout=20)
            self.assertEqual(len(app.exception), 0)
            self.assertIsNone(app.session_state[ATHLETE_SELECTION_KEY])
            self.assertTrue(any("previously selected athlete is unavailable" in item.value.lower()
                                for item in app.warning))


if __name__ == "__main__":
    unittest.main()
