"""Offline tests for FQS, TDI, technique classification, and athlete scoping."""

import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from src.analytics.biomechanical_intelligence import (
    analyze_bicep_curl_records,
    get_athlete_digital_twin,
    get_bicep_curl_session_intelligence,
    derive_repetition_durations_from_movement_phases,
)
from src.analytics.performance_comparison import compare_athlete_arm_performance
from src.biomechanics.form_quality_score import (
    analyze_repetition_set,
    associate_measurements_to_repetitions,
    load_bicep_curl_config,
    score_repetition,
)
from src.biomechanics.technique_degradation import calculate_tdi


def _tempo(durations):
    from statistics import median, pstdev

    avg = sum(durations) / len(durations)
    cv = pstdev(durations) / avg
    return {"median_seconds": median(durations), "cv": cv, "consistent": cv < 0.25, "count": len(durations)}


class FqsTests(unittest.TestCase):
    def setUp(self):
        self.config = load_bicep_curl_config()
        self.rep = {"rep_id": 1, "rep_number": 1, "rom": 60, "duration_seconds": 2}
        self.shoulder = [
            {"recorded_at": datetime(2026, 1, 1, 0, 0, index), "shoulder_angle": 10}
            for index in range(3)
        ]

    def test_perfect_range_and_stable_shoulder_score_one_hundred(self):
        result = score_repetition(
            self.rep, self.shoulder, tempo_statistics=_tempo([2, 2, 2]), config=self.config
        )
        self.assertEqual(result["components"]["rom"]["score"], 100)
        self.assertEqual(result["components"]["shoulder"]["excursion_degrees"], 0)
        self.assertEqual(result["components"]["tempo"]["score"], 100)
        self.assertEqual(result["fqs"], 100)
        self.assertEqual(result["classification"], "Stable recorded movement")
        self.assertEqual(result["issues"], [])

    def test_incomplete_rom_reports_measured_value_and_threshold(self):
        result = score_repetition(
            {**self.rep, "rom": 47.9}, self.shoulder,
            tempo_statistics=_tempo([2, 2, 2]), config=self.config,
        )
        issue = next(issue for issue in result["issues"] if issue["code"] == "incomplete_rom")
        self.assertEqual(issue["measured"], 47.9)
        self.assertEqual(issue["threshold"], 48.0)

    def test_shoulder_compensation_requires_three_valid_samples(self):
        shoulder = [{"shoulder_angle": value} for value in (10, 25, 29)]
        result = score_repetition(
            self.rep, shoulder, tempo_statistics=_tempo([2, 2, 2]), config=self.config
        )
        issue = next(issue for issue in result["issues"] if issue["code"] == "possible_shoulder_compensation")
        self.assertEqual(issue["measured"], 19)
        self.assertIn("does not establish torso swinging", issue["evidence"])
        limited = score_repetition(
            self.rep, shoulder[:2], tempo_statistics=_tempo([2, 2, 2]), config=self.config
        )
        self.assertIsNone(limited["components"]["shoulder"]["score"])
        self.assertNotIn("possible_shoulder_compensation", {i["code"] for i in limited["issues"]})

    def test_repetition_tempo_score_does_not_duplicate_session_cv_issue(self):
        stats = _tempo([1, 2, 3])
        result = score_repetition(
            {**self.rep, "duration_seconds": 3}, self.shoulder,
            tempo_statistics=stats, config=self.config,
        )
        self.assertEqual(result["components"]["tempo"]["score"], 50)
        self.assertNotIn("duration_cv", result["components"]["tempo"])
        self.assertNotIn("inconsistent_tempo", {issue["code"] for issue in result["issues"]})

    def test_session_tempo_cv_is_reported_once_at_session_level(self):
        repetitions = [
            {"rep_id": index, "rep_number": index, "rom": 60, "duration_seconds": duration}
            for index, duration in enumerate((1, 2, 3), start=1)
        ]
        result = analyze_repetition_set(repetitions, [], config=self.config)
        self.assertAlmostEqual(result["tempo_statistics"]["cv"], 0.4082482905)
        self.assertEqual(len(result["session_issues"]), 1)
        self.assertTrue(all("duration_cv" not in row["components"]["tempo"] for row in result["repetitions"]))
        self.assertTrue(all("inconsistent_tempo" not in {issue["code"] for issue in row["issues"]}
                            for row in result["repetitions"]))

    def test_phase_timestamps_reconstruct_duration_without_changing_input_rows(self):
        session_start = datetime(2026, 1, 1, 0, 0, 0)
        prior_end = datetime(2026, 1, 1, 0, 1, 42)
        rep_end = datetime(2026, 1, 1, 0, 1, 45)
        session = {"session_id": 21, "start_time": session_start}
        reps = [
            {"session_id": 21, "rep_id": 1, "rep_number": 1, "recorded_at": prior_end,
             "duration_seconds": 102.0},
            {"session_id": 21, "rep_id": 2, "rep_number": 2, "recorded_at": rep_end,
             "duration_seconds": 3.0},
        ]
        measurements = [
            {"session_id": 21, "recorded_at": session_start + timedelta(seconds=90),
             "movement_phase": "EXTENDED"},
            {"session_id": 21, "recorded_at": prior_end + timedelta(seconds=2),
             "movement_phase": "CURLING_UP"},
            {"session_id": 21, "recorded_at": prior_end + timedelta(seconds=1),
             "movement_phase": "CURLING_UP"},
            {"session_id": 22, "recorded_at": prior_end + timedelta(seconds=0.5),
             "movement_phase": "CURLING_UP"},
        ]
        corrected = derive_repetition_durations_from_movement_phases(session, reps, measurements)
        self.assertEqual(corrected[0]["duration_seconds"], 102.0)
        self.assertEqual(corrected[0]["_duration_source"], "stored_record")
        self.assertEqual(corrected[1]["duration_seconds"], 2.0)
        self.assertEqual(corrected[1]["_duration_source"], "movement_phase_timestamp")
        self.assertEqual(reps[1]["duration_seconds"], 3.0)

    def test_missing_data_coverage_and_boundaries(self):
        result = score_repetition(
            {**self.rep, "rom": None, "duration_seconds": None}, [],
            tempo_statistics={"median_seconds": None, "cv": None, "consistent": None, "count": 0},
            config=self.config,
        )
        self.assertIsNone(result["fqs"])
        self.assertEqual(result["coverage"]["weight"], 0)
        full_rom = score_repetition(
            {**self.rep, "rom": 120}, self.shoulder,
            tempo_statistics=_tempo([2, 2, 2]), config=self.config,
        )
        self.assertEqual(full_rom["components"]["rom"]["score"], 100)

    def test_missing_shoulder_can_score_only_when_remaining_weight_is_sufficient(self):
        result = score_repetition(
            self.rep, [], tempo_statistics=_tempo([2, 2, 2]), config=self.config
        )
        self.assertIsNotNone(result["fqs"])
        self.assertEqual(result["coverage"]["weight"], 0.7)
        no_tempo = score_repetition(
            self.rep, [],
            tempo_statistics={"median_seconds": None, "cv": None, "consistent": None, "count": 1},
            config=self.config,
        )
        self.assertIsNone(no_tempo["fqs"])

    def test_issue_threshold_boundaries(self):
        at_rom_threshold = score_repetition(
            {**self.rep, "rom": 48}, self.shoulder,
            tempo_statistics={"median_seconds": None, "cv": None, "consistent": None, "count": 1},
            config=self.config,
        )
        self.assertNotIn("incomplete_rom", {issue["code"] for issue in at_rom_threshold["issues"]})
        at_shoulder_threshold = score_repetition(
            self.rep,
            [{"shoulder_angle": value} for value in (0, 7.5, 15)],
            tempo_statistics=_tempo([2, 2, 2]), config=self.config,
        )
        self.assertIn("possible_shoulder_compensation", {
            issue["code"] for issue in at_shoulder_threshold["issues"]
        })
        at_tempo_threshold = score_repetition(
            self.rep, self.shoulder,
            tempo_statistics={"median_seconds": 2, "cv": 0.25, "consistent": False, "count": 3},
            config=self.config,
        )
        self.assertNotIn("inconsistent_tempo", {issue["code"] for issue in at_tempo_threshold["issues"]})
        session_result = analyze_repetition_set(
            [
                {"rep_id": index, "rep_number": index, "rom": 60, "duration_seconds": duration}
                for index, duration in enumerate((1, 2, 3), start=1)
            ],
            [],
            config=self.config,
        )
        self.assertIn("inconsistent_tempo", {
            issue["code"] for issue in session_result["session_issues"]
        })

    def test_timestamp_association_assigns_overlapping_sample_only_once(self):
        end = datetime(2026, 1, 1, 0, 0, 5)
        reps = [
            {"rep_id": 1, "rep_number": 1, "recorded_at": end, "duration_seconds": 4},
            {"rep_id": 2, "rep_number": 2, "recorded_at": end + timedelta(seconds=2), "duration_seconds": 4},
        ]
        measurement = {"measurement_id": 1, "recorded_at": end - timedelta(seconds=1), "shoulder_angle": 15}
        assigned = associate_measurements_to_repetitions(reps, [measurement])
        self.assertEqual(sum(len(rows) for rows in assigned.values()), 1)

    def test_repetition_set_uses_only_timestamped_shoulder_values(self):
        end = datetime(2026, 1, 1, 0, 0, 2)
        reps = [{"rep_id": 1, "rep_number": 1, "session_id": 9, "recorded_at": end,
                 "duration_seconds": 2, "rom": 60}]
        measurements = [
            {"session_id": 9, "recorded_at": end - timedelta(seconds=offset), "shoulder_angle": angle}
            for offset, angle in ((1.5, 10), (1, 11), (0.5, 10))
        ]
        result = analyze_repetition_set(reps, measurements)
        self.assertEqual(result["repetitions"][0]["shoulder_association"]["valid_sample_count"], 3)


