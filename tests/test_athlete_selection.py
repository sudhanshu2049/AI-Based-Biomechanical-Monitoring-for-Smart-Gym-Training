"""Offline checks for choosing an athlete before camera capture."""

import unittest

from src.vision.pose_estimation import _select_athlete


class AthleteSelectionTests(unittest.TestCase):
    def test_rejects_unknown_id_then_returns_selected_athlete(self):
        prompts = iter(("999", "12"))
        messages = []
        athletes = [
            {"athlete_id": 12, "athlete_name": "Sample Athlete"},
            {"athlete_id": 13, "athlete_name": "Other Athlete"},
        ]

        selected = _select_athlete(
            athletes=athletes,
            input_fn=lambda prompt: next(prompts),
            output_fn=messages.append,
        )

        self.assertEqual(selected, athletes[0])
        self.assertTrue(any("not in the list" in message for message in messages))

    def test_can_quit_before_camera_or_session_starts(self):
        selected = _select_athlete(
            athletes=[{"athlete_id": 12, "athlete_name": "Sample Athlete"}],
            input_fn=lambda prompt: "q",
            output_fn=lambda message: None,
        )
        self.assertIsNone(selected)


if __name__ == "__main__":
    unittest.main()
