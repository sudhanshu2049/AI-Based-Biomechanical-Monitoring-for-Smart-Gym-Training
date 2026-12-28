"""Streamlit form tests for athlete management with mocked persistence."""

import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.dashboard.components import ATHLETE_SELECTION_KEY


class AthleteManagementDashboardTests(unittest.TestCase):
    app_script = "from src.dashboard.app import main\nmain()"

    def _open_management(self):
        app = AppTest.from_string(self.app_script)
        app.session_state["dashboard_view"] = "Athlete Management"
        app.run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        return app

    def test_registration_form_keeps_blank_demographics_and_selects_new_profile(self):
        athlete = {
            "athlete_id": 77,
            "athlete_name": "Jordan Lee",
            "age": None,
            "height_cm": None,
            "weight_kg": None,
        }
        create = None
        with (
            patch(
                "src.dashboard.app.list_athletes",
                side_effect=lambda **kwargs: [athlete] if create.called else [],
            ),
            patch("src.dashboard.app.create_athlete", return_value=(77,)) as create_mock,
        ):
            create = create_mock
            app = self._open_management()
            next(item for item in app.text_input if item.label == "Full name").set_value("Jordan Lee")
            next(item for item in app.button if item.label == "Register athlete").click().run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        create.assert_called_once_with("Jordan Lee", age=None, height_cm=None, weight_kg=None)
        self.assertEqual(app.session_state[ATHLETE_SELECTION_KEY], 77)
        self.assertTrue(any("Athlete registered" in item.value for item in app.success))
        self.assertTrue(any("REAL ATHLETE" in item.value for item in app.caption))

    def test_registration_passes_confirmed_profile_values_to_service(self):
        athlete = {
            "athlete_id": 82,
            "athlete_name": "Sudhanshu Yadav",
            "age": 21,
            "height_cm": 173,
            "weight_kg": 62,
        }
        create = None
        with (
            patch(
                "src.dashboard.app.list_athletes",
                side_effect=lambda **kwargs: [athlete] if create.called else [],
            ),
            patch("src.dashboard.app.create_athlete", return_value=(82,)) as create_mock,
        ):
            create = create_mock
            app = self._open_management()
            fields = {item.label: item for item in app.text_input}
            fields["Full name"].set_value("Sudhanshu Yadav")
            fields["Age"].set_value("21")
            fields["Height (cm)"].set_value("173")
            fields["Weight (kg)"].set_value("62")
            app.run(timeout=20)
            next(item for item in app.button if item.label == "Register athlete").click().run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        create.assert_called_once_with(
            "Sudhanshu Yadav", age=21, height_cm=173.0, weight_kg=62.0
        )
        self.assertEqual(app.session_state[ATHLETE_SELECTION_KEY], 82)

    def test_database_exception_is_logged_and_shown_safely(self):
        with (
            patch("src.dashboard.app.list_athletes", return_value=[]),
            patch("src.dashboard.app.create_athlete", side_effect=RuntimeError("private db detail")),
            patch("src.dashboard.app.logger.exception") as log_exception,
        ):
            app = self._open_management()
            next(item for item in app.text_input if item.label == "Full name").set_value("Jordan Lee")
            next(item for item in app.button if item.label == "Register athlete").click().run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        log_exception.assert_called_once_with("Athlete registration failed")
        error_text = " ".join(item.value for item in app.error)
        self.assertIn("RuntimeError", error_text)
        self.assertIn("logged in the terminal", error_text)
        self.assertNotIn("private db detail", error_text)

    def test_profile_update_requires_explicit_save(self):
        athlete = {
            "athlete_id": 81,
            "athlete_name": "Taylor Example",
            "age": None,
            "height_cm": None,
            "weight_kg": None,
        }
        with (
            patch("src.dashboard.app.list_athletes", return_value=[athlete]),
            patch("src.dashboard.app.update_athlete", return_value=1) as update,
        ):
            app = self._open_management()
            name_fields = [item for item in app.text_input if item.label == "Full name"]
            self.assertEqual(len(name_fields), 2)  # Registration and edit forms.
            name_fields[1].set_value("Taylor Updated").run(timeout=20)
            update.assert_not_called()

            next(item for item in app.button if item.label == "Save profile changes").click().run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        update.assert_called_once_with(
            81,
            athlete_name="Taylor Updated",
            age=None,
            height_cm=None,
            weight_kg=None,
        )


if __name__ == "__main__":
    unittest.main()
