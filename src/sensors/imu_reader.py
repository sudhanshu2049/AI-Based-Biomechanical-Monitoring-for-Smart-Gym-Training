"""Read ESP32 MPU6050 and MAX30100 NDJSON packets and save them to MySQL.

Sample line (one line per sensor, terminated by ``\\n``)::

    {"type":"sample","sensor_position":"bicep","i2c_address":"0x68",
     "elapsed_ms":1234,"acquired_at_us":1234567,"sequence":42,
     "accel_g":{"x":0.01,"y":-0.02,"z":1.00},
     "gyro_dps":{"x":1.2,"y":-0.4,"z":0.0}}

The forearm line has the same fields with sensor_position ``forearm`` and
i2c_address ``0x69``. Acceleration is in g (MPU6050 +/-2 g); angular velocity
is in degrees/second (MPU6050 +/-250 dps). A ``sensor_status`` line reports
the address and identity-register check. Both sensors must be confirmed before
any sample is saved. The database has no elapsed_ms column, so elapsed time is
used to derive ``recorded_at`` from the host time of the first received sample.
"""

import argparse
import copy
import json
import math
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from src.sensors.imu_calibration import calibrate_sample_packet
from src.sensors.sequence_tracking import SequenceTracker

SENSOR_ADDRESSES = {"bicep": "0x68", "forearm": "0x69"}
UINT32_MAX = (1 << 32) - 1
UINT32_MODULUS = 1 << 32


def parse_packet(line):
    """Parse and validate one ESP32 JSON line without opening devices."""
    if isinstance(line, bytes):
        line = line.decode("utf-8")
    if not isinstance(line, str) or not line.strip():
        raise ValueError("packet line is empty")
    try:
        packet = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError("packet is not valid JSON") from exc
    if not isinstance(packet, dict):
        raise ValueError("packet must be a JSON object")

    packet_type = packet.get("type")
    if packet_type == "max30100_sample":
        if packet.get("sensor_id") != "MAX30100":
            raise ValueError("MAX30100 packet sensor_id must be 'MAX30100'")
        timestamp_ms = packet.get("timestamp_ms")
        if (
            isinstance(timestamp_ms, bool)
            or not isinstance(timestamp_ms, int)
            or not 0 <= timestamp_ms <= UINT32_MAX
        ):
            raise ValueError("timestamp_ms must be an unsigned 32-bit integer")
        valid = packet.get("valid")
        heart_rate_valid = packet.get("heart_rate_valid")
        spo2_valid = packet.get("spo2_valid")
        if any(not isinstance(value, bool) for value in (valid, heart_rate_valid, spo2_valid)):
            raise ValueError("validity fields must be JSON booleans")
        if valid is not (heart_rate_valid and spo2_valid):
            raise ValueError("valid must match the combined HR and SpO2 validity flags")

        def nullable_measurement(name, enabled, lower, upper, integral=False):
            value = packet.get(name)
            if value is None:
                if enabled:
                    raise ValueError(f"{name} cannot be null when its validity flag is true")
                return None
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not lower <= value <= upper
                or (integral and not float(value).is_integer())
                or not enabled
            ):
                raise ValueError(f"{name} is invalid or conflicts with its validity flag")
            return int(value) if integral else float(value)

        heart_rate = nullable_measurement("heart_rate_bpm", heart_rate_valid, 30, 220)
        spo2 = nullable_measurement("spo2_percent", spo2_valid, 70, 100, integral=True)
        signal_quality = packet.get("signal_quality")
        if signal_quality is not None and not isinstance(signal_quality, str):
            raise ValueError("signal_quality must be a string when present")
        return {
            "type": packet_type,
            "sensor_id": "MAX30100",
            "heart_rate_bpm": heart_rate,
            "spo2_percent": spo2,
            "timestamp_ms": timestamp_ms,
            "valid": valid,
            "heart_rate_valid": heart_rate_valid,
            "spo2_valid": spo2_valid,
            "signal_quality": signal_quality,
        }

    position = packet.get("sensor_position")
    if position not in SENSOR_ADDRESSES:
        raise ValueError("sensor_position must be 'bicep' or 'forearm'")
    if packet.get("i2c_address") != SENSOR_ADDRESSES[position]:
        raise ValueError("sensor_position does not match its configured I2C address")

    elapsed_ms = packet.get("elapsed_ms")
    if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int):
        raise ValueError("elapsed_ms must be an integer")
    if not 0 <= elapsed_ms <= UINT32_MAX:
        raise ValueError("elapsed_ms must fit the firmware's unsigned 32-bit millis() value")

    if packet_type == "sensor_status":
        if not isinstance(packet.get("detected"), bool):
            raise ValueError("sensor_status detected must be a JSON boolean")
        return {
            "type": packet_type,
            "sensor_position": position,
            "i2c_address": packet["i2c_address"],
            "detected": packet["detected"],
            "elapsed_ms": elapsed_ms,
        }

    if packet_type != "sample":
        raise ValueError("type must be 'sensor_status', 'sample', or 'max30100_sample'")

    normalized = {
        "type": packet_type,
        "sensor_position": position,
        "i2c_address": packet["i2c_address"],
        "elapsed_ms": elapsed_ms,
    }
    if "sequence" in packet:
        sequence = packet["sequence"]
        if (
            isinstance(sequence, bool)
            or not isinstance(sequence, int)
            or not 0 <= sequence <= UINT32_MAX
        ):
            raise ValueError("sequence must be an unsigned 32-bit integer")
        normalized["sequence"] = sequence
    if "acquired_at_us" in packet:
        acquired_at_us = packet["acquired_at_us"]
        if (
            isinstance(acquired_at_us, bool)
            or not isinstance(acquired_at_us, int)
            or not 0 <= acquired_at_us <= UINT32_MAX
        ):
            raise ValueError("acquired_at_us must be an unsigned 32-bit micros() value")
        normalized["acquired_at_us"] = acquired_at_us
    for field in ("accel_g", "gyro_dps"):
        axes = packet.get(field)
        if not isinstance(axes, dict) or set(axes) != {"x", "y", "z"}:
            raise ValueError(f"{field} must contain exactly x, y, and z")
        normalized[field] = {}
        for axis in ("x", "y", "z"):
            value = axes[axis]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{field}.{axis} must be numeric")
            if not math.isfinite(value):
                raise ValueError(f"{field}.{axis} must be finite")
            normalized[field][axis] = float(value)
    return normalized


