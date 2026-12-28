"""Streamlit fragment checks for live refresh and explicit session choices."""

import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.dashboard.app import LIVE_REFRESH_SECONDS


def _snapshot(session_id, repetition_count, angle):
    session = {
        "session_id": session_id,
        "athlete_id": 7,
        "exercise_name": "Bicep Curl",
        "selected_arm": "left",
        "start_time": None,
        "end_time": None,
    }
    return {
        "athlete_id": 7,
        "session_id": session_id,
        "session": session,
        "valid_session": True,
        "open_sessions": [session],
        "recent_workouts": [session],
        "status": "Recording",
        "repetition_count": repetition_count,
        "latest_elbow_angle": angle,
        "latest_movement_phase": "CURLING_UP",
        "last_measurement_timestamp": None,
        "session_duration_seconds": 12.0,
        "measurements": [],
        "imu_available": False,
        "imu_last_recorded_at": None,
        "needs_session_selection": False,
    }


class LiveDashboardFragmentTests(unittest.TestCase):
    def test_fragment_uses_five_second_interval_and_updates_on_rerun(self):
        self.assertEqual(LIVE_REFRESH_SECONDS, 5)
        app_script = (
            "from src.dashboard.app import _render_live_view\n"
            "_render_live_view([{'athlete_id': 7, 'athlete_name': 'Demo Athlete'}])"
        )
        with patch(
            "src.dashboard.app.get_live_workout_snapshot",
            side_effect=[_snapshot(55, 2, 93.0), _snapshot(55, 3, 86.0)],
        ) as snapshot_fetch:
            app = AppTest.from_string(app_script).run(timeout=15)
            self.assertEqual(len(app.exception), 0)
            app.run(timeout=15)
            self.assertEqual(len(app.exception), 0)
            self.assertEqual(snapshot_fetch.call_count, 2)
            self.assertEqual(snapshot_fetch.call_args_list[0].args, (7, None))
            self.assertEqual(snapshot_fetch.call_args_list[1].args, (7, 55))

    def test_multiple_sessions_require_an_explicit_selectbox_choice(self):
        first = _snapshot(55, 0, None)["session"]
        second = dict(first, session_id=56)
        no_selection = _snapshot(55, 0, None)
        no_selection.update(
            session_id=None,
            session=None,
            status=None,
            open_sessions=[first, second],
            needs_session_selection=True,
        )
        app_script = (
            "from src.dashboard.app import _render_live_view\n"
            "_render_live_view([{'athlete_id': 7, 'athlete_name': 'Demo Athlete'}])"
        )
        with patch("src.dashboard.app.get_live_workout_snapshot", return_value=no_selection):
            app = AppTest.from_string(app_script).run(timeout=15)
        self.assertEqual(len(app.exception), 0)
        session_picker = next(item for item in app.selectbox if item.label == "Workout session")
        self.assertIsNone(session_picker.value)
        self.assertEqual(len(session_picker.options), 2)
        self.assertTrue(any("Session 55" in str(option) for option in session_picker.options))
        self.assertTrue(any("Session 56" in str(option) for option in session_picker.options))
        self.assertTrue(any("Select the session to monitor" in item.value for item in app.info))

    def test_empty_roster_has_read_only_onboarding_state(self):
        app_script = (
            "from src.dashboard.app import _render_empty_roster\n"
            "_render_empty_roster()"
        )
        with patch("src.dashboard.app.list_athletes", return_value=[]):
            app = AppTest.from_string(app_script).run(timeout=15)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("No athlete profiles" in item.value for item in app.info))
        self.assertTrue(any("athlete CLI" in item.value for item in app.info))


if __name__ == "__main__":
    unittest.main()
