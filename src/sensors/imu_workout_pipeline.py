"""Wire validated IMU packets through orientation, articulation, reps, storage."""

from collections.abc import Mapping

from src.sensors.imu_articulation import NeutralPoseReference
from src.sensors.imu_movement_analysis import ImuMovementAnalyzer
from src.sensors.imu_orientation import RelativeOrientationEstimator
from src.database.queries import get_imu_repetition_records_by_athlete
from src.sensors.imu_persistence import (
    RIGHT_ARM_CALIBRATION_PROFILE,
    persist_completed_imu_repetition,
)


class ImuWorkoutPipeline:
    """Independent Stage 4/5 processing and Stage 7 repetition persistence.

    The caller chooses when to capture the neutral reference, or may explicitly
    opt into capturing the first synchronized pair while the athlete is held in
    neutral. Raw packet storage remains the caller's responsibility and should
    happen before calling :meth:`process_packet`.
    """

    def __init__(
        self,
        *,
        athlete_id,
        session_id,
        arm,
        alignment,
        hinge_axis,
        flexion_sign,
        capture_neutral_on_first_pair=False,
        movement_options=None,
        max_pair_skew_ms=50.0,
        max_sample_gap_ms=250,
    ):
        if arm not in ("left", "right"):
            raise ValueError("IMU workout pipeline requires an explicitly selected left or right arm")
        self.athlete_id = athlete_id
        self.session_id = session_id
        self.arm = arm
        self.alignment = alignment
        self.hinge_axis = hinge_axis
        self.capture_neutral_on_first_pair = bool(capture_neutral_on_first_pair)
        self.orientation = RelativeOrientationEstimator(selected_arm=arm)
        self.reference = NeutralPoseReference(
            alignment=alignment,
            hinge_axis=hinge_axis,
            max_pair_skew_ms=max_pair_skew_ms,
            max_sample_gap_ms=max_sample_gap_ms,
        )
        previous = get_imu_repetition_records_by_athlete(
            athlete_id,
            session_ids=[session_id],
            arm=arm,
            limit=1,
            order_by="rep_number",
            descending=True,
        )
        initial_repetition_count = max(
            (row.get("rep_number", 0) for row in previous), default=0
        )
        options = dict(movement_options or {})
        options.pop("session_id", None)
        options.pop("initial_repetition_count", None)
        self.movement = ImuMovementAnalyzer(
            flexion_sign=flexion_sign,
            session_id=session_id,
            initial_repetition_count=initial_repetition_count,
            max_pair_skew_ms=max_pair_skew_ms,
            max_sample_gap_ms=max_sample_gap_ms,
            **options,
        )
        self.calibration_profile = (
            RIGHT_ARM_CALIBRATION_PROFILE if arm == "right" else "none_left_arm_bias_not_configured"
        )
        self._latest_pair = None
        self._auto_neutral_captured = False
        self._pending_persistence = None

    @property
    def neutral_captured(self):
        return self.reference.calibrated

    @property
    def has_pending_persistence(self):
        return self._pending_persistence is not None

    def capture_neutral(self):
        """Capture the latest synchronized orientation pair as neutral."""
        if self._latest_pair is None:
            raise RuntimeError("no synchronized bicep/forearm orientation pair is available")
        relative = self.reference.capture_neutral(self._latest_pair)
        self._auto_neutral_captured = True
        return {
            "status": "neutral_reference_captured",
            "session_id": self.session_id,
            "relative_reference_quaternion": relative,
        }

    def process_packet(self, packet, *, recorded_at=None):
        """Process one validated firmware sample; persist only complete valid reps."""
        if not isinstance(packet, Mapping) or packet.get("type") != "sample":
            return {"status": "ignored_non_sample_packet", "completed_repetition": None}
        retry_result = None
        if self._pending_persistence is not None:
            try:
                retry_result = self._persist_pending()
            except Exception as exc:
                pending_rep = self._pending_persistence["completed_repetition"]
                return {
                    "status": "persistence_retry_pending",
                    "completed_repetition": pending_rep,
                    "persistence_error_type": type(exc).__name__,
                    "session_id": self.session_id,
                }
        orientation_result = self.orientation.update(packet)
        if orientation_result is None:
            self._latest_pair = None
            result = {
                "status": self.orientation.last_status,
                "completed_repetition": None,
                "session_id": self.session_id,
            }
            if retry_result is not None:
                result["previous_persistence_retry"] = retry_result
            return result
        self._latest_pair = orientation_result
        if not self.reference.calibrated:
            if self.capture_neutral_on_first_pair and not self._auto_neutral_captured:
                self.capture_neutral()
                result = {
                    "status": "neutral_reference_captured",
                    "completed_repetition": None,
                    "session_id": self.session_id,
                }
                if retry_result is not None:
                    result["previous_persistence_retry"] = retry_result
                return result
            result = {
                "status": "neutral_reference_required",
                "completed_repetition": None,
                "session_id": self.session_id,
            }
            if retry_result is not None:
                result["previous_persistence_retry"] = retry_result
            return result

        angle_result = self.reference.analyze(orientation_result)
        event = self.movement.update(angle_result)
        completed = event.get("completed_repetition")
        if completed is None:
            if retry_result is not None:
                event["previous_persistence_retry"] = retry_result
            return event
        self._pending_persistence = {
            "completed_repetition": completed,
            "angle_result": angle_result,
            "recorded_at": recorded_at,
        }
        try:
            saved = self._persist_pending()
        except Exception as exc:
            event["status"] = "persistence_failed_retry_pending"
            event["persistence_error_type"] = type(exc).__name__
            event["session_id"] = self.session_id
            return event
        event["persistence"] = saved
        if retry_result is not None:
            event["previous_persistence_retry"] = retry_result
        return event

    def _persist_pending(self):
        pending = self._pending_persistence
        if pending is None:
            return None
        saved = persist_completed_imu_repetition(
            pending["completed_repetition"],
            athlete_id=self.athlete_id,
            session_id=self.session_id,
            arm=self.arm,
            calibration_profile=self.calibration_profile,
            alignment=self.alignment,
            hinge_axis=self.hinge_axis,
            stage4_angle_result=pending["angle_result"],
            recorded_at=pending["recorded_at"],
        )
        self._pending_persistence = None
        return saved

    def retry_pending(self):
        """Retry an unsaved completed repetition, e.g. during orderly shutdown."""
        try:
            result = self._persist_pending()
        except Exception as exc:
            return {"saved": False, "error_type": type(exc).__name__}
        return {"saved": result is not None, "persistence": result}
