"""Synthetic tests for sensor alignment and configured hinge-axis estimation."""

import math
import unittest

from src.sensors.imu_articulation import (
    ElbowHingeAxis,
    NeutralPoseReference,
    SensorSegmentAlignment,
    relative_quaternion,
    signed_twist_about_axis_degrees,
)
from src.sensors.imu_orientation import quaternion_multiply, quaternion_normalize


def quat_axis(axis, degrees):
    half_angle = math.radians(degrees) / 2.0
    norm = math.sqrt(sum(value * value for value in axis))
    axis = tuple(value / norm for value in axis)
    return quaternion_normalize(
        (math.cos(half_angle), *(math.sin(half_angle) * value for value in axis))
    )


def orientation_result(q_bicep, q_forearm, skew=0.0, timestamp=1000):
    return {
        "q_bicep": q_bicep,
        "q_forearm": q_forearm,
        "pair_skew_ms": skew,
        "elapsed_ms_extended": timestamp,
    }


def aligned_reference(axis=(1, 0, 0), *, positive_rotation_sign=1):
    alignment = SensorSegmentAlignment(
        q_bicep_segment_from_sensor=(1, 0, 0, 0),
        q_forearm_segment_from_sensor=(1, 0, 0, 0),
    )
    hinge = ElbowHingeAxis(
        axis, positive_rotation_sign=positive_rotation_sign
    )
    return NeutralPoseReference(alignment=alignment, hinge_axis=hinge)