class ElapsedClock:
    """Map ESP32 millis() to host-local datetimes, including wrap/reset."""

    def __init__(self):
        self._anchor_elapsed = None
        self._anchor_extended_elapsed = None
        self._anchor_received_at = None
        self._previous_elapsed = None
        self._wraps = 0

    def to_datetime(self, elapsed_ms, received_at=None):
        received_at = received_at or datetime.now()
        if self._anchor_elapsed is None:
            self._anchor_elapsed = elapsed_ms
            self._anchor_extended_elapsed = elapsed_ms
            self._anchor_received_at = received_at
            self._previous_elapsed = elapsed_ms
            return received_at

        if elapsed_ms < self._previous_elapsed:
            wrapped = (
                self._previous_elapsed > 0xF0000000 and elapsed_ms < 0x0FFFFFFF
            )
            if wrapped:
                self._wraps += UINT32_MODULUS
            else:
                # millis() restarted with the ESP32; establish a new host anchor.
                self._anchor_elapsed = elapsed_ms
                self._anchor_extended_elapsed = elapsed_ms
                self._anchor_received_at = received_at
                self._wraps = 0

        self._previous_elapsed = elapsed_ms
        extended_elapsed = elapsed_ms + self._wraps
        return self._anchor_received_at + timedelta(
            milliseconds=extended_elapsed - self._anchor_extended_elapsed
        )


def packet_to_record(packet, session_id, recorded_at):
    """Map one validated MPU or MAX30100 packet to its existing table fields."""
    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise ValueError("session_id must be a positive integer")
    if packet.get("type") == "max30100_sample":
        return {
            "session_id": session_id,
            "sensor_id": "MAX30100",
            "recorded_at": recorded_at,
            "timestamp_ms": packet["timestamp_ms"],
            "heart_rate_bpm": packet["heart_rate_bpm"],
            "spo2_percent": packet["spo2_percent"],
            "valid": packet["valid"],
            "heart_rate_valid": packet["heart_rate_valid"],
            "spo2_valid": packet["spo2_valid"],
            "signal_quality": packet.get("signal_quality"),
        }
    if packet.get("type") != "sample":
        raise ValueError("only sensor sample packets can be mapped to database rows")
    return {
        "session_id": session_id,
        "recorded_at": recorded_at,
        "sensor_position": packet["sensor_position"],
        "accelerometer_x": packet["accel_g"]["x"],
        "accelerometer_y": packet["accel_g"]["y"],
        "accelerometer_z": packet["accel_g"]["z"],
        "gyroscope_x": packet["gyro_dps"]["x"],
        "gyroscope_y": packet["gyro_dps"]["y"],
        "gyroscope_z": packet["gyro_dps"]["z"],
    }


