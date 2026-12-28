"""Isolated SQLite tests for transactional IMU repetition persistence."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    JSON,
    MetaData,
    String,
    Table,
    create_engine,
    func,
    select,
)
from sqlalchemy.orm import sessionmaker

from src.sensors.imu_articulation import ElbowHingeAxis, SensorSegmentAlignment
from src.sensors.imu_persistence import (
    RIGHT_ARM_CALIBRATION_PROFILE,
    persist_completed_imu_repetition,
)


def valid_rep():
    return {
        "valid": True,
        "status": "complete_cycle",
        "measurement_kind": "preliminary_sensor_derived_not_clinically_validated",
        "repetition_number": 1,
        "started_at_ms": 1000,
        "peak_at_ms": 2000,
        "ended_at_ms": 3000,
        "minimum_angle_degrees": 10.0,
        "maximum_angle_degrees": 90.0,
        "peak_angle_degrees": 90.0,
        "rom_degrees": 80.0,
        "concentric_duration_seconds": 1.0,
        "eccentric_duration_seconds": 1.0,
        "total_duration_seconds": 2.0,
        "concentric_speed_degrees_per_second": 80.0,
        "eccentric_speed_degrees_per_second": 80.0,
        "mean_speed_degrees_per_second": 40.0,
    }


def valid_angle():
    return {
        "valid": True,
        "angle_valid": True,
        "status": "preliminary_configured_axis_estimate",
        "angle_kind": "unvalidated_configured_hinge_axis_rotation",
        "anatomical_angle_validated": False,
        "elapsed_ms_extended": 3000,
        "pair_skew_ms": 2.0,
    }


class ImuPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.metadata = MetaData()
        self.table = Table(
            "imu_repetition_records",
            self.metadata,
            Column("imu_rep_id", Integer, primary_key=True, autoincrement=True),
            Column("athlete_id", Integer, nullable=False),
            Column("session_id", Integer, nullable=False),
            Column("arm", String(8), nullable=False),
            Column("rep_number", Integer, nullable=False),
            Column("elapsed_start_ms", Integer),
            Column("elapsed_peak_ms", Integer),
            Column("elapsed_end_ms", Integer),
            Column("recorded_at", DateTime),
            Column("minimum_angle_degrees", Float, nullable=False),
            Column("maximum_angle_degrees", Float, nullable=False),
            Column("peak_angle_degrees", Float, nullable=False),
            Column("rom_degrees", Float, nullable=False),
            Column("concentric_duration_seconds", Float, nullable=False),
            Column("eccentric_duration_seconds", Float, nullable=False),
            Column("total_duration_seconds", Float, nullable=False),
            Column("concentric_speed_degrees_per_second", Float),
            Column("eccentric_speed_degrees_per_second", Float),
            Column("mean_speed_degrees_per_second", Float),
            Column("source_modality", String(8), nullable=False),
            Column("is_valid", Boolean, nullable=False),
            Column("measurement_status", String(64), nullable=False),
            Column("calibration_profile", String(128), nullable=False),
            Column("sensor_alignment_config", JSON, nullable=False),
            Column("hinge_axis_config", JSON, nullable=False),
        )
        self.raw_table = Table(
            "imu_sensor_data",
            self.metadata,
            Column("sensor_record_id", Integer, primary_key=True),
            Column("session_id", Integer),
            Column("gyroscope_x", Float),
        )
        self.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)

        @contextmanager
        def local_session_scope():
            db = self.factory()
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

        self.stack = patch.multiple(
            "src.sensors.imu_persistence",
            session_scope=local_session_scope,
            get_record_by_id=self.get_session,
        )
        self.stack.start()
        self.addCleanup(self.stack.stop)
        self.query_patch = patch("src.database.queries.get_table", return_value=self.table)
        self.logger_patch = patch("src.database.data_logger.get_table", return_value=self.table)
        self.query_patch.start()
        self.logger_patch.start()
        self.addCleanup(self.query_patch.stop)
        self.addCleanup(self.logger_patch.stop)

    def tearDown(self):
        self.engine.dispose()

    def get_session(self, table_name, session_id, *, session=None):
        if table_name != "workout_sessions" or session_id != 9:
            return None
        return {"session_id": 9, "athlete_id": 4, "selected_arm": "right"}

    def persist(self, *, repetition=None, angle=None, **kwargs):
        return persist_completed_imu_repetition(
            valid_rep() if repetition is None else repetition,
            athlete_id=4,
            session_id=9,
            arm="right",
            calibration_profile=RIGHT_ARM_CALIBRATION_PROFILE,
            alignment=SensorSegmentAlignment(
                q_bicep_segment_from_sensor=(1, 0, 0, 0),
                q_forearm_segment_from_sensor=(1, 0, 0, 0),
            ),
            hinge_axis=ElbowHingeAxis((1, 0, 0)),
            stage4_angle_result=valid_angle() if angle is None else angle,
            **kwargs,
        )

    def row_count(self):
        with self.engine.connect() as conn:
            return conn.execute(select(func.count()).select_from(self.table)).scalar_one()

    def test_valid_summary_saves_metadata_and_retry_does_not_duplicate(self):
        first = self.persist()
        second = self.persist()
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["imu_rep_id"], second["imu_rep_id"])
        self.assertEqual(self.row_count(), 1)
        with self.engine.connect() as conn:
            row = conn.execute(select(self.table)).mappings().one()
        self.assertEqual(row["source_modality"], "imu")
        self.assertEqual(row["measurement_status"], "preliminary_unvalidated")
        self.assertTrue(row["is_valid"])
        self.assertEqual(row["arm"], "right")
        self.assertEqual(row["rom_degrees"], 80.0)
        self.assertEqual(row["sensor_alignment_config"]["frame_definition"], "q_segment_from_sensor")
        self.assertEqual(row["hinge_axis_config"]["axis_bicep_segment"], [1.0, 0.0, 0.0])

    def test_invalid_angles_or_repetition_summaries_are_rejected(self):
        invalid_angle = valid_angle()
        invalid_angle["angle_valid"] = False
        with self.assertRaises(ValueError):
            self.persist(angle=invalid_angle)
        invalid_rep = valid_rep()
        invalid_rep["valid"] = False
        with self.assertRaises(ValueError):
            self.persist(repetition=invalid_rep)
        self.assertEqual(self.row_count(), 0)

    def test_left_arm_cannot_be_assigned_the_right_arm_calibration_profile(self):
        with self.assertRaises(ValueError):
            persist_completed_imu_repetition(
                valid_rep(), athlete_id=4, session_id=9, arm="left",
                calibration_profile=RIGHT_ARM_CALIBRATION_PROFILE,
                alignment=SensorSegmentAlignment(
                    q_bicep_segment_from_sensor=(1, 0, 0, 0),
                    q_forearm_segment_from_sensor=(1, 0, 0, 0),
                ),
                hinge_axis=ElbowHingeAxis((1, 0, 0)), stage4_angle_result=valid_angle(),
            )
        self.assertEqual(self.row_count(), 0)

    def test_athlete_and_session_arm_must_match(self):
        with patch("src.sensors.imu_persistence.get_record_by_id", return_value={
            "session_id": 9, "athlete_id": 8, "selected_arm": "right"
        }):
            with self.assertRaisesRegex(ValueError, "does not belong"):
                self.persist()
        with patch("src.sensors.imu_persistence.get_record_by_id", return_value={
            "session_id": 9, "athlete_id": 4, "selected_arm": "left"
        }):
            with self.assertRaisesRegex(ValueError, "selected_arm"):
                self.persist()
        self.assertEqual(self.row_count(), 0)

    def test_transaction_rolls_back_insert_failure(self):
        from src.sensors import imu_persistence

        original = imu_persistence.save_imu_repetition_record

        def insert_then_fail(values, *, session=None):
            original(values, session=session)
            raise RuntimeError("simulated write failure")

        with patch("src.sensors.imu_persistence.save_imu_repetition_record", side_effect=insert_then_fail):
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                self.persist()
        self.assertEqual(self.row_count(), 0)

    def test_raw_sensor_rows_are_not_modified(self):
        with self.engine.begin() as conn:
            conn.execute(self.raw_table.insert().values(sensor_record_id=1, session_id=9, gyroscope_x=1.234))
        self.persist()
        with self.engine.connect() as conn:
            raw = conn.execute(select(self.raw_table)).mappings().one()
        self.assertEqual(raw["gyroscope_x"], 1.234)
        self.assertEqual(raw["session_id"], 9)


if __name__ == "__main__":
    unittest.main()