class ImuArticulationTests(unittest.TestCase):
    def test_neutral_pose_is_zero_and_stores_sensor_and_segment_orientations(self):
        q_bicep = quat_axis((0, 1, 0), 25)
        q_forearm = quat_axis((1, 0, 0), -10)
        reference = aligned_reference()
        q_neutral = reference.capture_neutral(
            orientation_result(q_bicep, q_forearm, timestamp=1000)
        )
        self.assertTrue(reference.calibrated)
        self.assertEqual(reference.q_bicep_neutral, q_bicep)
        self.assertEqual(reference.q_forearm_neutral, q_forearm)
        self.assertEqual(reference.q_bicep_segment_neutral, q_bicep)
        self.assertEqual(reference.q_forearm_segment_neutral, q_forearm)
        self.assertEqual(q_neutral, reference.q_relative_segment_neutral)

        result = reference.analyze(
            orientation_result(q_bicep, q_forearm, timestamp=1010)
        )
        self.assertTrue(result["angle_valid"])
        self.assertAlmostEqual(result["signed_angle_degrees"], 0.0)
        self.assertEqual(result["rotation_direction"], "neutral")

    def test_sensor_to_segment_transform_is_applied_in_documented_order(self):
        q_reference_from_segment = quat_axis((0, 0, 1), 20)
        q_segment_from_sensor = quat_axis((1, 0, 0), 90)
        q_reference_from_sensor = quaternion_multiply(
            q_reference_from_segment, q_segment_from_sensor
        )
        alignment = SensorSegmentAlignment(
            q_bicep_segment_from_sensor=q_segment_from_sensor,
            q_forearm_segment_from_sensor=q_segment_from_sensor,
        )
        q_bicep_segment, q_forearm_segment = alignment.orientations_in_segment_frames(
            q_reference_from_sensor, q_reference_from_sensor
        )
        for actual, expected in zip(q_bicep_segment, q_reference_from_segment):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(q_forearm_segment, q_reference_from_segment):
            self.assertAlmostEqual(actual, expected)

    def test_relative_quaternion_uses_inverse_bicep_times_forearm(self):
        q_bicep = quat_axis((0, 1, 0), 30)
        q_forearm = quat_axis((0, 0, 1), 20)
        relative = relative_quaternion(q_bicep, q_forearm)
        self.assertEqual(len(relative), 4)
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in relative)), 1.0)

    def test_positive_and_negative_hinge_rotations_respect_configured_sign(self):
        for sign, angles, expected in (
            (1, (36, -24), (36, -24)),
            (-1, (36, -24), (-36, 24)),
        ):
            reference = aligned_reference((0, 1, 0), positive_rotation_sign=sign)
            reference.capture_neutral(
                orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1000)
            )
            for index, (angle, expected_angle) in enumerate(zip(angles, expected)):
                with self.subTest(sign=sign, angle=angle):
                    result = reference.analyze(
                        orientation_result(
                            (1, 0, 0, 0), quat_axis((0, 1, 0), angle),
                            timestamp=1010 + index * 10,
                        )
                    )
                    self.assertAlmostEqual(result["signed_angle_degrees"], expected_angle)
                    self.assertAlmostEqual(result["absolute_angle_degrees"], abs(expected_angle))
                    self.assertEqual(
                        result["rotation_direction"],
                        "positive" if expected_angle > 0 else "negative",
                    )
                    self.assertFalse(result["anatomical_angle_validated"])

    def test_configured_axis_twist_removes_swing_and_reports_off_axis_component(self):
        axis = (1, 0, 0)
        pure_off_axis = quat_axis((0, 0, 1), 40)
        self.assertAlmostEqual(
            signed_twist_about_axis_degrees(pure_off_axis, axis), 0.0, places=6
        )

        reference = aligned_reference(axis)
        reference.capture_neutral(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1000)
        )
        q_twist = quat_axis(axis, 30)
        q_swing = quat_axis((0, 0, 1), 40)
        current = quaternion_multiply(q_swing, q_twist)
        result = reference.analyze(
            orientation_result((1, 0, 0, 0), current, timestamp=1010)
        )
        self.assertAlmostEqual(result["signed_angle_degrees"], 30.0)
        self.assertAlmostEqual(result["off_axis_rotation_degrees"], 40.0)

    def test_alignment_or_hinge_axis_missing_never_returns_an_angle(self):
        sensor_only = NeutralPoseReference()
        sensor_only.capture_neutral(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1000)
        )
        result = sensor_only.analyze(
            orientation_result((1, 0, 0, 0), quat_axis((1, 0, 0), 40), timestamp=1010)
        )
        self.assertTrue(result["valid"])
        self.assertFalse(result["angle_valid"])
        self.assertEqual(result["status"], "sensor_alignment_unavailable")
        self.assertNotIn("signed_angle_degrees", result)

        alignment_only = SensorSegmentAlignment(
            q_bicep_segment_from_sensor=(1, 0, 0, 0),
            q_forearm_segment_from_sensor=(1, 0, 0, 0),
        )
        aligned_without_hinge = NeutralPoseReference(alignment=alignment_only)
        aligned_without_hinge.capture_neutral(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1000)
        )
        result = aligned_without_hinge.analyze(
            orientation_result((1, 0, 0, 0), quat_axis((1, 0, 0), 40), timestamp=1010)
        )
        self.assertEqual(result["status"], "hinge_axis_unavailable")
        self.assertNotIn("signed_angle_degrees", result)

    def test_invalid_hinge_axes_alignment_and_sign_are_rejected(self):
        for axis in ((0, 0, 0), (1, 2), (math.nan, 0, 1), {"x": 1, "y": 0}):
            with self.subTest(axis=axis), self.assertRaises(ValueError):
                ElbowHingeAxis(axis)
        for sign in (0, 2, True, 1.5):
            with self.subTest(sign=sign), self.assertRaises(ValueError):
                ElbowHingeAxis((1, 0, 0), positive_rotation_sign=sign)
        with self.assertRaises(ValueError):
            SensorSegmentAlignment(
                q_bicep_segment_from_sensor=(0, 0, 0, 0),
                q_forearm_segment_from_sensor=(1, 0, 0, 0),
            )
        with self.assertRaises(ValueError):
            NeutralPoseReference(hinge_axis=ElbowHingeAxis((1, 0, 0)))

    def test_missing_invalid_unsynchronized_and_gap_samples_are_safe(self):
        reference = aligned_reference()
        self.assertIsNone(reference.analyze(None))
        with self.assertRaises(ValueError):
            reference.capture_neutral(None)
        with self.assertRaises(ValueError):
            reference.capture_neutral(
                {"q_bicep": (1, 0, 0, 0), "q_forearm": (1, 0, 0, 0)}
            )
        with self.assertRaises(ValueError):
            reference.capture_neutral(
                orientation_result((1, 0, 0, 0), (1, 0, 0, 0), skew=51)
            )
        reference.capture_neutral(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1000)
        )
        unsynchronized = reference.analyze(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), skew=60, timestamp=1010)
        )
        self.assertFalse(unsynchronized["valid"])
        self.assertEqual(unsynchronized["status"], "unsynchronized")
        gap = reference.analyze(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1300)
        )
        self.assertEqual(gap["status"], "timestamp_gap")
        stale = reference.analyze(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1200)
        )
        self.assertEqual(stale["status"], "stale_timestamp")
        with self.assertRaises(ValueError):
            reference.analyze(
                orientation_result((0, 0, 0, 0), (1, 0, 0, 0), timestamp=1310)
            )

    def test_twist_singularity_is_reported_without_angle(self):
        reference = aligned_reference((1, 0, 0))
        reference.capture_neutral(
            orientation_result((1, 0, 0, 0), (1, 0, 0, 0), timestamp=1000)
        )
        # A 180-degree swing perpendicular to X has no defined X twist.
        result = reference.analyze(
            orientation_result((1, 0, 0, 0), (0, 0, 1, 0), timestamp=1010)
        )
        self.assertFalse(result["angle_valid"])
        self.assertEqual(result["status"], "hinge_twist_undefined")
        self.assertNotIn("signed_angle_degrees", result)


if __name__ == "__main__":
    unittest.main()
