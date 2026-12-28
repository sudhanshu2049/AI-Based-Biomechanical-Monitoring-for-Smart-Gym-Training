"""Synthetic tests for the independent IMU movement analyzer."""

import unittest

from src.sensors.imu_movement_analysis import ImuMovementAnalyzer


def angle_result(timestamp_ms, angle, *, valid=True, skew=0.0):
    return {
        "valid": valid,
        "angle_valid": valid,
        "status": "preliminary_configured_axis_estimate" if valid else "sensor_alignment_unavailable",
        "angle_kind": "unvalidated_configured_hinge_axis_rotation" if valid else "relative_sensor_rotation_not_anatomical_angle",
        "anatomical_angle_validated": False,
        "elapsed_ms_extended": timestamp_ms,
        "pair_skew_ms": skew,
        "signed_angle_degrees": angle if valid else None,
    }


def feed(analyzer, points, *, start_ms=0, step_ms=100):
    results = []
    for index, value in enumerate(points):
        results.append(analyzer.update(angle_result(start_ms + index * step_ms, value)))
    return results


class ImuMovementAnalysisTests(unittest.TestCase):
    def analyzer(self, **kwargs):
        options = {
            "flexion_sign": 1,
            "flexion_start_degrees": 20,
            "extension_return_degrees": 15,
            "minimum_peak_degrees": 60,
            "minimum_velocity_dps": 5,
            "debounce_samples": 2,
            "session_id": 31,
        }
        options.update(kwargs)
        return ImuMovementAnalyzer(**options)

    def test_complete_cycle_reports_rom_tempo_and_one_rep(self):
        analyzer = self.analyzer()
        results = feed(analyzer, [0, 10, 25, 40, 65, 90, 85, 70, 50, 25, 10, 5])
        completed = [r["completed_repetition"] for r in results if r["completed_repetition"]]
        self.assertEqual(analyzer.repetition_count, 1)
        self.assertEqual(len(completed), 1)
        rep = completed[0]
        self.assertEqual(rep["repetition_number"], 1)
        self.assertEqual(rep["session_id"], 31)
        self.assertEqual(rep["minimum_angle_degrees"], 5)
        self.assertEqual(rep["maximum_angle_degrees"], 90)
        self.assertEqual(rep["peak_angle_degrees"], 90)
        self.assertEqual(rep["rom_degrees"], 85)
        self.assertAlmostEqual(rep["concentric_duration_seconds"], 0.4)
        self.assertAlmostEqual(rep["eccentric_duration_seconds"], 0.6)
        self.assertAlmostEqual(rep["total_duration_seconds"], 1.0)
        self.assertAlmostEqual(rep["concentric_speed_degrees_per_second"], 212.5)
        self.assertAlmostEqual(rep["eccentric_speed_degrees_per_second"], 85 / 0.6)
        self.assertEqual(rep["measurement_kind"], "preliminary_sensor_derived_not_clinically_validated")

    def test_phases_transition_rest_flexion_extension_rest(self):
        analyzer = self.analyzer()
        results = feed(analyzer, [0, 10, 25, 40, 65, 90, 85, 70, 50, 25, 10, 5])
        phases = [r["phase"] for r in results]
        self.assertIn("FLEXION", phases)
        self.assertIn("EXTENSION", phases)
        self.assertEqual(phases[-1], "REST")

    def test_negative_flexion_sign_maps_negative_axis_angle_to_flexion(self):
        analyzer = self.analyzer(flexion_sign=-1)
        results = feed(analyzer, [0, -10, -25, -40, -65, -90, -85, -70, -50, -25, -10, -5])
        self.assertEqual(analyzer.repetition_count, 1)
        completed = next(r["completed_repetition"] for r in results if r["completed_repetition"])
        self.assertEqual(completed["peak_angle_degrees"], 90)

    def test_incomplete_cycle_does_not_count_when_peak_threshold_not_reached(self):
        analyzer = self.analyzer()
        results = feed(analyzer, [0, 10, 25, 35, 45, 40, 30, 20, 10, 5])
        self.assertEqual(analyzer.repetition_count, 0)
        self.assertFalse(any(r["completed_repetition"] for r in results))
        self.assertEqual(analyzer.phase, analyzer.REST)

    def test_noisy_threshold_crossings_are_debounced(self):
        analyzer = self.analyzer(debounce_samples=3)
        # Brief crossings do not start movement; sustained rising signal does.
        results = feed(analyzer, [0, 22, 18, 23, 19, 21, 28, 35, 70, 90, 80, 55, 30, 10, 7, 5])
        self.assertEqual(analyzer.repetition_count, 1)
        self.assertEqual(sum(bool(r["completed_repetition"]) for r in results), 1)

    def test_multiple_threshold_crossings_cannot_duplicate_a_rep(self):
        analyzer = self.analyzer()
        points = [0, 10, 25, 40, 65, 90, 85, 70, 50, 25, 10, 5, 8, 12, 9, 7]
        results = feed(analyzer, points)
        self.assertEqual(analyzer.repetition_count, 1)
        self.assertEqual(sum(bool(r["completed_repetition"]) for r in results), 1)

    def test_missing_invalid_and_stale_samples_abort_candidate_safely(self):
        analyzer = self.analyzer()
        feed(analyzer, [0, 10, 25, 40, 70])
        missing = analyzer.update(None)
        self.assertFalse(missing["valid"])
        self.assertEqual(missing["status"], "missing_angle")
        self.assertEqual(analyzer.repetition_count, 0)

        feed(analyzer, [0, 10, 25, 40, 70], start_ms=2000)
        invalid = analyzer.update(angle_result(2500, None, valid=False))
        self.assertFalse(invalid["valid"])
        self.assertEqual(invalid["status"], "stage4_sensor_alignment_unavailable")
        self.assertEqual(analyzer.repetition_count, 0)

        analyzer.update(angle_result(3000, 0))
        stale = analyzer.update(angle_result(3000, 20))
        self.assertEqual(stale["status"], "stale_timestamp")
        self.assertEqual(analyzer.repetition_count, 0)

    def test_long_gap_and_unsynchronized_sample_do_not_bridge_a_rep(self):
        analyzer = self.analyzer(max_sample_gap_ms=200)
        analyzer.update(angle_result(0, 0))
        gap = analyzer.update(angle_result(250, 25))
        self.assertEqual(gap["status"], "timestamp_gap")
        unsynced = analyzer.update(angle_result(300, 30, skew=51))
        self.assertEqual(unsynced["status"], "unsynchronized")
        self.assertEqual(analyzer.repetition_count, 0)

    def test_stage4_angle_without_alignment_or_hinge_is_never_used(self):
        analyzer = self.analyzer()
        result = {
            "valid": True,
            "angle_valid": False,
            "status": "sensor_alignment_unavailable",
            "elapsed_ms_extended": 100,
            "pair_skew_ms": 0,
        }
        output = analyzer.update(result)
        self.assertFalse(output["valid"])
        self.assertEqual(output["status"], "angle_unavailable")
        self.assertEqual(analyzer.repetition_count, 0)

    def test_session_reset_clears_count_phase_and_timing(self):
        analyzer = self.analyzer()
        results = feed(analyzer, [0, 10, 25, 40, 65, 90, 85, 70, 50, 25, 10, 5])
        self.assertEqual(analyzer.repetition_count, 1)
        analyzer.reset(session_id=32)
        self.assertEqual(analyzer.repetition_count, 0)
        self.assertEqual(analyzer.phase, analyzer.REST)
        next_result = analyzer.update(angle_result(10, 0))
        self.assertEqual(next_result["session_id"], 32)

    def test_wrapped_stage4_angles_are_unwrapped_for_continuity(self):
        analyzer = self.analyzer(flexion_start_degrees=160, extension_return_degrees=10,
                                 minimum_peak_degrees=200, max_sample_gap_ms=1000)
        analyzer.update(angle_result(0, 170))
        result = analyzer.update(angle_result(100, -170))
        self.assertAlmostEqual(result["angle_degrees"], 190)

    def test_configuration_validation_and_preliminary_label(self):
        with self.assertRaises(ValueError):
            self.analyzer(flexion_sign=None)
        with self.assertRaises(ValueError):
            self.analyzer(flexion_sign=0)
        with self.assertRaises(ValueError):
            self.analyzer(extension_return_degrees=20)
        self.assertEqual(self.analyzer().update(angle_result(0, 0))["measurement_kind"],
                         "preliminary_sensor_derived_not_clinically_validated")


if __name__ == "__main__":
    unittest.main()