def _serial_defaults():
    import yaml

    project_root = Path(__file__).resolve().parents[2]
    config_path = project_root / "config.yaml"
    with config_path.open("r", encoding="utf-8") as config_file:
        config = yaml.safe_load(config_file) or {}
    serial_config = config.get("serial", {})
    return serial_config.get("port") or "COM11", int(serial_config.get("baud_rate", 115200))


def _log_imu_analysis_event(analysis_pipeline, item):
    """Run existing derived repetition analysis off the serial receiver thread."""
    event = analysis_pipeline.process_packet(item.packet, recorded_at=item.recorded_at)
    if event.get("status") == "neutral_reference_captured":
        print("IMU neutral reference captured for this session.")
    if event.get("status") in ("persistence_failed_retry_pending", "persistence_retry_pending"):
        print(
            "IMU repetition persistence is pending retry "
            f"({event.get('persistence_error_type', 'database error')})."
        )
    completed = event.get("completed_repetition")
    if completed is not None and event.get("persistence"):
        persistence = event["persistence"]
        print(
            f"Saved IMU repetition {completed['repetition_number']} "
            f"(record {persistence.get('imu_rep_id')}, "
            f"created={persistence.get('created')}, "
            f"ROM={completed['rom_degrees']:.1f} degrees)."
        )


def _print_reader_summary(
    *, serial_packets_received, valid_packets_parsed,
    invalid_packets_rejected, samples_ignored_until_ready,
    max30100_packets_queued, sequence_tracker, writer_stats,
):
    print("ESP32 sensor receiver summary:")
    print(
        f"  serial packets received={serial_packets_received}; "
        f"valid packets parsed={valid_packets_parsed}; "
        f"invalid packets rejected={invalid_packets_rejected}; "
        f"samples ignored before both sensors were ready={samples_ignored_until_ready}"
    )
    print("  per-sensor sequence analysis:")
    for position, stats in sequence_tracker.summary().items():
        print(
            f"    {position}: received={stats['total_received_samples']}, "
            f"missing={stats['missing_sequence_numbers']}, "
            f"duplicates={stats['duplicate_packets']}, "
            f"out_of_order={stats['out_of_order_packets']}, "
            f"resets={stats['sequence_resets']}, "
            f"legacy_unsequenced={stats['legacy_unsequenced_samples']}"
        )
    print(f"  MAX30100 packets queued={max30100_packets_queued}")
    print("  sensor database writer:")
    print(
        f"    enqueued={writer_stats['records_enqueued']}; "
        f"records committed={writer_stats['records_committed']} "
        f"(bicep={writer_stats['committed_by_sensor']['bicep']}, "
        f"forearm={writer_stats['committed_by_sensor']['forearm']}); "
        f"batches committed={writer_stats['batches_committed']}"
    )
    print(
        f"    queue depth={writer_stats['queue_current_depth']}; "
        f"queue high-water mark={writer_stats['queue_high_water_mark']}; "
        f"overflow count={writer_stats['queue_overflow_count']}; "
        f"overflow rejected records={writer_stats['queue_overflow_rejected_records']}; "
        f"final pending queue records={writer_stats['final_pending_queue_records']}; "
        f"buffered-record high-water={writer_stats['buffered_records_high_water_mark']}"
    )
    print(
        f"    database worker failures={writer_stats['database_worker_failures']}; "
        f"post-commit analytics records not processed={writer_stats['post_commit_unprocessed_records']}"
    )
    if writer_stats["worker_error_type"]:
        print(
            "    worker error: "
            f"{writer_stats['worker_error_type']}: {writer_stats['worker_error_message']}"
        )


