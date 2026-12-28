import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.analytics.camera_imu_experiment import get_camera_imu_experiment
from src.dashboard import app as dashboard_app
from src.sensors.experiment_artifacts import SessionArtifactStore, read_jsonl
from src.sensors.experiment_calibration import StationaryCalibrationWindow
from src.sensors.experiment_synchronization import (
    DeviceClockSynchronizer,
    DeviceMillisUnwrapper,
    map_device_elapsed_to_host_monotonic,
)


def packet(position, elapsed_ms, *, gyro=(0.2, -0.1, 0.05), accel=(0.0, 0.0, 1.0)):
    address = "0x68" if position == "bicep" else "0x69"
    return {
        "type": "sample",
        "sensor_position": position,
        "i2c_address": address,
        "elapsed_ms": elapsed_ms,
        "accel_g": dict(zip(("x", "y", "z"), accel)),
        "gyro_dps": dict(zip(("x", "y", "z"), gyro)),
    }


class ExperimentCalibrationTests(unittest.TestCase):
    def test_stationary_window_estimates_distinct_sensor_biases(self):
        window = StationaryCalibrationWindow(duration_seconds=3.0)
        elapsed = 0
        for index in range(151):
            elapsed = index * 20
            for position, gyro in (("bicep", (0.2, -0.1, 0.05)), ("forearm", (-0.3, 0.4, 0.1))):
                window.add(packet(position, elapsed, gyro=gyro), host_monotonic_seconds=100 + elapsed / 1000)
        self.assertTrue(window.complete)
        result = window.evaluate(
            session_id=12,
            athlete_id=5,
            selected_arm="right",
            alignment_config={"measured": True},
        )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["sensor_estimates"]["bicep"]["gyro_bias_dps"]["x"], 0.2)
        self.assertEqual(result["sensor_estimates"]["forearm"]["gyro_bias_dps"]["x"], -0.3)
        self.assertIsNone(result["sensor_estimates"]["bicep"]["accelerometer_axis_bias_g"])

    def test_window_rejects_moving_samples(self):
        window = StationaryCalibrationWindow(duration_seconds=3.0)
        for index in range(151):
            elapsed = index * 20
            for position in ("bicep", "forearm"):
                window.add(
                    packet(position, elapsed, gyro=(30.0, 0.0, 0.0)),
                    host_monotonic_seconds=50 + elapsed / 1000,
                )
        result = window.evaluate(
            session_id=12, athlete_id=5, selected_arm="left", alignment_config={}
        )
        self.assertFalse(result["accepted"])
        self.assertTrue(any("mean_gyro_magnitude" in reason for reason in result["quality"]["reasons"]))


