"""Mocked service tests for athlete registration and profile updates."""

import unittest
from decimal import Decimal
from unittest.mock import patch

from src.database.data_logger import (
    DuplicateAthleteError,
    ProtectedDemoAthleteError,
    create_athlete,
    update_athlete,
)


class AthleteRegistrationTests(unittest.TestCase):
    @patch("src.database.data_logger.save_record", return_value=(44,))
    @patch("src.database.data_logger.list_athletes", return_value=[
        {"athlete_id": 2, "athlete_name": "Demo Athlete"}
    ])
    def test_registers_profile_with_confirmed_values(self, list_athletes, save_record):
        result = create_athlete(
            "Jordan Lee", age=29, height_cm=171.5, weight_kg=66.2
        )
        self.assertEqual(result, (44,))
        save_record.assert_called_once_with(
            "athletes",
            {
                "athlete_name": "Jordan Lee",
                "age": 29,
                "height_cm": 171.5,
                "weight_kg": 66.2,
            },
            session=None,
        )

    @patch("src.database.data_logger.save_record")
    @patch("src.database.data_logger.list_athletes", return_value=[
        {"athlete_id": 15, "athlete_name": "Jordan  Lee"}
    ])
    def test_prevents_duplicate_normalized_full_name(self, list_athletes, save_record):
        with self.assertRaisesRegex(DuplicateAthleteError, "athlete_id: 15"):
            create_athlete("  JORDAN Lee  ")
        save_record.assert_not_called()

    @patch("src.database.data_logger.save_record")
    @patch("src.database.data_logger.list_athletes", return_value=[])
    def test_missing_demographics_remain_none(self, list_athletes, save_record):
        create_athlete("Alex Morgan")
        saved_values = save_record.call_args.args[1]
        self.assertIsNone(saved_values["age"])
        self.assertIsNone(saved_values["height_cm"])
        self.assertIsNone(saved_values["weight_kg"])

    def test_rejects_invalid_registration_values_before_database_calls(self):
        with patch("src.database.data_logger.list_athletes") as list_athletes:
            with patch("src.database.data_logger.save_record") as save_record:
                for values in (
                    {"athlete_name": "  "},
                    {"athlete_name": "A" * 101},
                    {"athlete_name": "Alex", "age": -1},
                    {"athlete_name": "Alex", "age": 65536},
                    {"athlete_name": "Alex", "height_cm": 0},
                    {"athlete_name": "Alex", "weight_kg": 1000},
                ):
                    with self.subTest(values=values), self.assertRaises(ValueError):
                        create_athlete(**values)
                list_athletes.assert_not_called()
                save_record.assert_not_called()


class AthleteEditingTests(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "athlete_id": 44,
            "athlete_name": "Jordan Lee",
            "age": 29,
            "height_cm": Decimal("171.50"),
            "weight_kg": Decimal("66.20"),
        }

    @patch("src.database.data_logger.update_record", return_value=1)
    @patch("src.database.data_logger.list_athletes", return_value=[])
    @patch("src.database.data_logger.get_record_by_id")
    def test_updates_profile_fields_only_and_preserves_session_links(
        self, get_record, list_athletes, update_record
    ):
        get_record.return_value = self.profile
        changed = update_athlete(
            44,
            athlete_name="Jordan Lee-Smith",
            age=30,
            height_cm=172,
            weight_kg=67,
        )
        self.assertEqual(changed, 1)
        update_record.assert_called_once_with(
            "athletes",
            44,
            {
                "athlete_name": "Jordan Lee-Smith",
                "age": 30,
                "height_cm": 172,
                "weight_kg": 67,
            },
            session=None,
        )
        self.assertNotEqual(update_record.call_args.args[0], "workout_sessions")

    @patch("src.database.data_logger.update_record")
    @patch("src.database.data_logger.list_athletes", return_value=[
        {"athlete_id": 44, "athlete_name": "Jordan Lee"},
        {"athlete_id": 45, "athlete_name": "Jordan Lee-Smith"},
    ])
    @patch("src.database.data_logger.get_record_by_id")
    def test_prevents_renaming_into_an_existing_profile(self, get_record, list_athletes, update_record):
        get_record.return_value = self.profile
        with self.assertRaises(DuplicateAthleteError):
            update_athlete(44, athlete_name=" Jordan Lee-Smith ")
        update_record.assert_not_called()

    @patch("src.database.data_logger.update_record")
    @patch("src.database.data_logger.get_record_by_id")
    def test_demo_profiles_cannot_be_edited_or_renamed(self, get_record, update_record):
        get_record.return_value = {"athlete_id": 2, "athlete_name": "Demo Athlete"}
        with self.assertRaises(ProtectedDemoAthleteError):
            update_athlete(2, athlete_name="Jordan Lee")
        update_record.assert_not_called()

    @patch("src.database.data_logger.update_record")
    @patch("src.database.data_logger.get_record_by_id")
    def test_rejects_invalid_edit_and_missing_profile(self, get_record, update_record):
        get_record.return_value = self.profile
        with self.assertRaises(ValueError):
            update_athlete(44, age=-2)
        update_record.assert_not_called()
        get_record.return_value = None
        with self.assertRaises(ValueError):
            update_athlete(99, age=35)
        update_record.assert_not_called()


if __name__ == "__main__":
    unittest.main()
