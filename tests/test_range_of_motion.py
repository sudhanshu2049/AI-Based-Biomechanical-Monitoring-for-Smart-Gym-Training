import unittest
from datetime import datetime, timedelta

from src.biomechanics.range_of_motion import RangeOfMotionTracker


class RangeOfMotionDurationTests(unittest.TestCase):
    def test_rep_duration_starts_when_movement_begins_not_when_counter_arms(self):
        tracker = RangeOfMotionTracker()
        start = datetime(2026, 12, 4, 10, 0, 0)

        tracker.update(150, 0, True, start, movement_phase="EXTENDED")
        tracker.update(150, 0, True, start + timedelta(seconds=102), movement_phase="EXTENDED")
        tracker.update(130, 0, True, start + timedelta(seconds=103), movement_phase="CURLING_UP")
        tracker.update(70, 0, True, start + timedelta(seconds=104), movement_phase="RETURNING_DOWN")
        tracker.update(150, 1, True, start + timedelta(seconds=105), movement_phase="EXTENDED")

        result = tracker.take_completed_rep()
        self.assertEqual(result["duration_seconds"], 2.0)
        self.assertEqual(result["minimum_elbow_angle"], 70)
        self.assertEqual(result["maximum_elbow_angle"], 150)

    def test_no_active_phase_start_does_not_invent_a_duration(self):
        tracker = RangeOfMotionTracker()
        start = datetime(2026, 12, 4, 10, 0, 0)
        tracker.update(150, 0, True, start, movement_phase="EXTENDED")
        tracker.update(70, 1, True, start + timedelta(seconds=4), movement_phase="EXTENDED")
        self.assertIsNone(tracker.take_completed_rep()["duration_seconds"])


if __name__ == "__main__":
    unittest.main()