class ExperimentSynchronizationTests(unittest.TestCase):
    def test_per_sensor_micros_fit_reports_estimated_clock_and_i2c_read_skew(self):
        sync = DeviceClockSynchronizer()
        for index in range(60):
            loop_ms = index * 100
            acquired_us = loop_ms * 1000
            sync.observe(loop_ms, 100.03 + acquired_us / 1_000_000, "bicep", acquired_at_us=acquired_us)
            sync.observe(loop_ms, 100.032 + (acquired_us + 2000) / 1_000_000, "forearm", acquired_at_us=acquired_us + 2000)
        fit = sync.fit()
        self.assertTrue(fit["adequate_for_experimental_matching"])
        self.assertEqual(fit["synchronization_classification"], "estimated")
        self.assertFalse(fit["acquisition_synchronization_established"])
        self.assertTrue(fit["per_sensor_acquisition_timestamps_available"])
        self.assertEqual(fit["paired_loop_timestamps"], 60)
        self.assertAlmostEqual(fit["i2c_read_completion_skew_p95_ms"], 2.0)
        mapped = map_device_elapsed_to_host_monotonic(3_000_000, fit)
        self.assertAlmostEqual(mapped, 103.031, places=2)

    def test_clock_fit_maps_device_time_to_host_monotonic(self):
        sync = DeviceClockSynchronizer()
        for tick in range(0, 6001, 10):
            position = "bicep" if (tick // 10) % 2 == 0 else "forearm"
            sync.observe(tick, 80.0 + tick / 1000.0, position)
        fit = sync.fit()
        self.assertTrue(fit["adequate_for_experimental_matching"])
        self.assertAlmostEqual(map_device_elapsed_to_host_monotonic(3500, fit), 83.5, places=6)

    def test_uint32_wrap_is_extended_but_reset_is_rejected(self):
        unwrapper = DeviceMillisUnwrapper()
        self.assertEqual(unwrapper.update(0xFFFFFFF0), 0xFFFFFFF0)
        self.assertEqual(unwrapper.update(0x10), (1 << 32) + 0x10)
        self.assertIsNone(unwrapper.update(0))
        self.assertTrue(unwrapper.reset_detected)


class ExperimentArtifactTests(unittest.TestCase):
    def test_session_context_prevents_owner_or_arm_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SessionArtifactStore(12, 5, "right", root=directory)
            store.append("imu", {"sensor_position": "bicep"})
            self.assertEqual(read_jsonl(Path(directory) / "session-12" / "imu_samples.jsonl")[0]["athlete_id"], 5)
            with self.assertRaises(ValueError):
                SessionArtifactStore(12, 6, "right", root=directory)
            with self.assertRaises(ValueError):
                SessionArtifactStore(12, 5, "left", root=directory)


class CameraImuExperimentServiceTests(unittest.TestCase):
    def test_matched_samples_produce_experimental_dbci_for_owned_session(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SessionArtifactStore(12, 5, "right", root=directory)
            store.write_json("calibration.json", {
                "athlete_id": 5,
                "session_id": 12,
                "selected_arm": "right",
                "accepted": True,
                "physical_alignment_confirmed": True,
                "alignment_configured": True,
                "neutral_reference_captured": True,
                "dbci_tolerance_degrees": 10.0,
                "dbci_tolerance_source": "predeclared tolerance in protocol v1",
                "synchronization_validation": {
                    "acquisition_sync_confirmed": True,
                    "method": "synthetic validated timing fixture",
                    "receipt_latency_correction_seconds": 0.0,
                    "timing_uncertainty_seconds": 0.005,
                    "maximum_timing_uncertainty_seconds": 0.01,
                },
            })
            fit = {
                "status": "adequate_experimental",
                "adequate_for_experimental_matching": True,
                "per_sensor_acquisition_timestamps_available": True,
                "device_time_unit": "microseconds",
                "device_time_origin": 1_000_000,
                "device_elapsed_origin_us": 1_000_000,
                "host_monotonic_at_device_origin_seconds": 10.0,
                "slope_seconds_per_device_second": 1.0,
            }
            store.write_json("sync.json", {
                "device_clock": fit,
                "camera_neutral_reference": {
                    "status": "accepted",
                    "included_angle_mean_degrees": 120.0,
                    "angle_convention": "mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees",
                },
            })
            for index in range(10):
                host_time = 10.0 + index * 0.1
                angle = index * 2.0
                store.write_camera_sample(
                    recorded_at="2026-12-02T00:00:00",
                    host_wall_utc="2026-12-02T00:00:00+00:00",
                    host_monotonic_seconds=host_time,
                    elbow_angle_included_degrees=120.0 - angle,
                    elbow_angle_3d_degrees=120.0 - angle,
                    world_landmark_min_visibility=0.5,
                    shoulder_angle_degrees=0.0,
                    movement_phase="FLEXION",
                )
                store.append("angles", {
                    "device_elapsed_ms_extended": 1000 + index * 100,
                    "device_acquisition_elapsed_us_extended": 1_000_000 + index * 100_000,
                    "angle_valid": True,
                    "elbow_angle_degrees": angle,
                    "angle_convention": "neutral_relative_elbow_flexion_degrees",
                })

            with patch(
                "src.analytics.camera_imu_experiment.get_session_analytics",
                return_value={"session": {"session_id": 12, "athlete_id": 5, "selected_arm": "right"}},
            ):
                result = get_camera_imu_experiment(5, 12, tau_degrees=10, artifact_root=directory)
            self.assertEqual(result["status"], "available_experimental")
            self.assertEqual(result["dbci"], 100.0)
            self.assertEqual(result["matched_sample_count"], 10)
            self.assertEqual(result["camera_angle_source"], "mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees")

    def test_2d_camera_angle_is_not_accepted_as_a_dbci_input(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SessionArtifactStore(12, 5, "right", root=directory)
            calibration = {
                "athlete_id": 5, "session_id": 12, "selected_arm": "right",
                "accepted": True, "physical_alignment_confirmed": True,
                "alignment_configured": True, "neutral_reference_captured": True,
            }
            store.write_json("calibration.json", calibration)
            store.write_json("sync.json", {
                "device_clock": {
                    "adequate_for_experimental_matching": True,
                    "per_sensor_acquisition_timestamps_available": True,
                },
                "camera_neutral_reference": {
                    "status": "accepted",
                    "included_angle_mean_degrees": 120.0,
                    "angle_convention": "2d_image_space_included_angle_degrees",
                },
            })
            with patch(
                "src.analytics.camera_imu_experiment.get_session_analytics",
                return_value={"session": {"session_id": 12, "athlete_id": 5, "selected_arm": "right"}},
            ):
                result = get_camera_imu_experiment(5, 12, artifact_root=directory)
            self.assertIsNone(result["dbci"])
            self.assertEqual(result["reason"], "compatible_3d_camera_angle_not_available")

    def test_receipt_fit_without_external_acquisition_validation_withholds_dbci(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SessionArtifactStore(12, 5, "right", root=directory)
            store.write_json("calibration.json", {
                "athlete_id": 5, "session_id": 12, "selected_arm": "right",
                "accepted": True, "physical_alignment_confirmed": True,
                "alignment_configured": True, "neutral_reference_captured": True,
                "dbci_tolerance_degrees": 10,
                "dbci_tolerance_source": "predeclared protocol",
                "synchronization_validation": {"acquisition_sync_confirmed": False},
            })
            store.write_json("sync.json", {
                "device_clock": {
                    "adequate_for_experimental_matching": True,
                    "per_sensor_acquisition_timestamps_available": True,
                },
                "camera_neutral_reference": {
                    "status": "accepted",
                    "included_angle_mean_degrees": 120,
                    "angle_convention": "mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees",
                },
            })
            with patch(
                "src.analytics.camera_imu_experiment.get_session_analytics",
                return_value={"session": {"session_id": 12, "athlete_id": 5, "selected_arm": "right"}},
            ):
                result = get_camera_imu_experiment(5, 12, artifact_root=directory)
            self.assertIsNone(result["dbci"])
            self.assertEqual(result["reason"], "physical_acquisition_synchronization_and_uncertainty_bound_required")

    def test_foreign_or_unassigned_session_is_not_loaded(self):
        with patch("src.analytics.camera_imu_experiment.get_session_analytics", return_value=None):
            self.assertIsNone(get_camera_imu_experiment(5, 99, artifact_root="unused"))


class ExperimentalDbciDashboardTests(unittest.TestCase):
    def test_page_renders_unavailable_state_without_fabricating_values(self):
        row = {"session_id": 12, "exercise_name": "Bicep Curl", "selected_arm": "right"}
        result = {
            "athlete_id": 5,
            "session_id": 12,
            "selected_arm": "right",
            "status": "unavailable",
            "reason": "physical_sensor_alignment_not_confirmed",
            "matched_sample_count": 0,
            "dbci": None,
        }
        with (
            patch.object(dashboard_app, "scoped_sessions", return_value=[row]),
            patch.object(dashboard_app, "valid_session_selection", return_value=True),
            patch.object(dashboard_app, "get_camera_imu_experiment", return_value=result),
            patch.object(dashboard_app.st, "header"),
            patch.object(dashboard_app.st, "warning"),
            patch.object(dashboard_app.st, "markdown"),
            patch.object(dashboard_app.st, "selectbox", return_value=12),
            patch.object(dashboard_app.st, "text_input", return_value=""),
            patch.object(dashboard_app.st, "caption") as caption,
            patch.object(dashboard_app.st, "info") as info,
        ):
            dashboard_app._render_experimental_dbci_page(5, [])
        self.assertEqual(info.call_count, 3)
        self.assertTrue(any(
            "physical_sensor_alignment_not_confirmed" in call.args[0]
            for call in caption.call_args_list
        ))


if __name__ == "__main__":
    unittest.main()
