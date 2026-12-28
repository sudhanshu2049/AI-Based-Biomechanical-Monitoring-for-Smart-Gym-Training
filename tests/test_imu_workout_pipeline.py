"""Offline orchestration checks for Stage 4/5 to Stage 7 persistence adapter."""

import unittest
from unittest.mock import patch

from src.sensors.imu_articulation import ElbowHingeAxis, SensorSegmentAlignment
from src.sensors.imu_persistence import RIGHT_ARM_CALIBRATION_PROFILE
from src.sensors.imu_workout_pipeline import ImuWorkoutPipeline


def pipeline(arm="left", **kwargs):
    return ImuWorkoutPipeline(
        athlete_id=4,
        session_id=9,
        arm=arm,
        alignment=SensorSegmentAlignment(
            q_bicep_segment_from_sensor=(1, 0, 0, 0),
            q_forearm_segment_from_sensor=(1, 0, 0, 0),
        ),
        hinge_axis=ElbowHingeAxis((1, 0, 0)),
        flexion_sign=1,
        **kwargs,
    )


def packet(position, elapsed):
    return {
        "type": "sample",
        "sensor_position": position,
        "elapsed_ms": elapsed,
        "accel_g": {"x": 0.0, "y": 0.0, "z": 1.0},
        "gyro_dps": {"x": 0.0, "y": 0.0, "z": 0.0},
    }


class ImuWorkoutPipelineTests(unittest.TestCase):
    @patch("src.sensors.imu_workout_pipeline.get_imu_repetition_records_by_athlete", return_value=[])
    def test_arm_selection_keeps_right_calibration_separate(self, _query):
        left = pipeline("left")
        right = pipeline("right")
        self.assertEqual(left.orientation.selected_arm, "left")
        self.assertEqual(left.calibration_profile, "none_left_arm_bias_not_configured")
        self.assertEqual(right.orientation.selected_arm, "right")
        self.assertEqual(right.calibration_profile, RIGHT_ARM_CALIBRATION_PROFILE)

    @patch("src.sensors.imu_workout_pipeline.get_imu_repetition_records_by_athlete",
           return_value=[{"rep_number": 6}])
    def test_repetition_number_resumes_after_existing_session_rows(self, _query):
        processor = pipeline("left")
        self.assertEqual(processor.movement.repetition_count, 6)

    @patch("src.sensors.imu_workout_pipeline.get_imu_repetition_records_by_athlete", return_value=[])
    def test_first_pair_only_sets_neutral_when_explicitly_enabled(self, _query):
        processor = pipeline("left", capture_neutral_on_first_pair=True)
        self.assertIsNone(processor.process_packet(packet("bicep", 1000))["completed_repetition"])
        result = processor.process_packet(packet("forearm", 1000))
        self.assertEqual(result["status"], "neutral_reference_captured")
        self.assertTrue(processor.neutral_captured)

    @patch("src.sensors.imu_workout_pipeline.get_imu_repetition_records_by_athlete", return_value=[])
    def test_no_neutral_means_no_stage5_angle_processing(self, _query):
        processor = pipeline("left")
        processor.process_packet(packet("bicep", 1000))
        result = processor.process_packet(packet("forearm", 1000))
        self.assertEqual(result["status"], "neutral_reference_required")
        self.assertFalse(processor.neutral_captured)


if __name__ == "__main__":
    unittest.main()
