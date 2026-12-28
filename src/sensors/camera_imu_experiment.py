"""In-memory calibrated IMU angle stream for camera/IMU DBCI experiments."""

from __future__ import annotations

from datetime import datetime, timezone
import math
from statistics import mean, pstdev

from src.sensors.imu_articulation import ElbowHingeAxis, NeutralPoseReference, SensorSegmentAlignment
from src.sensors.imu_orientation import RelativeOrientationEstimator
from src.sensors.experiment_artifacts import read_jsonl
from src.sensors.experiment_synchronization import map_device_elapsed_to_host_monotonic


class ExperimentalImuAngleStream:
    """Use fresh per-session gyro biases, explicit mounting, and neutral window."""

    def __init__(self, *, selected_arm, calibration, alignment_config, hinge_config, flexion_sign):
        if selected_arm not in ("left", "right"):
            raise ValueError("selected_arm must be left or right")
        if calibration.get("accepted") is not True or calibration.get("selected_arm") != selected_arm:
            raise ValueError("accepted calibration for the same arm is required")
        if isinstance(flexion_sign, bool) or flexion_sign not in (-1, 1):
            raise ValueError("flexion_sign must be +1 or -1 from a physical direction check")
        biases = {
            position: calibration["sensor_estimates"][position]["gyro_bias_dps"]
            for position in ("bicep", "forearm")
        }
        self.orientation = RelativeOrientationEstimator(
            selected_arm=selected_arm,
            gyro_biases=biases,
        )
        self.alignment = SensorSegmentAlignment(
            q_bicep_segment_from_sensor=alignment_config["q_bicep_segment_from_sensor"],
            q_forearm_segment_from_sensor=alignment_config["q_forearm_segment_from_sensor"],
        )
        self.hinge_axis = ElbowHingeAxis(
            hinge_config["axis_bicep_segment"],
            positive_rotation_sign=hinge_config["positive_rotation_sign"],
        )
        self.flexion_sign = flexion_sign
        self.reference = NeutralPoseReference(
            alignment=self.alignment,
            hinge_axis=self.hinge_axis,
        )

    def capture_neutral_window(self, packets, *, minimum_pairs=10):
        """Replay only the stationary calibration samples, then average the pair."""
        results = []
        for packet in packets:
            result = self.orientation.update(packet)
            if result is not None:
                results.append(result)
        if not results:
            raise ValueError("calibration packets did not produce synchronized orientation pairs")
        return self.reference.capture_neutral_window(results, minimum_pairs=minimum_pairs)

    def process_packet(self, packet):
        """Return an angle result, or None while a synchronized pair is unavailable."""
        orientation_result = self.orientation.update(packet)
        if orientation_result is None:
            return None
        if not self.reference.calibrated:
            return {"valid": False, "angle_valid": False, "status": "neutral_reference_unavailable"}
        result = self.reference.analyze(orientation_result)
        if result is not None and result.get("angle_valid"):
            result = dict(result)
            result["signed_angle_degrees"] *= self.flexion_sign
            result["absolute_angle_degrees"] = abs(result["signed_angle_degrees"])
            result["rotation_direction"] = (
                "positive" if result["signed_angle_degrees"] > 1e-6
                else "negative" if result["signed_angle_degrees"] < -1e-6
                else "neutral"
            )
            result["angle_convention"] = "neutral_relative_elbow_flexion_degrees"
            result["anatomical_angle_validated"] = False
        return result


def finalize_experiment_artifacts(store, calibration, synchronizer):
    """Write estimated clock fit and separate 2D/3D camera neutral metadata."""
    fit = synchronizer.fit()
    sync_artifact = {
        "athlete_id": store.athlete_id,
        "session_id": store.session_id,
        "selected_arm": store.selected_arm,
        "finalized_at_utc": datetime.now(timezone.utc).isoformat(),
        "device_clock": fit,
        "camera_neutral_reference": {"status": "unavailable", "reason": "not_evaluated"},
        "camera_neutral_reference_2d": {"status": "unavailable", "reason": "not_evaluated"},
    }
    if calibration.get("accepted") is True and fit.get("slope_seconds_per_device_second") is not None:
        # Calibration records host receipt times directly. Use those to find
        # camera samples during the stationary window; do not convert the
        # shared pre-read loop milliseconds into an acquisition time.
        start = calibration.get("host_monotonic_start_seconds")
        end = calibration.get("host_monotonic_end_seconds")
        timing = calibration.get("synchronization_validation") or {}
        latency = timing.get("receipt_latency_correction_seconds")
        if not isinstance(latency, (int, float)) or isinstance(latency, bool) or not math.isfinite(latency):
            latency = 0.0
        # Mapping from IMU ticks to host receipt time includes the calibrated
        # transport latency; remove that explicitly when a calibration exists.
        if start is not None:
            start -= latency
        if end is not None:
            end -= latency
        camera_rows = read_jsonl(store.session_dir / "camera_samples.jsonl")

        def neutral_reference(value_key, expected_convention):
            samples = [
                row[value_key]
                for row in camera_rows
                if row.get("athlete_id") == store.athlete_id
                and row.get("session_id") == store.session_id
                and row.get("selected_arm") == store.selected_arm
                and row.get("angle_convention" if value_key == "elbow_angle_included_degrees" else "world_3d_angle_convention") == expected_convention
                and isinstance(row.get("host_monotonic_seconds"), (int, float))
                and not isinstance(row.get("host_monotonic_seconds"), bool)
                and start is not None and end is not None
                and start <= row["host_monotonic_seconds"] <= end
                and isinstance(row.get(value_key), (int, float))
                and not isinstance(row.get(value_key), bool)
                and math.isfinite(row[value_key])
                and 0 <= row[value_key] <= 180
            ]
            deviation = pstdev(samples) if len(samples) >= 2 else None
            status = "accepted" if len(samples) >= 5 and deviation is not None and deviation <= 5.0 else "rejected"
            reference = {
                "status": status,
                "included_angle_mean_degrees": mean(samples) if samples else None,
                "included_angle_std_degrees": deviation,
                "sample_count": len(samples),
                "max_allowed_std_degrees": 5.0,
                "angle_convention": expected_convention,
                "neutral_window_host_monotonic_start_seconds": start,
                "neutral_window_host_monotonic_end_seconds": end,
            "neutral_window_time_basis": "host serial receipt boundaries, latency corrected only when supplied",
                "synchronization_status": fit.get("status", "estimated"),
            }
            if len(samples) < 5:
                reference["reason"] = "too_few_camera_samples_during_imu_neutral_window"
            elif deviation is None or deviation > 5.0:
                reference["reason"] = "camera_angle_not_stable_during_neutral_window"
            return reference

        sync_artifact["camera_neutral_reference"] = neutral_reference(
            "elbow_angle_world_3d_included_degrees",
            "mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees",
        )
        sync_artifact["camera_neutral_reference_2d"] = neutral_reference(
            "elbow_angle_included_degrees",
            "2d_image_space_included_angle_degrees",
        )
    calibration = dict(calibration)
    calibration["alignment_configured"] = bool(calibration.get("alignment_config"))
    calibration["neutral_reference_captured"] = (
        calibration.get("imu_neutral_reference", {}).get("status") == "accepted"
    )
    calibration["synchronization_validation"] = calibration.get("synchronization_validation") or {}
    store.write_json("calibration.json", calibration)
    store.write_json("sync.json", sync_artifact)
    return {"calibration": calibration, "synchronization": sync_artifact}
