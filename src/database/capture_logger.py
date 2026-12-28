"""Persistence for workout-level capture events (never camera frames)."""

import math
import time
from datetime import datetime


class CaptureLogger:
    """Save workout summaries and rate-limited biomechanical measurements."""

    def __init__(
        self,
        measurement_sample_interval_seconds=0.25,
        *,
        session_writer=None,
        measurement_writer=None,
        session_updater=None,
        artifact_store_factory=None,
    ):
        if (
            isinstance(measurement_sample_interval_seconds, bool)
            or not isinstance(measurement_sample_interval_seconds, (int, float))
            or not math.isfinite(measurement_sample_interval_seconds)
            or measurement_sample_interval_seconds <= 0
        ):
            raise ValueError("measurement sample interval must be a positive number of seconds")

        self.session_id = None
        self.started_at = None
        self.rep_number = 0
        self.measurement_sample_interval_seconds = float(measurement_sample_interval_seconds)
        self._last_measurement_monotonic = None
        # Injectable writers keep offline sampling checks isolated from MySQL.
        self._session_writer = session_writer
        self._measurement_writer = measurement_writer
        self._session_updater = session_updater
        self._artifact_store_factory = artifact_store_factory
        self._artifact_store = None
        self.artifact_error = None

    def start(self, exercise_name, selected_arm, athlete_id):
        if self.session_id is not None:
            raise RuntimeError("A capture session is already active")
        if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
            raise ValueError("athlete_id must be a positive integer")
        self.started_at = datetime.now()
        values = {
            "exercise_name": exercise_name,
            "selected_arm": selected_arm,
            "athlete_id": athlete_id,
        }
        if self._session_writer is not None:
            result = self._session_writer(values)
        else:
            from .data_logger import save_workout_session

            result = save_workout_session(values)
        self.session_id = result[0]
        self.rep_number = 0
        self._last_measurement_monotonic = None
        self._artifact_store = None
        self.artifact_error = None
        try:
            if self._artifact_store_factory is not None:
                self._artifact_store = self._artifact_store_factory(
                    self.session_id, athlete_id, selected_arm
                )
            elif self._session_writer is None:
                from src.sensors.experiment_artifacts import SessionArtifactStore

                self._artifact_store = SessionArtifactStore(
                    self.session_id, athlete_id, selected_arm
                )
        except Exception as exc:
            # Sidecars are experimental support; do not prevent the established
            # camera-to-MySQL capture if the artifact directory is unavailable.
            self.artifact_error = type(exc).__name__
        return self.session_id

    def record_repetition(
        self,
        completed_rep,
        *,
        elbow_angle,
        shoulder_angle=None,
        movement_phase=None,
        recorded_at=None,
    ):
        """Atomically store a repetition summary and its matching angle sample."""
        if self.session_id is None:
            raise RuntimeError("Start a capture session before recording repetitions")
        from .database import session_scope
        from .data_logger import save_biomechanical_measurement, save_repetition_record

        recorded_at = recorded_at or datetime.now()
        next_rep_number = self.rep_number + 1

        repetition = {
            "session_id": self.session_id,
            "rep_number": next_rep_number,
            "minimum_elbow_angle": completed_rep["minimum_elbow_angle"],
            "maximum_elbow_angle": completed_rep["maximum_elbow_angle"],
            "rom": completed_rep["rom"],
            "duration_seconds": completed_rep["duration_seconds"],
            "recorded_at": recorded_at,
        }
        measurement = {
            "session_id": self.session_id,
            "recorded_at": recorded_at,
            "elbow_angle": elbow_angle,
            "shoulder_angle": shoulder_angle,
            "movement_phase": movement_phase,
        }

        with session_scope() as session:
            repetition_id = save_repetition_record(repetition, session=session)[0]
            measurement_id = save_biomechanical_measurement(measurement, session=session)[0]

        self.rep_number = next_rep_number
        return repetition_id, measurement_id

    def finish(self, ended_at=None):
        """Close the workout row and store total duration."""
        if self.session_id is None:
            return False
        ended_at = ended_at or datetime.now()
        duration = max(0.0, (ended_at - self.started_at).total_seconds())
        values = {"end_time": ended_at, "duration_seconds": round(duration, 2)}
        if self._session_updater is not None:
            updated = self._session_updater(self.session_id, values)
        else:
            from .data_logger import update_record

            updated = update_record("workout_sessions", self.session_id, values)
        self.session_id = None
        self.started_at = None
        self.rep_number = 0
        self._last_measurement_monotonic = None
        self._artifact_store = None
        return updated == 1

    def record_measurement_sample(
        self,
        *,
        elbow_angle,
        shoulder_angle=None,
        movement_phase=None,
        recorded_at=None,
        monotonic_at=None,
        host_wall_utc=None,
        elbow_angle_3d=None,
        frame_retrieved_at_utc=None,
        frame_retrieved_monotonic_seconds=None,
        pose_completed_at_utc=None,
        pose_completed_monotonic_seconds=None,
        camera_source_position_ms=None,
        world_landmark_min_visibility=None,
    ):
        """Persist a measurement only when the configured interval has elapsed."""
        if self.session_id is None:
            return None
        monotonic_at = time.monotonic() if monotonic_at is None else float(monotonic_at)
        if not math.isfinite(monotonic_at):
            raise ValueError("monotonic_at must be finite")
        if self._last_measurement_monotonic is not None:
            elapsed = monotonic_at - self._last_measurement_monotonic
            if elapsed < self.measurement_sample_interval_seconds:
                return None

        values = {
            "session_id": self.session_id,
            "recorded_at": recorded_at or datetime.now(),
            "elbow_angle": elbow_angle,
            "shoulder_angle": shoulder_angle,
            "movement_phase": movement_phase,
        }
        if self._measurement_writer is not None:
            result = self._measurement_writer(values)
        else:
            from .data_logger import save_biomechanical_measurement

            result = save_biomechanical_measurement(values)

        if self._artifact_store is not None:
            try:
                if host_wall_utc is None:
                    from datetime import timezone

                    host_wall_utc = datetime.now(timezone.utc)
                self._artifact_store.write_camera_sample(
                    recorded_at=values["recorded_at"],
                    host_wall_utc=host_wall_utc,
                    host_monotonic_seconds=monotonic_at,
                    elbow_angle_included_degrees=elbow_angle,
                    shoulder_angle_degrees=shoulder_angle,
                    movement_phase=movement_phase,
                    elbow_angle_3d_degrees=elbow_angle_3d,
                    frame_retrieved_at_utc=frame_retrieved_at_utc,
                    frame_retrieved_monotonic_seconds=frame_retrieved_monotonic_seconds,
                    pose_completed_at_utc=pose_completed_at_utc,
                    pose_completed_monotonic_seconds=pose_completed_monotonic_seconds,
                    camera_source_position_ms=camera_source_position_ms,
                    world_landmark_min_visibility=world_landmark_min_visibility,
                )
            except Exception as exc:
                self.artifact_error = type(exc).__name__

        self._last_measurement_monotonic = monotonic_at
        return result[0] if result else True
