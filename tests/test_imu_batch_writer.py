"""Tests for bounded, batched IMU sample persistence."""

import threading
import time
import unittest
from contextlib import contextmanager

from src.sensors.imu_batch_writer import ImuBatchWriter
from src.sensors.imu_reader import parse_packet, packet_to_record
from src.sensors.sequence_tracking import SequenceTracker


def sample_packet(position="bicep", *, sequence=0, elapsed_ms=0, legacy=False):
    address = "0x68" if position == "bicep" else "0x69"
    packet = {
        "type": "sample",
        "sensor_position": position,
        "i2c_address": address,
        "elapsed_ms": elapsed_ms,
        "accel_g": {"x": 0.0, "y": 0.0, "z": 1.0},
        "gyro_dps": {"x": 0.0, "y": 0.0, "z": 0.0},
    }
    if not legacy:
        packet["acquired_at_us"] = elapsed_ms * 1000
        packet["sequence"] = sequence
    import json

    return json.dumps(packet)


class FakeDatabase:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0
        self.saved_records = []
        self.sessions = []
        self.lock = threading.Lock()

    @contextmanager
    def session_scope(self):
        session = object()
        try:
            yield session
        except Exception:
            with self.lock:
                self.rollbacks += 1
            raise
        else:
            with self.lock:
                self.commits += 1

    def save(self, record, *, session=None):
        self.sessions.append(session)
        self.saved_records.append(dict(record))


def queued_record(position="bicep", number=0):
    packet = {
        "type": "sample",
        "sensor_position": position,
        "elapsed_ms": number,
        "accel_g": {"x": 0.0, "y": 0.0, "z": 1.0},
        "gyro_dps": {"x": 0.0, "y": 0.0, "z": 0.0},
    }
    record = {
        "session_id": 19,
        "recorded_at": number,
        "sensor_position": position,
        "accelerometer_x": 0.0,
        "accelerometer_y": 0.0,
        "accelerometer_z": 1.0,
        "gyroscope_x": 0.0,
        "gyroscope_y": 0.0,
        "gyroscope_z": 0.0,
    }
    return record, packet, number


