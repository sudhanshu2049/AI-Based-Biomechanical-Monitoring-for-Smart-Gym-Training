"""
AI Biomechanical Digital Twin
Bicep Curl Analysis System

Features:
- Live HD camera
- MediaPipe pose estimation
- Left/right elbow angle calculation
- Shoulder angle calculation
- Active-arm selection
- Automatic repetition counting
- Movement phase detection
- FPS monitoring

Controls:
L = Select anatomical left arm
R = Select anatomical right arm
S = Start counting session
C = Reset counter
Q = Exit
"""

import cv2
import mediapipe as mp
import math
import time
import yaml
from datetime import datetime, timezone
from pathlib import Path

from src.vision.video_reader import VideoReader

from src.biomechanics.range_of_motion import RangeOfMotionTracker
from src.database.capture_logger import CaptureLogger

from src.vision.angle_calculation import (
    calculate_elbow_angle,
    calculate_elbow_angle_3d,
    calculate_shoulder_angle,
)

from src.biomechanics.repetition_counter import BicepCurlCounter


class PoseEstimator:

    def __init__(self):

        self.mp_pose = mp.solutions.pose
        self.mp_draw = mp.solutions.drawing_utils

        self.pose = self.mp_pose.Pose(
            static_image_mode=False,
            model_complexity=1,
            smooth_landmarks=True,
            enable_segmentation=False,
            min_detection_confidence=0.6,
            min_tracking_confidence=0.6,
        )

    def detect_pose(self, frame):

        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

        results = self.pose.process(rgb_frame)

        if results.pose_landmarks:

            self.mp_draw.draw_landmarks(
                frame, results.pose_landmarks, self.mp_pose.POSE_CONNECTIONS
            )

        return frame, results

    def close(self):
        self.pose.close()


def display_text(frame, text, position, color=(255, 255, 255), scale=0.8):

    cv2.putText(
        frame, text, position, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2, cv2.LINE_AA
    )


def _measurement_sample_interval():
    config_path = Path(__file__).resolve().parents[2] / "config.yaml"
    with config_path.open("r", encoding="utf-8") as config_file:
        config = yaml.safe_load(config_file) or {}
    camera_config = config.get("camera", {})
    interval = float(camera_config.get("biomechanical_sample_interval_seconds", 0.25))
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("camera.biomechanical_sample_interval_seconds must be positive")
    return interval


def _select_athlete(athletes=None, input_fn=input, output_fn=print):
    """Prompt for an existing athlete before opening the camera."""
    if athletes is None:
        from src.database.queries import list_athletes

        athletes = list_athletes(order_by="athlete_name")
    if not athletes:
        output_fn(
            "No athletes are registered. Create one with "
            "python -m src.database.athlete_cli create --name \"Name\" first."
        )
        return None

    by_id = {athlete["athlete_id"]: athlete for athlete in athletes}
    output_fn("Available athletes:")
    for athlete in athletes:
        output_fn(f"  {athlete['athlete_id']}: {athlete['athlete_name']}")

    while True:
        selection = input_fn("Enter athlete_id for this capture (or Q to quit): ").strip()
        if selection.lower() == "q":
            return None
        try:
            athlete_id = int(selection)
        except ValueError:
            output_fn("Enter a numeric athlete_id from the list.")
            continue
        if athlete_id in by_id:
            return by_id[athlete_id]
        output_fn("That athlete_id is not in the list. Choose one shown above.")


