import unittest
from types import SimpleNamespace

from src.vision.angle_calculation import calculate_elbow_angle_3d


def pose_points(*, side="right", angle_points=None, visibility=0.99):
    points = [SimpleNamespace(x=0.0, y=0.0, z=0.0, visibility=visibility) for _ in range(33)]
    shoulder, elbow, wrist = (12, 14, 16) if side == "right" else (11, 13, 15)
    values = angle_points or ((0.0, 1.0, 0.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0))
    for index, coords in zip((shoulder, elbow, wrist), values):
        points[index] = SimpleNamespace(*(), x=coords[0], y=coords[1], z=coords[2], visibility=visibility)
    return points, (shoulder, elbow, wrist)


class Camera3DElbowAngleTests(unittest.TestCase):
    def test_calculates_right_angle_in_world_coordinates(self):
        points, _ = pose_points()
        self.assertEqual(calculate_elbow_angle_3d(points, "right"), 90.0)

    def test_calculates_straight_angle_and_is_scale_translation_invariant(self):
        points, ids = pose_points(
            angle_points=((0.0, 2.0, 0.0), (0.0, 0.0, 0.0), (0.0, -3.0, 0.0))
        )
        self.assertEqual(calculate_elbow_angle_3d(points, "right"), 180.0)
        shifted_scaled = [SimpleNamespace(x=item.x * 4 + 20, y=item.y * 4 - 5, z=item.z * 4 + 7,
                                          visibility=item.visibility) for item in points]
        self.assertEqual(calculate_elbow_angle_3d(shifted_scaled, "right"), 180.0)

    def test_missing_world_landmarks_or_low_visibility_returns_none(self):
        self.assertIsNone(calculate_elbow_angle_3d(None, "left"))
        points, ids = pose_points(side="left")
        points[ids[1]].visibility = 0.2
        self.assertIsNone(calculate_elbow_angle_3d(points, "left"))
        self.assertIsNone(calculate_elbow_angle_3d([], "left"))

    def test_degenerate_segments_and_invalid_side_are_handled(self):
        points, _ = pose_points(angle_points=((0, 0, 0), (0, 0, 0), (1, 0, 0)))
        self.assertIsNone(calculate_elbow_angle_3d(points, "right"))
        with self.assertRaises(ValueError):
            calculate_elbow_angle_3d(points, "center")


if __name__ == "__main__":
    unittest.main()