class ImuBatchWriterTests(unittest.TestCase):
    def test_receiver_enqueue_never_runs_database_callback_on_receiver_thread(self):
        database = FakeDatabase()
        save_started = threading.Event()
        release_save = threading.Event()
        receiver_thread_id = threading.get_ident()
        save_thread_ids = []

        def blocking_save(record, *, session=None):
            save_thread_ids.append(threading.get_ident())
            save_started.set()
            release_save.wait(2)
            database.save(record, session=session)

        writer = ImuBatchWriter(
            session_scope_factory=database.session_scope,
            save_sample=blocking_save,
            batch_size=1,
            flush_interval_seconds=0.05,
            queue_capacity=4,
        ).start()
        self.addCleanup(lambda: release_save.set())
        self.assertTrue(writer.enqueue(*queued_record()))
        self.assertTrue(save_started.wait(1))

        started = time.monotonic()
        self.assertTrue(writer.enqueue(*queued_record("forearm", 1)))
        self.assertLess(time.monotonic() - started, 0.1)
        release_save.set()
        self.assertTrue(writer.stop_and_join(timeout_seconds=2))
        self.assertTrue(save_thread_ids)
        self.assertTrue(all(thread_id != receiver_thread_id for thread_id in save_thread_ids))

    def test_batch_rows_share_one_session_and_one_commit(self):
        database = FakeDatabase()
        writer = ImuBatchWriter(
            session_scope_factory=database.session_scope,
            save_sample=database.save,
            batch_size=3,
            flush_interval_seconds=1,
            queue_capacity=10,
        ).start()
        for i, position in enumerate(("bicep", "forearm", "bicep")):
            self.assertTrue(writer.enqueue(*queued_record(position, i)))
        self.assertTrue(writer.stop_and_join(timeout_seconds=2))
        stats = writer.snapshot()
        self.assertEqual(database.commits, 1)
        self.assertEqual(len(database.saved_records), 3)
        self.assertEqual(len(set(map(id, database.sessions))), 1)
        self.assertEqual(stats["batches_committed"], 1)
        self.assertEqual(stats["records_committed"], 3)
        self.assertEqual(stats["committed_by_sensor"], {"bicep": 2, "forearm": 1, "max30100": 0})

    def test_max30100_records_share_the_existing_batch_writer(self):
        database = FakeDatabase()
        packet = {
            "type": "max30100_sample", "sensor_id": "MAX30100",
            "heart_rate_bpm": 72.5, "spo2_percent": 98,
            "valid": True, "heart_rate_valid": True, "spo2_valid": True,
        }
        record = {
            "session_id": 19, "sensor_id": "MAX30100", "recorded_at": 1,
            "timestamp_ms": 1200, "heart_rate_bpm": 72.5, "spo2_percent": 98,
            "valid": True, "heart_rate_valid": True, "spo2_valid": True,
            "signal_quality": "valid_prototype_estimate",
        }
        writer = ImuBatchWriter(
            session_scope_factory=database.session_scope,
            save_sample=database.save,
            batch_size=10,
            flush_interval_seconds=1,
            queue_capacity=10,
        ).start()
        self.assertTrue(writer.enqueue(record, packet, 1))
        self.assertTrue(writer.stop_and_join(timeout_seconds=2))
        self.assertEqual(database.saved_records, [record])
        self.assertEqual(writer.snapshot()["committed_by_sensor"]["max30100"], 1)

    def test_shutdown_flushes_final_partial_batch(self):
        database = FakeDatabase()
        writer = ImuBatchWriter(
            session_scope_factory=database.session_scope,
            save_sample=database.save,
            batch_size=100,
            flush_interval_seconds=0.5,
            queue_capacity=10,
        ).start()
        writer.enqueue(*queued_record("bicep", 1))
        writer.enqueue(*queued_record("forearm", 2))
        self.assertTrue(writer.stop_and_join(timeout_seconds=2))
        stats = writer.snapshot()
        self.assertEqual(database.commits, 1)
        self.assertEqual(stats["records_committed"], 2)
        self.assertEqual(stats["final_pending_queue_records"], 0)

    def test_queue_overflow_is_explicit_and_worker_drains_accepted_records(self):
        database = FakeDatabase()
        save_started = threading.Event()
        release_save = threading.Event()

        def blocking_save(record, *, session=None):
            if record["recorded_at"] == 0:
                save_started.set()
                release_save.wait(2)
            database.save(record, session=session)

        writer = ImuBatchWriter(
            session_scope_factory=database.session_scope,
            save_sample=blocking_save,
            batch_size=1,
            flush_interval_seconds=0.05,
            queue_capacity=1,
        ).start()
        self.addCleanup(lambda: release_save.set())
        self.assertTrue(writer.enqueue(*queued_record("bicep", 0)))
        self.assertTrue(save_started.wait(1))
        self.assertTrue(writer.enqueue(*queued_record("forearm", 1)))
        self.assertFalse(writer.enqueue(*queued_record("bicep", 2)))
        release_save.set()
        self.assertTrue(writer.stop_and_join(timeout_seconds=2))
        stats = writer.snapshot()
        self.assertEqual(stats["queue_overflow_count"], 1)
        self.assertEqual(stats["queue_overflow_rejected_records"], 1)
        self.assertEqual(stats["queue_high_water_mark"], 1)
        self.assertEqual(stats["records_committed"], 2)
        self.assertEqual(stats["final_pending_queue_records"], 0)

    def test_database_exception_is_visible_and_pending_records_are_counted(self):
        save_started = threading.Event()

        def failing_save(record, *, session=None):
            save_started.set()
            raise RuntimeError("simulated database failure")

        writer = ImuBatchWriter(
            session_scope_factory=lambda: FakeDatabase().session_scope(),
            save_sample=failing_save,
            batch_size=2,
            flush_interval_seconds=1,
            queue_capacity=10,
        ).start()
        writer.enqueue(*queued_record("bicep", 0))
        writer.enqueue(*queued_record("forearm", 1))
        self.assertTrue(save_started.wait(1))
        self.assertTrue(writer.stop_and_join(timeout_seconds=2))
        stats = writer.snapshot()
        self.assertIsInstance(writer.failure, RuntimeError)
        self.assertEqual(stats["database_worker_failures"], 1)
        self.assertEqual(stats["records_committed"], 0)
        self.assertEqual(stats["final_pending_queue_records"], 2)
        self.assertEqual(stats["worker_error_message"], "simulated database failure")

    def test_sequence_diagnostics_remain_available_after_database_failure(self):
        tracker = SequenceTracker()
        first = parse_packet(sample_packet("bicep", sequence=10, elapsed_ms=100))
        third = parse_packet(sample_packet("bicep", sequence=12, elapsed_ms=120))
        self.assertEqual(tracker.observe(first), "first")
        self.assertEqual(tracker.observe(third), "gap")

        def failing_save(record, *, session=None):
            raise OSError("offline database")

        writer = ImuBatchWriter(
            session_scope_factory=lambda: FakeDatabase().session_scope(),
            save_sample=failing_save,
            batch_size=1,
            flush_interval_seconds=0.05,
            queue_capacity=4,
        ).start()
        writer.enqueue(packet_to_record(first, 19, 100), first, 100)
        writer.stop_and_join(timeout_seconds=2)
        self.assertEqual(tracker.summary()["bicep"]["missing_sequence_numbers"], 1)
        self.assertEqual(writer.snapshot()["database_worker_failures"], 1)

    def test_legacy_and_sequence_timestamp_packets_remain_accepted(self):
        legacy = parse_packet(sample_packet("bicep", legacy=True))
        current = parse_packet(sample_packet("forearm", sequence=7, elapsed_ms=100))
        self.assertNotIn("sequence", legacy)
        self.assertIn("acquired_at_us", current)
        self.assertEqual(current["sequence"], 7)
        self.assertEqual(packet_to_record(legacy, 19, 1)["sensor_position"], "bicep")
        self.assertEqual(packet_to_record(current, 19, 2)["sensor_position"], "forearm")


if __name__ == "__main__":
    unittest.main()