def main():

    athlete = _select_athlete()
    if athlete is None:
        return
    athlete_id = athlete["athlete_id"]

    sample_interval = _measurement_sample_interval()

    # --------------------------------
    # CAMERA INITIALIZATION
    # --------------------------------

    reader = VideoReader(source=0)

    window_name = "AI Biomechanical Digital Twin"

    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

    cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    # --------------------------------
    # INITIALIZE POSE ESTIMATOR
    # --------------------------------

    estimator = PoseEstimator()

    # --------------------------------
    # INITIALIZE COUNTERS
    # --------------------------------

    counters = {
        "left": BicepCurlCounter(
            flexion_threshold=75, extension_threshold=135, stable_frames=4
        ),
        "right": BicepCurlCounter(
            flexion_threshold=75, extension_threshold=135, stable_frames=4
        ),
    }

    rom_trackers = {"left": RangeOfMotionTracker(), "right": RangeOfMotionTracker()}
    capture_logger = CaptureLogger(
        measurement_sample_interval_seconds=sample_interval
    )

    selected_side = None
    session_started = False

    previous_time = time.time()

    print("------------------------------------")
    print("AI BIOMECHANICAL DIGITAL TWIN")
    print("BICEP CURL ANALYSIS")
    print("------------------------------------")
    print("L = Select LEFT arm")
    print("R = Select RIGHT arm")
    print("S = Start session")
    print("C = Reset counter")
    print("Q = Exit")
    print("------------------------------------")

    try:

        while True:

            # Initialize ROM status safely

            rom_status = {"latest_rom": 0.0, "average_rom": 0.0, "total_repetitions": 0}

            if selected_side in rom_trackers:

                rom_status = rom_trackers[selected_side].get_status()

            # READ CAMERA

            frame = reader.read_frame()

            if frame is None:
                print("ERROR: Camera frame unavailable.")
                break

            # --------------------------------
            # POSE DETECTION
            # --------------------------------

            frame, results = estimator.detect_pose(frame)
            pose_completed_monotonic = time.monotonic()
            pose_completed_at_utc = datetime.now(timezone.utc)

            # --------------------------------
            # FPS CALCULATION
            # --------------------------------

            current_time = time.time()

            fps = 1 / max(current_time - previous_time, 1e-6)

            previous_time = current_time

            display_text(frame, f"FPS: {int(fps)}", (30, 45), (0, 255, 0))

            # --------------------------------
            # BIOMECHANICAL ANALYSIS
            # --------------------------------

            left_elbow = None
            right_elbow = None
            left_shoulder = None
            right_shoulder = None

            if results.pose_landmarks:

                landmarks = results.pose_landmarks.landmark

                left_elbow = calculate_elbow_angle(landmarks, "left", frame.shape)

                right_elbow = calculate_elbow_angle(landmarks, "right", frame.shape)

                left_shoulder = calculate_shoulder_angle(landmarks, "left", frame.shape)

                right_shoulder = calculate_shoulder_angle(
                    landmarks, "right", frame.shape
                )

                # --------------------------------
                # UPDATE SELECTED ARM ONLY
                # --------------------------------

                if session_started and selected_side:

                    active_status = counters[selected_side].get_status()

                    if selected_side == "left":
                        active_angle = left_elbow
                    else:
                        active_angle = right_elbow

                    if active_angle is not None:
                        world_landmarks = getattr(results, "pose_world_landmarks", None)
                        if world_landmarks is not None:
                            world_landmarks = world_landmarks.landmark
                        active_angle_3d = calculate_elbow_angle_3d(
                            world_landmarks, selected_side
                        )

                        active_status = counters[selected_side].update(active_angle)

                        rom_status = rom_trackers[selected_side].update(
                            active_angle,
                            active_status["repetitions"],
                            active_status["armed"],
                            timestamp=datetime.now(),
                            movement_phase=active_status["phase"],
                        )

                        completed_rep = rom_trackers[selected_side].take_completed_rep()
                        if completed_rep is not None:
                            active_shoulder = (
                                left_shoulder if selected_side == "left" else right_shoulder
                            )
                            try:
                                repetition_id, measurement_id = capture_logger.record_repetition(
                                    completed_rep,
                                    elbow_angle=active_angle,
                                    shoulder_angle=active_shoulder,
                                    movement_phase=active_status["phase"],
                                )
                                print(
                                    f"Saved repetition {capture_logger.rep_number} "
                                    f"(record {repetition_id}, measurement {measurement_id})."
                                )
                            except Exception as error:
                                raise RuntimeError(
                                    "Could not save the completed repetition to MySQL "
                                    f"({type(error).__name__})."
                                ) from error

                        active_shoulder = (
                            left_shoulder if selected_side == "left" else right_shoulder
                        )
                        try:
                            capture_logger.record_measurement_sample(
                                elbow_angle=active_angle,
                                shoulder_angle=active_shoulder,
                                movement_phase=active_status["phase"],
                                recorded_at=pose_completed_at_utc.astimezone().replace(tzinfo=None),
                                monotonic_at=pose_completed_monotonic,
                                host_wall_utc=pose_completed_at_utc,
                                elbow_angle_3d=active_angle_3d,
                                frame_retrieved_at_utc=reader.last_frame_retrieved_at_utc,
                                frame_retrieved_monotonic_seconds=reader.last_frame_retrieved_monotonic_seconds,
                                pose_completed_at_utc=pose_completed_at_utc,
                                pose_completed_monotonic_seconds=pose_completed_monotonic,
                                camera_source_position_ms=reader.last_source_position_ms,
                                world_landmark_min_visibility=0.5,
                            )
                        except Exception as error:
                            raise RuntimeError(
                                "Could not save a camera measurement sample to MySQL "
                                f"({type(error).__name__})."
                            ) from error

                else:

                    active_status = {
                        "repetitions": 0,
                        "phase": "NOT STARTED",
                        "armed": False,
                    }

                # --------------------------------
                # DISPLAY ELBOW ANGLES
                # --------------------------------

                if left_elbow is not None:

                    display_text(
                        frame,
                        f"Left Elbow: {left_elbow:.1f} deg",
                        (30, 105),
                        (255, 255, 0),
                    )

                if right_elbow is not None:

                    display_text(
                        frame,
                        f"Right Elbow: {right_elbow:.1f} deg",
                        (30, 150),
                        (255, 255, 0),
                    )

                # --------------------------------
                # DISPLAY SHOULDER ANGLES
                # --------------------------------

                if left_shoulder is not None:

                    display_text(
                        frame,
                        f"Left Shoulder: {left_shoulder:.1f} deg",
                        (30, 195),
                        (0, 255, 255),
                    )

                if right_shoulder is not None:

                    display_text(
                        frame,
                        f"Right Shoulder: {right_shoulder:.1f} deg",
                        (30, 240),
                        (0, 255, 255),
                    )

                # --------------------------------
                # DISPLAY SELECTED ARM
                # --------------------------------

                if selected_side:

                    display_text(
                        frame,
                        f"Selected Arm: {selected_side.upper()}",
                        (30, 310),
                        (255, 255, 255),
                        0.9,
                    )

                    display_text(
                        frame,
                        f"Repetitions: {active_status['repetitions']}",
                        (30, 365),
                        (0, 255, 0),
                        1.0,
                    )

                    display_text(
                        frame,
                        f"Phase: {active_status['phase']}",
                        (30, 420),
                        (255, 255, 0),
                    )

                    display_text(
                        frame,
                        f"Latest ROM: {rom_status['latest_rom']:.1f} deg",
                        (30, 450),
                        (0, 255, 255),
                    )

                    display_text(
                        frame,
                        f"Average ROM: {rom_status['average_rom']:.1f} deg",
                        (30, 490),
                        (0, 255, 255),
                    )

                    if not active_status["armed"] and session_started:

                        display_text(
                            frame, "Extend arm to start", (30, 530), (0, 165, 255)
                        )

                else:

                    display_text(
                        frame, "SELECT ARM: PRESS L OR R", (30, 310), (0, 165, 255)
                    )

                if not session_started:

                    display_text(frame, "PRESS S TO START", (30, 525), (0, 255, 0))

                else:

                    display_text(frame, "SESSION ACTIVE", (30, 525), (0, 255, 0))

                display_text(frame, "POSE DETECTED", (30, 580), (0, 255, 0))

            else:

                display_text(frame, "NO POSE DETECTED", (30, 105), (0, 0, 255))

            # --------------------------------
            # PROJECT INFORMATION
            # --------------------------------

            display_text(frame, "EXERCISE: BICEP CURL", (30, 630), (255, 255, 255))

            display_text(
                frame,
                "L: LEFT | R: RIGHT | S: START | C: RESET | Q: EXIT",
                (30, 680),
                (200, 200, 200),
                0.6,
            )

            # --------------------------------
            # DISPLAY CAMERA
            # --------------------------------

            cv2.imshow(window_name, frame)

            # --------------------------------
            # KEYBOARD CONTROLS
            # --------------------------------

            key = cv2.waitKey(1) & 0xFF

            if key == ord("l"):

                if capture_logger.session_id is not None:
                    capture_logger.finish()
                selected_side = "left"
                session_started = False

                print("Left arm selected. Press S to start.")

            elif key == ord("r"):

                if capture_logger.session_id is not None:
                    capture_logger.finish()
                selected_side = "right"
                session_started = False

                print("Right arm selected. Press S to start.")

            elif key == ord("s"):

                if selected_side:

                    counters[selected_side].reset()
                    rom_trackers[selected_side].reset()
                    if not session_started:
                        try:
                            capture_logger.start("Bicep Curl", selected_side, athlete_id)
                        except Exception as error:
                            print(
                                "Could not start database capture "
                                f"({type(error).__name__})."
                            )
                        else:
                            session_started = True
                            print(
                                selected_side.upper(),
                                "session started for athlete",
                                athlete_id,
                                "; session ID:",
                                capture_logger.session_id,
                            )
                            if capture_logger._artifact_store is not None:
                                print(
                                    "Camera synchronization sidecar:",
                                    capture_logger._artifact_store.session_dir,
                                )
                            elif capture_logger.artifact_error:
                                print(
                                    "Camera/IMU sidecar unavailable; camera MySQL capture continues "
                                    f"({capture_logger.artifact_error})."
                                )
                    else:
                        print(selected_side.upper(), "counter reset; capture session continues.")

                else:

                    print("Select an arm first using L or R.")

            elif key == ord("c"):

                if selected_side:

                    counters[selected_side].reset()
                    rom_trackers[selected_side].reset()
                    if session_started:
                        print("Selected counter and ROM reset; capture session continues.")
                    else:
                        print("Counter and ROM reset. Press S to start a capture session.")

                else:

                    print("Select an arm first.")

            elif key == ord("q"):

                break

    finally:

        reader.release()
        estimator.close()
        cv2.destroyAllWindows()

        if capture_logger.session_id is not None:
            try:
                capture_logger.finish()
                print("Workout session closed in MySQL.")
            except Exception as error:
                print(f"Could not close the MySQL session ({type(error).__name__}).")

        print("------------------------------------")
        print("BICEP CURL ANALYSIS STOPPED")

        print("Left repetitions:", counters["left"].rep_count)

        print("Right repetitions:", counters["right"].rep_count)

        print("------------------------------------")


if __name__ == "__main__":

    main()
