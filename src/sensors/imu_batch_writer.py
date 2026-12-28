"""Bounded background writer for raw MPU and optical sensor rows."""

from dataclasses import dataclass
import math
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic


@dataclass(frozen=True)
class QueuedImuSample:
    record: dict
    packet: dict
    recorded_at: object


class ImuBatchWriter:
    """Queue samples in the caller and commit them on one worker thread.

    A raw batch is inserted through the project's existing ``session_scope``;
    its context exit is the single commit boundary for that batch. If the queue
    fills, ``enqueue`` returns False and records an explicit overflow instead
    of silently discarding data. Failed transactions remain counted as pending
    in memory and are not automatically retried, avoiding uncertain duplicate
    inserts after a connection failure.
    """

    def __init__(
        self,
        *,
        session_scope_factory,
        save_sample,
        batch_size=100,
        flush_interval_seconds=0.25,
        queue_capacity=2000,
        after_commit=None,
        on_shutdown=None,
        thread_name="imu-database-writer",
    ):
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        if (
            isinstance(flush_interval_seconds, bool)
            or not isinstance(flush_interval_seconds, (int, float))
            or not math.isfinite(flush_interval_seconds)
            or flush_interval_seconds <= 0
        ):
            raise ValueError("flush_interval_seconds must be positive")
        if isinstance(queue_capacity, bool) or not isinstance(queue_capacity, int) or queue_capacity < 1:
            raise ValueError("queue_capacity must be a positive integer")

        self.batch_size = batch_size
        self.flush_interval_seconds = float(flush_interval_seconds)
        self.queue_capacity = queue_capacity
        self._queue = Queue(maxsize=queue_capacity)
        self._session_scope_factory = session_scope_factory
        self._save_sample = save_sample
        self._after_commit = after_commit
        self._on_shutdown = on_shutdown
        self._thread_name = thread_name
        self._stop_event = Event()
        self._finished_event = Event()
        self._lock = Lock()
        self._thread = None
        self._inflight_count = 0
        self._failure = None
        self._stats = {
            "records_enqueued": 0,
            "records_committed": 0,
            "batches_committed": 0,
            "queue_overflow_count": 0,
            "queue_overflow_rejected_records": 0,
            "queue_high_water_mark": 0,
            "buffered_records_high_water_mark": 0,
            "database_worker_failures": 0,
            "post_commit_unprocessed_records": 0,
            "committed_by_sensor": {"bicep": 0, "forearm": 0, "max30100": 0},
        }

    def start(self):
        if self._thread is not None:
            raise RuntimeError("IMU batch writer has already been started")
        self._thread = Thread(target=self._run, name=self._thread_name, daemon=True)
        self._thread.start()
        return self

    def enqueue(self, record, packet, recorded_at):
        """Add one prepared sample without waiting for database work."""
        if self._thread is None:
            raise RuntimeError("IMU batch writer must be started before enqueue")
        with self._lock:
            if self._failure is not None or self._stop_event.is_set():
                return False
        item = QueuedImuSample(record=dict(record), packet=packet, recorded_at=recorded_at)
        try:
            self._queue.put_nowait(item)
        except Full:
            with self._lock:
                self._stats["queue_overflow_count"] += 1
                self._stats["queue_overflow_rejected_records"] += 1
            self._stop_event.set()
            return False
        with self._lock:
            self._stats["records_enqueued"] += 1
            self._stats["queue_high_water_mark"] = max(
                self._stats["queue_high_water_mark"], self._queue.qsize()
            )
            self._stats["buffered_records_high_water_mark"] = max(
                self._stats["buffered_records_high_water_mark"],
                self._queue.qsize() + self._inflight_count,
            )
        return True

    @property
    def failure(self):
        with self._lock:
            return self._failure

    @property
    def finished(self):
        return self._finished_event.is_set()

    def stop_and_join(self, timeout_seconds=15.0):
        """Request drain-and-flush, then boundedly wait for worker shutdown."""
        self._stop_event.set()
        if self._thread is None:
            return True
        self._thread.join(timeout=max(0.0, float(timeout_seconds)))
        if self._thread.is_alive():
            self._set_failure(TimeoutError("database worker did not stop before the shutdown timeout"))
            return False
        return True

    def snapshot(self):
        with self._lock:
            stats = dict(self._stats)
            stats["committed_by_sensor"] = dict(self._stats["committed_by_sensor"])
            stats["queue_current_depth"] = self._queue.qsize()
            stats["final_pending_queue_records"] = self._queue.qsize() + self._inflight_count
            stats["worker_finished"] = self._finished_event.is_set()
            stats["worker_error_type"] = type(self._failure).__name__ if self._failure else None
            stats["worker_error_message"] = str(self._failure) if self._failure else None
            return stats

    def _set_failure(self, error, *, pending_inflight=0, post_commit_unprocessed=0):
        with self._lock:
            if self._failure is None:
                self._failure = error
                self._stats["database_worker_failures"] += 1
            self._inflight_count = pending_inflight
            self._stats["post_commit_unprocessed_records"] += post_commit_unprocessed
        self._stop_event.set()

    def _flush(self, batch):
        batch_count = len(batch)
        with self._lock:
            self._inflight_count = batch_count
            self._stats["buffered_records_high_water_mark"] = max(
                self._stats["buffered_records_high_water_mark"],
                self._queue.qsize() + batch_count,
            )
        try:
            with self._session_scope_factory() as session:
                for item in batch:
                    self._save_sample(item.record, session=session)
        except Exception as exc:
            self._set_failure(exc, pending_inflight=batch_count)
            return False

        with self._lock:
            self._stats["records_committed"] += batch_count
            self._stats["batches_committed"] += 1
            for item in batch:
                if item.packet.get("type") == "max30100_sample":
                    sensor_key = "max30100"
                else:
                    sensor_key = item.record.get("sensor_position")
                if sensor_key in self._stats["committed_by_sensor"]:
                    self._stats["committed_by_sensor"][sensor_key] += 1
            self._inflight_count = 0

        if self._after_commit is not None:
            for index, item in enumerate(batch):
                try:
                    self._after_commit(item)
                except Exception as exc:
                    self._set_failure(
                        exc,
                        post_commit_unprocessed=batch_count - index - 1,
                    )
                    return False
        batch.clear()
        return True

    def _run(self):
        batch = []
        batch_started_at = None
        try:
            while True:
                if self._stop_event.is_set() and self._queue.empty():
                    if batch and not self._flush(batch):
                        return
                    break

                if batch:
                    timeout = max(
                        0.001,
                        self.flush_interval_seconds - (monotonic() - batch_started_at),
                    )
                else:
                    timeout = self.flush_interval_seconds
                try:
                    item = self._queue.get(timeout=timeout)
                except Empty:
                    if batch and not self._flush(batch):
                        return
                    batch_started_at = None
                    continue

                if not batch:
                    batch_started_at = monotonic()
                batch.append(item)
                with self._lock:
                    self._inflight_count = len(batch)
                    self._stats["buffered_records_high_water_mark"] = max(
                        self._stats["buffered_records_high_water_mark"],
                        self._queue.qsize() + len(batch),
                    )
                if len(batch) >= self.batch_size and not self._flush(batch):
                    return
                if not batch:
                    batch_started_at = None

            if self._on_shutdown is not None and self.failure is None:
                self._on_shutdown()
        except Exception as exc:
            self._set_failure(exc, pending_inflight=len(batch))
        finally:
            self._finished_event.set()