class TdiTests(unittest.TestCase):
    def _rows(self, values):
        return [{"rep_number": i + 1, "fqs": value} for i, value in enumerate(values)]

    def test_baseline_stable_declining_and_improving_scores(self):
        stable = self._rows([90, 90, 90, 90])
        stable_result = calculate_tdi(stable)
        self.assertEqual(stable_result["baseline_fqs"], 90)
        self.assertEqual(stable[-1]["tdi"], 0)
        self.assertEqual(stable_result["session_tdi"], 0)

        declining = self._rows([90, 80, 100, 70])
        result = calculate_tdi(declining)
        self.assertEqual(result["baseline_fqs"], 90)
        self.assertEqual(declining[3]["tdi"], 20)
        self.assertEqual(result["session_tdi"], 20)

        improving = self._rows([70, 80, 90, 100])
        result = calculate_tdi(improving)
        self.assertEqual(improving[3]["tdi"], 0)
        self.assertEqual(result["session_tdi"], 0)

    def test_missing_scores_and_insufficient_baseline(self):
        rows = self._rows([90, None, 80])
        result = calculate_tdi(rows)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertIsNone(result["baseline_fqs"])
        self.assertTrue(all(row["tdi"] is None for row in rows))


class SessionIsolationTests(unittest.TestCase):
    def setUp(self):
        self.session = {
            "session_id": 9, "athlete_id": 7, "exercise_name": "Bicep Curl",
            "selected_arm": "left", "start_time": datetime(2026, 1, 1),
        }
        self.rep = {
            "session_id": 9, "athlete_id": 7, "rep_id": 99, "rep_number": 1,
            "rom": 60, "duration_seconds": 2, "recorded_at": datetime(2026, 1, 1, 0, 0, 2),
        }

    def test_rejects_other_athlete_and_filters_other_sessions(self):
        other_rep = {**self.rep, "session_id": 10, "rom": 0}
        other_sample = {"session_id": 10, "recorded_at": self.rep["recorded_at"], "shoulder_angle": 90}
        result = analyze_bicep_curl_records(7, self.session, [self.rep, other_rep], [other_sample])
        self.assertEqual(result["rom"]["average"], 60)
        self.assertEqual(result["repetition_count"], 1)
        self.assertEqual(result["data_quality"]["repetitions_with_reliable_shoulder_windows"], 0)
        self.assertIsNone(analyze_bicep_curl_records(8, self.session, [self.rep], []))
        self.assertIsNone(analyze_bicep_curl_records(7, {**self.session, "exercise_name": "Squat"}, [self.rep], []))

    @patch("src.analytics.biomechanical_intelligence.get_session_analytics")
    def test_session_service_reuses_owned_session_analytics(self, get_session):
        get_session.return_value = {
            "session": self.session,
            "repetitions": [self.rep],
            "biomechanical_measurements": [],
        }
        result = get_bicep_curl_session_intelligence(7, 9)
        self.assertEqual(result["athlete_id"], 7)
        get_session.assert_called_once_with(7, 9)

    @patch("src.analytics.biomechanical_intelligence.get_record_by_id")
    @patch("src.analytics.biomechanical_intelligence.is_demo_athlete", return_value=True)
    def test_demo_profile_is_excluded_from_personalized_twin(self, is_demo, get_profile):
        get_profile.return_value = {"athlete_id": 4, "athlete_name": "Demo Athlete"}
        with patch("src.analytics.biomechanical_intelligence.get_sessions_by_athlete") as get_sessions:
            result = get_athlete_digital_twin(4)
        self.assertEqual(result["status"], "demo_profile_excluded")
        get_sessions.assert_not_called()

    @patch("src.analytics.biomechanical_intelligence.get_biomechanical_measurements_by_athlete")
    @patch("src.analytics.biomechanical_intelligence.get_repetitions_by_athlete")
    @patch("src.analytics.biomechanical_intelligence.get_sessions_by_athlete")
    @patch("src.analytics.biomechanical_intelligence.get_record_by_id")
    @patch("src.analytics.biomechanical_intelligence.is_demo_athlete", return_value=False)
    def test_digital_twin_uses_only_selected_athlete_owned_sessions(self, is_demo, profile, sessions, reps, measurements):
        profile.return_value = {"athlete_id": 7, "athlete_name": "Athlete Seven", "age": None,
                                "height_cm": None, "weight_kg": None}
        own = {**self.session, "session_id": 9}
        own_other_exercise = {**self.session, "session_id": 14, "exercise_name": "Squat"}
        foreign = {**self.session, "session_id": 10, "athlete_id": 8}
        sessions.return_value = [own, own_other_exercise, foreign]
        reps.return_value = [
            self.rep,
            {**self.rep, "session_id": 14, "rom": 30},
            {**self.rep, "session_id": 10, "athlete_id": 8, "rom": 1},
        ]
        measurements.return_value = []
        twin = get_athlete_digital_twin(7)
        self.assertEqual(twin["athlete"]["age"], None)
        self.assertEqual([row["session_id"] for row in twin["historical_development"]["session_trends"]], [9])
        self.assertEqual(twin["overview"]["total_workout_sessions"], 2)
        self.assertEqual(twin["overview"]["total_completed_repetitions"], 2)
        self.assertEqual(twin["overview"]["average_rom"], 45)
        self.assertEqual(twin["movement_signature"]["typical_elbow_rom_degrees"]["average"], 60)


