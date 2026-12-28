"""Regression coverage for duration provenance across downstream analytics."""

import unittest
from datetime import datetime, timedelta

from src.analytics.biomechanical_intelligence import derive_repetition_durations_from_movement_phases
from src.analytics.performance_balance import calculate_pbs
from src.biomechanics.fatigue_adaptation import calculate_fas
from src.biomechanics.technique_risk import calculate_technique_risk_indicator


SESSION21 = [
    # ROM, stored seconds, analyzed seconds, FQS, phase sample counts.
    (108.07, 102.445, 2.227, 75.76, {"CURLING_UP": 5, "RETURNING_DOWN": 4, "EXTENDED": 1}),
    (95.94, 3.867, 2.720, 90.37, {"CURLING_UP": 3, "RETURNING_DOWN": 7, "EXTENDED": 2}),
    (98.61, 6.920, 2.105, 68.90, {"CURLING_UP": 4, "RETURNING_DOWN": 4, "EXTENDED": 1}),
    (91.89, 2.647, 2.095, 82.76, {"CURLING_UP": 5, "RETURNING_DOWN": 3, "EXTENDED": 1}),
    (94.36, 2.557, 1.966, 84.16, {"CURLING_UP": 4, "RETURNING_DOWN": 4, "EXTENDED": 1}),
    (93.56, 2.896, 1.911, 83.06, {"CURLING_UP": 3, "RETURNING_DOWN": 4, "EXTENDED": 1}),
    (94.69, 3.473, 2.320, 87.56, {"CURLING_UP": 3, "TOP": 1, "RETURNING_DOWN": 5, "EXTENDED": 1}),
    (114.59, 20.866, 1.587, 89.25, {"CURLING_UP": 3, "RETURNING_DOWN": 3, "EXTENDED": 1}),
    (94.72, 4.019, 2.881, 90.16, {"CURLING_UP": 3, "RETURNING_DOWN": 8, "EXTENDED": 1}),
    (102.99, 12.542, 9.792, 53.03, {"CURLING_UP": 9, "RETURNING_DOWN": 28, "EXTENDED": 1}),
    (99.53, 15.240, 14.051, 68.28, {"CURLING_UP": 17, "EXTENDED": 5, "TOP": 1, "RETURNING_DOWN": 31}),
]


def session21_fixture():
    origin = datetime(2026, 11, 26, 12, 0, 0)
    repetitions, measurements = [], []
    for index, (rom, stored, analyzed, fqs, counts) in enumerate(SESSION21, start=1):
        end = origin + timedelta(seconds=index * 30)
        start = end - timedelta(seconds=analyzed)
        repetitions.append({
            "session_id": 21, "rep_id": index, "rep_number": index,
            "rom": rom, "duration_seconds": analyzed,
            "stored_duration_seconds": stored, "duration_source": "movement_phase_timestamp",
            "fqs": fqs, "recorded_at": end,
        })
        labels = [phase for phase, count in counts.items() for _ in range(count)]
        if "CURLING_UP" in labels:
            labels.remove("CURLING_UP")
            labels.insert(0, "CURLING_UP")
        for sample_index, phase in enumerate(labels):
            stamp = start + timedelta(seconds=analyzed * sample_index / max(len(labels), 1))
            measurements.append({"session_id": 21, "recorded_at": stamp, "movement_phase": phase})
    return repetitions, measurements


class DurationSourceConsistencyTests(unittest.TestCase):
    def test_session21_reconstruction_preserves_stored_value(self):
        start = datetime(2026, 11, 26, 12, 0, 0)
        end = start + timedelta(seconds=102.445)
        session = {"session_id": 21, "start_time": start}
        reps = [{"session_id": 21, "rep_number": 1, "recorded_at": end, "duration_seconds": 102.445}]
        measurements = [
            {"session_id": 21, "recorded_at": end - timedelta(seconds=2.227), "movement_phase": "CURLING_UP"},
            {"session_id": 22, "recorded_at": end - timedelta(seconds=3), "movement_phase": "CURLING_UP"},
        ]
        result = derive_repetition_durations_from_movement_phases(session, reps, measurements)[0]
        self.assertEqual(result["duration_seconds"], 2.227)
        self.assertEqual(result["_stored_duration_seconds"], 102.445)
        self.assertEqual(reps[0]["duration_seconds"], 102.445)

    def test_missing_phase_data_falls_back_to_stored_duration(self):
        end = datetime(2026, 11, 26, 12, 0, 0)
        session = {"session_id": 21, "start_time": end - timedelta(seconds=5)}
        reps = [{"session_id": 21, "rep_number": 1, "recorded_at": end, "duration_seconds": 4.25}]
        result = derive_repetition_durations_from_movement_phases(session, reps, [])[0]
        self.assertEqual(result["duration_seconds"], 4.25)
        self.assertEqual(result["_duration_source"], "stored_record")

    def test_session21_fas_and_etri_use_analyzed_durations(self):
        reps, measurements = session21_fixture()
        fas = calculate_fas(reps, measurements)
        etri = calculate_technique_risk_indicator(reps, measurements)
        self.assertAlmostEqual(sum(rep["duration_seconds"] for rep in reps) / len(reps), 3.9686363636)
        self.assertEqual(fas["score"], 78.07)
        self.assertAlmostEqual(fas["components"]["duration_slowdown"]["early_mean_seconds"], 2.3506666667)
        self.assertEqual(etri["score"], 29.5)
        self.assertEqual(etri["factors"]["duration_variation"]["value"], 1.0)

    def test_session17_vs_session21_pbs_uses_analyzed_duration_on_both_sides(self):
        left = {
            "athlete_id": 5, "session_id": 17, "exercise_name": "Bicep Curl", "selected_arm": "left",
            "repetition_count": 11, "average_rom_degrees": 109.444545, "rom_coverage": 1.0,
            "average_fqs": 73.864545, "fqs_coverage": 1.0,
            "average_repetition_duration_seconds": 4.616090909, "duration_coverage": 1.0,
            "stored_average_repetition_duration_seconds": 7.415181818,
        }
        right = {
            "athlete_id": 5, "session_id": 21, "exercise_name": "Bicep Curl", "selected_arm": "right",
            "repetition_count": 11, "average_rom_degrees": 98.9954545, "rom_coverage": 1.0,
            "average_fqs": 79.39, "fqs_coverage": 1.0,
            "average_repetition_duration_seconds": 3.968636364, "duration_coverage": 1.0,
            "stored_average_repetition_duration_seconds": 16.133818182,
        }
        result = calculate_pbs(left, right, comparison_context_confirmed=True)
        self.assertEqual(result["score"], 90.3)
        self.assertEqual(result["camera_components"]["duration"]["balance_score"], 85.97)
        self.assertEqual(left["stored_average_repetition_duration_seconds"], 7.415181818)
        self.assertEqual(right["stored_average_repetition_duration_seconds"], 16.133818182)


if __name__ == "__main__":
    unittest.main()
