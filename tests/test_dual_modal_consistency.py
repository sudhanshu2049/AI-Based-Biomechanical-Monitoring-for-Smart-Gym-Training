"""Offline tests for the experimental, explicitly configured DBCI calculation."""

import unittest
from datetime import datetime, timedelta, timezone

from src.analytics.dual_modal_consistency import (
    REQUIRED_ANGLE_CONVENTION,
    calculate_dbci,
)


START = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)


def sample(stamp, angle, *, athlete_id=5, session_id=17, valid=True):
    return {
        "athlete_id": athlete_id,
        "session_id": session_id,
        "recorded_at": stamp,
        "elbow_angle_degrees": angle,
        "valid": valid,
    }


def calculate(camera, imu, **overrides):
    options = {
        "athlete_id": 5,
        "session_id": 17,
        "imu_clock_offset_seconds": 0.0,
        "matching_tolerance_seconds": 0.25,
        "normalization_tolerance_degrees": 20.0,
        "camera_angle_convention": REQUIRED_ANGLE_CONVENTION,
        "imu_angle_convention": REQUIRED_ANGLE_CONVENTION,
        "alignment_configured": True,
        "neutral_reference_captured": True,
    }
    options.update(overrides)
    return calculate_dbci(camera, imu, **options)


class DualModalConsistencyTests(unittest.TestCase):
    def test_formula_and_one_to_one_pairing(self):
        camera = [sample(START, 20), sample(START + timedelta(seconds=1), 50)]
        imu = [sample(START, 10), sample(START + timedelta(seconds=1), 30)]
        result = calculate(camera, imu)
        self.assertEqual(result["status"], "available_experimental")
        self.assertEqual(result["matched_sample_count"], 2)
        self.assertEqual(result["mean_absolute_angle_difference_degrees"], 15)
        self.assertEqual(result["dbci"], 25.0)

    def test_explicit_offset_and_tolerance_boundary(self):
        camera = [sample(START, 35)]
        imu = [sample(START + timedelta(seconds=0.2), 35)]
        result = calculate(
            camera, imu,
            imu_clock_offset_seconds=-0.1,
            matching_tolerance_seconds=0.101,
        )
        self.assertEqual(result["matched_sample_count"], 1)
        self.assertAlmostEqual(result["paired_samples"][0]["timestamp_residual_seconds"], 0.1)
        self.assertEqual(result["dbci"], 100.0)

    def test_duplicate_candidate_cannot_match_twice(self):
        camera = [sample(START, 0), sample(START + timedelta(seconds=0.1), 1)]
        imu = [sample(START + timedelta(seconds=0.05), 0.5)]
        result = calculate(camera, imu, matching_tolerance_seconds=0.2)
        self.assertEqual(result["matched_sample_count"], 1)
        self.assertEqual(result["matched_sample_percentage"], 50.0)

    def test_missing_invalid_and_unusable_samples_are_excluded(self):
        camera = [sample(START, 20), sample(START, None), sample(None, 30)]
        imu = [sample(START, 20, valid=False), sample(START, 20)]
        result = calculate(camera, imu)
        self.assertEqual(result["camera_invalid_sample_count"], 2)
        self.assertEqual(result["imu_invalid_sample_count"], 1)
        self.assertEqual(result["matched_sample_count"], 1)
        self.assertEqual(result["dbci"], 100.0)

    def test_no_score_when_clock_alignment_or_normalization_is_missing(self):
        camera = [sample(START, 20)]
        imu = [sample(START, 20)]
        for options, expected_reason in (
            ({"imu_clock_offset_seconds": None}, "clock_offset_unconfigured"),
            ({"alignment_configured": False}, "sensor_alignment_unconfigured"),
            ({"normalization_tolerance_degrees": None}, "normalization_tolerance_unconfigured"),
        ):
            result = calculate(camera, imu, **options)
            self.assertIsNone(result["dbci"])
            self.assertIn(expected_reason, result["reasons"])

    def test_invalid_reading_and_mixed_athlete_or_session_are_not_used(self):
        with self.assertRaises(ValueError):
            calculate([sample(START, 20)], [sample(START, 20, athlete_id=4)])
        invalid = calculate([sample(START, 20)], [sample(START, float("nan"))])
        self.assertEqual(invalid["imu_invalid_sample_count"], 1)
        self.assertIsNone(invalid["dbci"])

    def test_empty_and_unsynchronized_samples_return_no_score(self):
        self.assertIsNone(calculate([], [sample(START, 10)])["dbci"])
        result = calculate(
            [sample(START, 10)], [sample(START + timedelta(seconds=4), 10)],
            matching_tolerance_seconds=0.1,
        )
        self.assertEqual(result["status"], "unavailable_no_matched_samples")
        self.assertIsNone(result["dbci"])


if __name__ == "__main__":
    unittest.main()