class ArmComparisonTests(unittest.TestCase):
    def test_compares_only_bicep_sessions_owned_by_selected_athlete(self):
        sessions = [
            {"session_id": 1, "athlete_id": 7, "exercise_name": "Bicep Curl", "selected_arm": "left"},
            {"session_id": 2, "athlete_id": 7, "exercise_name": "Bicep Curl", "selected_arm": "right"},
            {"session_id": 3, "athlete_id": 8, "exercise_name": "Bicep Curl", "selected_arm": "right"},
            {"session_id": 4, "athlete_id": 7, "exercise_name": "Squat", "selected_arm": "right"},
        ]
        def analysis(session_id, fqs, rom, duration):
            return {
                "athlete_id": 7,
                "session_id": session_id,
                "repetitions": [{
                    "fqs": fqs,
                    "duration_seconds": duration,
                    "components": {
                        "rom": {"measured_rom_degrees": rom},
                        "shoulder": {"excursion_degrees": 5},
                    },
                    "issues": [],
                }],
            }
        result = compare_athlete_arm_performance(
            7, sessions, {1: analysis(1, 90, 55, 2.0), 2: analysis(2, 80, 50, 2.5),
                          3: analysis(3, 10, 10, 10), 4: analysis(4, 1, 1, 20)},
        )
        self.assertEqual(result["left"]["total_repetitions"], 1)
        self.assertEqual(result["right"]["total_repetitions"], 1)
        self.assertEqual(result["differences_right_minus_left"]["average_rom"], -5)
        self.assertEqual(result["status"], "available")


if __name__ == "__main__":
    unittest.main()
