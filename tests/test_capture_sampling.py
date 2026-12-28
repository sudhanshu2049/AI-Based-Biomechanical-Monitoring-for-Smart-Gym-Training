"""Offline checks for session-scoped, rate-limited camera samples."""

import unittest
from datetime import datetime

from src.database.capture_logger import CaptureLogger


class CaptureSamplingTests(unittest.TestCase):
    def test_camera_artifact_keeps_frame_retrieval_and_pose_completion_times(self):
        records = []

        class ArtifactSink:
            def write_camera_sample(self, **values):
                records.append(values)

        logger = CaptureLogger(
            session_writer=lambda values: (901,),
            measurement_writer=lambda values: (1,),
            artifact_store_factory=lambda *args: ArtifactSink(),
        )
        logger.start("Bicep Curl", "right", athlete_id=5)
        logger.record_measurement_sample(
            elbow_angle=90.0,
            elbow_angle_3d=92.0,
            recorded_at=datetime(2026, 12, 2, 12),
            monotonic_at=20.20,
            host_wall_utc="pose-completed-utc",
            frame_retrieved_at_utc="frame-retrieved-utc",
            frame_retrieved_monotonic_seconds=20.0,
            pose_completed_at_utc="pose-completed-utc",
            pose_completed_monotonic_seconds=20.20,
            camera_source_position_ms=None,
            world_landmark_min_visibility=0.5,
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["elbow_angle_included_degrees"], 90.0)
        self.assertEqual(records[0]["elbow_angle_3d_degrees"], 92.0)
        self.assertEqual(records[0]["frame_retrieved_monotonic_seconds"], 20.0)
        self.assertEqual(records[0]["pose_completed_monotonic_seconds"], 20.20)

    def test_samples_reuse_session_and_respect_interval(self):
        saved_rows = []
        session_updates = []
        session_ids = iter((812, 813))

        def session_writer(values):
            self.assertEqual(values, {
                "exercise_name": "Bicep Curl", "selected_arm": "left", "athlete_id": 7
            })
            return (next(session_ids),)

        def measurement_writer(values):
            saved_rows.append(values)
            return (len(saved_rows),)

        def session_updater(session_id, values):
            session_updates.append((session_id, values))
            return 1

        logger = CaptureLogger(
            measurement_sample_interval_seconds=0.5,
            session_writer=session_writer,
            measurement_writer=measurement_writer,
            session_updater=session_updater,
        )
        self.assertIsNone(logger.record_measurement_sample(elbow_angle=91.0))
        self.assertEqual(logger.start("Bicep Curl", "left", athlete_id=7), 812)

        first_time = datetime(2026, 11, 24, 12, 0, 0)
        first_id = logger.record_measurement_sample(
            elbow_angle=90.0,
            shoulder_angle=12.5,
            movement_phase="CURLING_UP",
            recorded_at=first_time,
            monotonic_at=10.0,
        )
        self.assertEqual(first_id, 1)
        self.assertIsNone(
            logger.record_measurement_sample(
                elbow_angle=88.0,
                shoulder_angle=12.0,
                movement_phase="CURLING_UP",
                monotonic_at=10.49,
            )
        )
        second_id = logger.record_measurement_sample(
            elbow_angle=75.0,
            shoulder_angle=13.0,
            movement_phase="TOP",
            recorded_at=datetime(2026, 11, 24, 12, 0, 0, 500000),
            monotonic_at=10.5,
        )

        self.assertEqual(second_id, 2)
        self.assertEqual(len(saved_rows), 2)
        self.assertTrue(all(row["session_id"] == 812 for row in saved_rows))
        self.assertEqual(saved_rows[0]["elbow_angle"], 90.0)
        self.assertEqual(saved_rows[0]["shoulder_angle"], 12.5)
        self.assertEqual(saved_rows[0]["movement_phase"], "CURLING_UP")
        self.assertEqual(saved_rows[0]["recorded_at"], first_time)
        self.assertEqual(saved_rows[1]["movement_phase"], "TOP")

        self.assertTrue(logger.finish())
        self.assertEqual(session_updates[0][0], 812)

        self.assertEqual(logger.start("Bicep Curl", "left", athlete_id=7), 813)
        third_id = logger.record_measurement_sample(
            elbow_angle=100.0,
            shoulder_angle=14.0,
            movement_phase="RETURNING_DOWN",
            monotonic_at=0.0,
        )
        self.assertEqual(third_id, 3)
        self.assertEqual(saved_rows[2]["session_id"], 813)
        self.assertTrue(logger.finish())
        self.assertEqual(session_updates[1][0], 813)

    def test_rejects_non_positive_intervals(self):
        for interval in (0, -0.1, float("nan")):
            with self.subTest(interval=interval):
                with self.assertRaises(ValueError):
                    CaptureLogger(interval)


if __name__ == "__main__":
    unittest.main()