def main(argv=None):
    default_port, default_baud = _serial_defaults()
    parser = argparse.ArgumentParser(description="Save ESP32 MPU6050 and MAX30100 samples to MySQL")
    parser.add_argument("--port", default=default_port, help="ESP32 serial port (default: config.yaml)")
    parser.add_argument("--baud-rate", type=int, default=default_baud)
    parser.add_argument("--session-id", type=int, required=True, help="Existing active workout_sessions.session_id")
    parser.add_argument(
        "--analysis-config",
        type=Path,
        help="JSON file with physically measured sensor alignment, hinge axis, and flexion sign",
    )
    parser.add_argument(
        "--capture-neutral-on-start",
        action="store_true",
        help="Explicitly capture the first synchronized pair as neutral; hold the arm in neutral before starting",
    )
    parser.add_argument(
        "--experiment",
        action="store_true",
        help="Run fresh stationary calibration, preserve host timing sidecars, and stream preliminary IMU angles",
    )
    parser.add_argument(
        "--calibration-window-seconds",
        type=float,
        default=4.0,
        help="Stationary calibration duration (3–5 seconds; default 4)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="Maximum raw IMU rows per MySQL transaction (default 100)",
    )
    parser.add_argument(
        "--flush-interval",
        type=float,
        default=0.25,
        help="Maximum seconds to hold a partial MySQL batch (default 0.25)",
    )
    parser.add_argument(
        "--queue-capacity",
        type=int,
        default=2000,
        help="Bounded record queue capacity; 2000 buffers about 10 seconds at 200 samples/s",
    )
    args = parser.parse_args(argv)
    if args.session_id <= 0:
        parser.error("--session-id must be a positive integer")
    if (
        args.batch_size <= 0
        or args.queue_capacity <= 0
        or not math.isfinite(args.flush_interval)
        or args.flush_interval <= 0
    ):
        parser.error("--batch-size, --queue-capacity, and --flush-interval must be positive")
    if args.capture_neutral_on_start and args.analysis_config is None:
        parser.error("--capture-neutral-on-start requires --analysis-config")
    if args.experiment and args.analysis_config is None:
        parser.error("--experiment requires a physically measured --analysis-config")
    if args.experiment and args.capture_neutral_on_start:
        parser.error("--experiment captures a stationary neutral window; do not use --capture-neutral-on-start")
    if args.analysis_config is not None and not args.capture_neutral_on_start and not args.experiment:
        parser.error(
            "--analysis-config requires --capture-neutral-on-start for the CLI; "
            "programmatic users may explicitly call ImuWorkoutPipeline.capture_neutral()"
        )

    # Serial access and DB imports happen only in this live-run function.
    from src.database.data_logger import save_imu_sensor_data, save_max30100_sensor_data
    from src.database.database import session_scope
    from src.database.queries import get_record_by_id
    from src.sensors.serial_communication import iter_serial_lines
    from src.sensors.imu_batch_writer import ImuBatchWriter

    workout_session = get_record_by_id("workout_sessions", args.session_id)
    if workout_session is None:
        parser.error(f"workout session {args.session_id} does not exist")
    selected_arm = workout_session.get("selected_arm")
    analysis_pipeline = None
    experiment_configuration = None
    if args.analysis_config is not None:
        if workout_session is None:
            parser.error(f"workout session {args.session_id} does not exist")
        athlete_id = workout_session.get("athlete_id")
        if athlete_id is None:
            parser.error("IMU analysis requires a workout session explicitly assigned to an athlete")
        if selected_arm not in ("left", "right"):
            parser.error("IMU analysis requires workout_sessions.selected_arm to be left or right")
        try:
            with args.analysis_config.open("r", encoding="utf-8") as config_file:
                analysis_config = json.load(config_file)
            alignment_values = analysis_config["alignment"]
            hinge_values = analysis_config["hinge_axis"]
            movement_options = analysis_config.get("movement", {})
            from src.sensors.imu_articulation import ElbowHingeAxis, SensorSegmentAlignment
            SensorSegmentAlignment(
                q_bicep_segment_from_sensor=alignment_values["q_bicep_segment_from_sensor"],
                q_forearm_segment_from_sensor=alignment_values["q_forearm_segment_from_sensor"],
            )
            ElbowHingeAxis(
                hinge_values["axis_bicep_segment"],
                positive_rotation_sign=hinge_values["positive_rotation_sign"],
            )
            if isinstance(analysis_config["flexion_sign"], bool) or analysis_config["flexion_sign"] not in (-1, 1):
                raise ValueError("flexion_sign must be +1 or -1 based on a physical direction check")
            if args.experiment:
                if analysis_config.get("physical_alignment_confirmed") is not True:
                    raise ValueError("experimental DBCI requires physical_alignment_confirmed: true")
                if not isinstance(analysis_config.get("physical_alignment_method"), str) or not analysis_config["physical_alignment_method"].strip():
                    raise ValueError("experimental DBCI requires a non-empty physical_alignment_method")
                experiment_configuration = analysis_config
            else:
                from src.sensors.imu_workout_pipeline import ImuWorkoutPipeline

                analysis_pipeline = ImuWorkoutPipeline(
                    athlete_id=athlete_id,
                    session_id=args.session_id,
                    arm=selected_arm,
                    alignment=SensorSegmentAlignment(
                        q_bicep_segment_from_sensor=alignment_values["q_bicep_segment_from_sensor"],
                        q_forearm_segment_from_sensor=alignment_values["q_forearm_segment_from_sensor"],
                    ),
                    hinge_axis=ElbowHingeAxis(
                        hinge_values["axis_bicep_segment"],
                        positive_rotation_sign=hinge_values["positive_rotation_sign"],
                    ),
                    flexion_sign=analysis_config["flexion_sign"],
                    capture_neutral_on_first_pair=args.capture_neutral_on_start,
                    movement_options=movement_options,
                )
        except KeyError as exc:
            parser.error(
                "missing alignment JSON setting or Stage 7 database table "
                f"({exc.args[0]}); verify the configuration and apply the additive migration"
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            parser.error(f"invalid IMU analysis configuration ({type(exc).__name__})")
    calibration_enabled = selected_arm == "right" and not args.experiment
    if args.experiment:
        print(
            "Fresh per-session bicep/forearm stationary calibration enabled; "
            "the stored right-arm bias profile will not be reused."
        )
    elif calibration_enabled:
        print("Right-arm gyroscope bias correction enabled for this session.")
    else:
        print(
            "Right-arm gyroscope bias correction disabled; "
            f"session selected_arm is {selected_arm!r}. Raw samples will still be saved."
        )
    if args.experiment:
        print(
            f"Experimental DBCI acquisition enabled. Hold the selected arm still in the "
            f"neutral pose for {args.calibration_window_seconds:g} seconds."
        )
    elif analysis_pipeline is None:
        print("Derived IMU repetitions are disabled; raw sensor samples will still be saved.")
    else:
        print(
            "Derived IMU repetition analysis is enabled with explicit alignment and hinge configuration. "
            "Results remain preliminary and unvalidated."
        )
        if args.capture_neutral_on_start:
            print("Hold the selected arm in the configured neutral pose; the first synchronized pair will set zero.")

    experiment_store = None
    stationary_window = None
    experiment_clock = None
    experiment_calibration = None
    experiment_packets = []
    experiment_processor = None
    experiment_failure_reason = None
    experiment_artifacts_healthy = True
    if args.experiment:
        from src.sensors.experiment_artifacts import SessionArtifactStore
        from src.sensors.experiment_calibration import StationaryCalibrationWindow
        from src.sensors.experiment_synchronization import DeviceClockSynchronizer

        try:
            experiment_store = SessionArtifactStore(
                args.session_id, workout_session["athlete_id"], selected_arm
            )
            stationary_window = StationaryCalibrationWindow(
                duration_seconds=args.calibration_window_seconds
            )
        except (OSError, TypeError, ValueError) as exc:
            parser.error(f"could not initialize experiment artifacts/calibration ({type(exc).__name__})")
        experiment_clock = DeviceClockSynchronizer()

    statuses = {"bicep": None, "forearm": None}
    sequence_tracker = SequenceTracker()
    elapsed_clock = ElapsedClock()
    max30100_elapsed_clock = ElapsedClock()
    ready_announced = False
    serial_packets_received = 0
    valid_packets_parsed = 0
    invalid_packets_rejected = 0
    samples_ignored_until_ready = 0
    max30100_packets_queued = 0
    capture_error = None
    stopped_by_user = False
    next_diagnostic_at = time.monotonic() + 5.0

    def save_sensor_capture_record(values, *, session=None):
        if values.get("sensor_id") == "MAX30100":
            return save_max30100_sensor_data(values, session=session)
        return save_imu_sensor_data(values, session=session)

    def process_analysis_after_commit(item):
        if analysis_pipeline is not None and item.packet.get("type") == "sample":
            _log_imu_analysis_event(analysis_pipeline, item)

    def flush_pending_repetition_on_worker_shutdown():
        if analysis_pipeline is None or not analysis_pipeline.has_pending_persistence:
            return
        retry = analysis_pipeline.retry_pending()
        if retry["saved"]:
            print(
                "Saved pending IMU repetition "
                f"{retry['persistence'].get('imu_rep_id')} during database-worker shutdown."
            )
            return
        print(
            "An IMU repetition remains unsaved in memory "
            f"({retry.get('error_type', 'unknown error')}); raw sensor rows remain saved."
        )
        raise RuntimeError("pending IMU repetition could not be persisted during shutdown")

    writer = ImuBatchWriter(
        session_scope_factory=session_scope,
        save_sample=save_sensor_capture_record,
        batch_size=args.batch_size,
        flush_interval_seconds=args.flush_interval,
        queue_capacity=args.queue_capacity,
        after_commit=process_analysis_after_commit,
        on_shutdown=flush_pending_repetition_on_worker_shutdown,
    ).start()
    serial_lines = iter_serial_lines(args.port, args.baud_rate)
    print(f"Listening on {args.port} at {args.baud_rate} baud for session {args.session_id}.")
    try:
        for line in serial_lines:
            if not line:
                continue
            serial_packets_received += 1
            worker_failure = writer.failure
            if worker_failure is not None:
                capture_error = worker_failure
                print(
                    "IMU database worker failed; stopping serial capture "
                    f"({type(worker_failure).__name__})."
                )
                break
            host_received_at_utc = datetime.now(timezone.utc)
            host_received_at_local = host_received_at_utc.astimezone().replace(tzinfo=None)
            host_received_monotonic = time.monotonic()
            try:
                packet = parse_packet(line)
            except ValueError as exc:
                invalid_packets_rejected += 1
                if invalid_packets_rejected == 1 or invalid_packets_rejected % 100 == 0:
                    print(
                        f"Rejected invalid serial packet #{invalid_packets_rejected}: {exc}"
                    )
                continue
            valid_packets_parsed += 1

            if packet["type"] == "max30100_sample":
                recorded_at = max30100_elapsed_clock.to_datetime(
                    packet["timestamp_ms"], received_at=host_received_at_local
                )
                record = packet_to_record(packet, args.session_id, recorded_at)
                if not writer.enqueue(record, copy.deepcopy(packet), recorded_at):
                    capture_error = writer.failure or RuntimeError(
                        "sensor database queue is full; capture stopped to avoid silent data loss"
                    )
                    print(
                        "CAPTURE ERROR: sensor database queue overflowed; "
                        "recording is stopping and will not be reported as complete."
                    )
                    break
                max30100_packets_queued += 1
                continue

            if packet["type"] == "sensor_status":
                position = packet["sensor_position"]
                detected = packet["detected"]
                if statuses[position] != detected:
                    state = "confirmed" if detected else "NOT detected"
                    print(f"{position} MPU6050 at {packet['i2c_address']}: {state}.")
                statuses[position] = detected
                if all(value is True for value in statuses.values()) and not ready_announced:
                    print("Both MPU6050 addresses confirmed; saving samples.")
                    ready_announced = True
                elif not all(value is True for value in statuses.values()):
                    ready_announced = False
                continue

            sequence_status = sequence_tracker.observe(packet)
            if sequence_status == "sequence_reset":
                print(
                    f"ESP32 sequence reset detected for {packet['sensor_position']} "
                    "(elapsed_ms also restarted); continuing with a new sequence baseline."
                )

            if not all(value is True for value in statuses.values()):
                samples_ignored_until_ready += 1
                continue

            clock_observation = None
            if args.experiment:
                clock_observation = experiment_clock.observe(
                    packet["elapsed_ms"],
                    host_received_monotonic,
                    packet["sensor_position"],
                    acquired_at_us=packet.get("acquired_at_us"),
                )
                if clock_observation["status"] == "device_clock_reset":
                    experiment_failure_reason = "esp32_clock_reset_during_capture"
                    print("ESP32 clock reset detected; synchronization will be rejected.")
                elif clock_observation["status"] == "mixed_timestamp_sources":
                    experiment_failure_reason = "mixed_acquisition_timestamp_sources"
                    print("Firmware timestamp fields changed during capture; synchronization will be rejected.")
                if experiment_artifacts_healthy:
                    try:
                        experiment_store.append("imu", {
                            "device_elapsed_ms": packet["elapsed_ms"],
                            "device_elapsed_ms_extended": clock_observation.get("elapsed_ms_extended"),
                            "device_acquired_at_us": packet.get("acquired_at_us"),
                            "device_acquisition_elapsed_us_extended": clock_observation.get("acquired_at_us_extended"),
                            "host_received_at_utc": host_received_at_utc.isoformat(),
                            "host_received_monotonic_seconds": host_received_monotonic,
                            "sensor_position": packet["sensor_position"],
                            "i2c_address": packet["i2c_address"],
                            "accel_g": packet["accel_g"],
                            "gyro_dps": packet["gyro_dps"],
                        })
                    except Exception as exc:
                        experiment_artifacts_healthy = False
                        experiment_failure_reason = f"imu_sidecar_write_failed:{type(exc).__name__}"
                        print("IMU sidecar write failed; raw MySQL sampling continues, DBCI will be unavailable.")

            buffered_this_packet = False
            if (
                args.experiment
                and stationary_window is not None
                and experiment_calibration is None
                and experiment_failure_reason is None
            ):
                before = len(stationary_window.samples[packet["sensor_position"]])
                calibration_state = stationary_window.add(
                    packet,
                    host_monotonic_seconds=host_received_monotonic,
                    host_wall_utc=host_received_at_utc,
                )
                buffered_this_packet = (
                    len(stationary_window.samples[packet["sensor_position"]]) > before
                )
                if buffered_this_packet:
                    experiment_packets.append(packet)
                if calibration_state == "device_clock_reset":
                    experiment_failure_reason = "esp32_millis_reset_during_calibration"
                elif calibration_state == "complete":
                    experiment_calibration = stationary_window.evaluate(
                        session_id=args.session_id,
                        athlete_id=workout_session["athlete_id"],
                        selected_arm=selected_arm,
                        alignment_config=experiment_configuration["alignment"],
                    )
                    experiment_calibration.update({
                        "alignment_config": experiment_configuration["alignment"],
                        "hinge_axis_config": experiment_configuration["hinge_axis"],
                        "flexion_sign": experiment_configuration["flexion_sign"],
                        "alignment_configured": True,
                        "physical_alignment_confirmed": True,
                        "physical_alignment_method": experiment_configuration["physical_alignment_method"],
                        "dbci_tolerance_degrees": experiment_configuration.get("dbci_tolerance_degrees"),
                        "dbci_tolerance_source": experiment_configuration.get("dbci_tolerance_source", ""),
                        "synchronization_validation": experiment_configuration.get("synchronization_validation", {}),
                    })
                    if experiment_calibration["accepted"]:
                        from src.sensors.camera_imu_experiment import ExperimentalImuAngleStream

                        try:
                            experiment_processor = ExperimentalImuAngleStream(
                                selected_arm=selected_arm,
                                calibration=experiment_calibration,
                                alignment_config=experiment_configuration["alignment"],
                                hinge_config=experiment_configuration["hinge_axis"],
                                flexion_sign=experiment_configuration["flexion_sign"],
                            )
                            neutral = experiment_processor.capture_neutral_window(experiment_packets)
                            experiment_calibration["imu_neutral_reference"] = {
                                "status": "accepted",
                                **neutral,
                            }
                            print(
                                "Stationary calibration accepted for both sensors; "
                                f"neutral reference averaged {neutral['pair_count']} synchronized orientation pairs."
                            )
                        except (ValueError, RuntimeError) as exc:
                            experiment_calibration["imu_neutral_reference"] = {
                                "status": "rejected",
                                "reason": type(exc).__name__,
                            }
                            experiment_processor = None
                            print(f"IMU neutral reference rejected ({type(exc).__name__}).")
                    else:
                        print(
                            "Stationary calibration rejected: "
                            + ", ".join(experiment_calibration["quality"]["reasons"])
                        )
                    if experiment_artifacts_healthy:
                        experiment_store.write_json("calibration.json", experiment_calibration)

            # Keep corrected gyro axes available to downstream Python
            # processing while packet_to_record persists the untouched gyro_dps.
            if calibration_enabled:
                packet = calibrate_sample_packet(packet, selected_arm=selected_arm)
            recorded_at = elapsed_clock.to_datetime(
                packet["elapsed_ms"], received_at=host_received_at_local
            )
            record = packet_to_record(packet, args.session_id, recorded_at)
            if not writer.enqueue(record, copy.deepcopy(packet), recorded_at):
                capture_error = writer.failure or RuntimeError(
                    "IMU database queue is full; capture stopped to avoid silent data loss"
                )
                print(
                    "CAPTURE ERROR: sensor database queue overflowed; "
                    "recording is stopping and will not be reported as complete."
                )
                break
            if (
                args.experiment
                and experiment_processor is not None
                and not buffered_this_packet
                and experiment_failure_reason is None
            ):
                angle_result = experiment_processor.process_packet(packet)
                if angle_result is not None and experiment_artifacts_healthy:
                    try:
                        experiment_store.append("angles", {
                            "device_elapsed_ms": packet["elapsed_ms"],
                            "device_elapsed_ms_extended": angle_result.get("elapsed_ms_extended"),
                                "device_acquired_at_us": packet.get("acquired_at_us"),
                                "device_acquisition_elapsed_us_extended": clock_observation.get("acquired_at_us_extended"),
                            "host_received_at_utc": host_received_at_utc.isoformat(),
                            "host_received_monotonic_seconds": host_received_monotonic,
                            "angle_valid": angle_result.get("angle_valid") is True,
                            "elbow_angle_degrees": angle_result.get("signed_angle_degrees"),
                            "angle_convention": angle_result.get("angle_convention"),
                            "angle_kind": angle_result.get("angle_kind"),
                            "status": angle_result.get("status"),
                            "pair_skew_ms": angle_result.get("pair_skew_ms"),
                            "off_axis_rotation_degrees": angle_result.get("off_axis_rotation_degrees"),
                            "anatomical_angle_validated": False,
                        })
                    except Exception as exc:
                        experiment_artifacts_healthy = False
                        experiment_failure_reason = f"imu_angle_sidecar_write_failed:{type(exc).__name__}"
                        print("IMU angle sidecar write failed; DBCI will be unavailable.")
            now_monotonic = time.monotonic()
            if now_monotonic >= next_diagnostic_at:
                writer_stats = writer.snapshot()
                print(
                    "IMU capture progress: "
                    f"serial lines={serial_packets_received}, valid={valid_packets_parsed}, "
                    f"invalid={invalid_packets_rejected}; "
                    f"DB committed={writer_stats['records_committed']} "
                    f"in {writer_stats['batches_committed']} batches; "
                    f"queue={writer_stats['queue_current_depth']}/"
                    f"{args.queue_capacity} (high-water="
                    f"{writer_stats['queue_high_water_mark']}, "
                    f"overflow={writer_stats['queue_overflow_count']})."
                )
                next_diagnostic_at = now_monotonic + 5.0
    except KeyboardInterrupt:
        stopped_by_user = True
        print("Stopping IMU reader.")
    except Exception as exc:
        capture_error = exc
        print(f"IMU receiver stopped with an error ({type(exc).__name__}).")
    finally:
        try:
            serial_lines.close()
        except Exception:
            pass
        writer_stopped = writer.stop_and_join(timeout_seconds=15.0)
        if capture_error is None and writer.failure is not None:
            capture_error = writer.failure
        if not writer_stopped and capture_error is None:
            capture_error = writer.failure or TimeoutError(
                "database worker did not stop cleanly; capture completion is uncertain"
            )
        writer_stats = writer.snapshot()
        _print_reader_summary(
            serial_packets_received=serial_packets_received,
            valid_packets_parsed=valid_packets_parsed,
            invalid_packets_rejected=invalid_packets_rejected,
            samples_ignored_until_ready=samples_ignored_until_ready,
            max30100_packets_queued=max30100_packets_queued,
            sequence_tracker=sequence_tracker,
            writer_stats=writer_stats,
        )
        if args.experiment and experiment_store is not None:
            if experiment_calibration is None:
                experiment_calibration = {
                    "status": "incomplete",
                    "accepted": False,
                    "session_id": args.session_id,
                    "athlete_id": workout_session["athlete_id"],
                    "selected_arm": selected_arm,
                    "alignment_config": experiment_configuration.get("alignment"),
                    "hinge_axis_config": experiment_configuration.get("hinge_axis"),
                    "flexion_sign": experiment_configuration.get("flexion_sign"),
                        "physical_alignment_confirmed": experiment_configuration.get("physical_alignment_confirmed", False),
                    "physical_alignment_method": experiment_configuration.get("physical_alignment_method"),
                    "sensor_estimates": {},
                    "imu_neutral_reference": {"status": "unavailable"},
                    "quality": {
                        "status": "rejected",
                        "reasons": [experiment_failure_reason or "stationary_calibration_window_incomplete"],
                    },
                }
            if experiment_failure_reason:
                experiment_calibration["experiment_warning"] = experiment_failure_reason
            try:
                from src.sensors.camera_imu_experiment import finalize_experiment_artifacts

                finalized = finalize_experiment_artifacts(
                    experiment_store, experiment_calibration, experiment_clock
                )
                clock_status = finalized["synchronization"]["device_clock"]
                residual = clock_status.get("p95_residual_seconds")
                print(
                    "Clock fit status: "
                    f"{clock_status['status']}; observations={clock_status['observation_count']}; "
                    f"p95 residual={residual if residual is not None else 'unavailable'} seconds."
                )
                if not clock_status["adequate_for_experimental_matching"]:
                    print("DBCI is unavailable: " + ", ".join(clock_status["reasons"]))
                elif not finalized["synchronization"]["camera_neutral_reference"]["status"] == "accepted":
                    print("DBCI is unavailable: camera neutral baseline was not accepted.")
                print("Experiment artifacts:", experiment_store.session_dir)
            except Exception as exc:
                print(f"Could not finalize experiment metadata ({type(exc).__name__}); DBCI is unavailable.")
        if capture_error is not None:
            print(
                "CAPTURE INCOMPLETE: queued sensor records may remain uncommitted; "
                f"reason={type(capture_error).__name__}: {capture_error}"
            )
        elif stopped_by_user:
            print("Capture stopped by user; queued records were flushed if the worker completed.")
        elif writer_stats["final_pending_queue_records"] == 0:
            print("Capture completed with all accepted sensor records committed.")
    if capture_error is not None:
        raise RuntimeError(
            "IMU capture did not complete cleanly; inspect receiver and database-worker diagnostics"
        ) from capture_error


if __name__ == "__main__":
    main()
