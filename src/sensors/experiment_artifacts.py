"""Append-only JSON artifacts for experimental camera/IMU sessions.

These files complement the existing database schema. Raw MySQL rows and SQL
files are never modified by this module.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def default_artifact_root():
    return Path(__file__).resolve().parents[2] / "data" / "processed" / "camera_imu"


def _json_value(value):
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"unsupported JSON value: {type(value).__name__}")


class SessionArtifactStore:
    """Store camera, raw IMU, calibrated IMU and quality metadata per session."""

    STREAMS = {
        "camera": "camera_samples.jsonl",
        "imu": "imu_samples.jsonl",
        "angles": "imu_angles.jsonl",
    }

    def __init__(self, session_id, athlete_id, selected_arm, *, root=None):
        for name, value in (("session_id", session_id), ("athlete_id", athlete_id)):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if selected_arm not in ("left", "right"):
            raise ValueError("selected_arm must be left or right")
        self.session_id = session_id
        self.athlete_id = athlete_id
        self.selected_arm = selected_arm
        self.root = Path(root) if root is not None else default_artifact_root()
        self.session_dir = self.root / f"session-{session_id}"
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.context_path = self.session_dir / "session.json"
        self._ensure_context()

    @classmethod
    def session_directory(cls, session_id, *, root=None):
        base = Path(root) if root is not None else default_artifact_root()
        return base / f"session-{session_id}"

    def _ensure_context(self):
        expected = {
            "session_id": self.session_id,
            "athlete_id": self.athlete_id,
            "selected_arm": self.selected_arm,
        }
        if self.context_path.exists():
            existing = json.loads(self.context_path.read_text(encoding="utf-8"))
            if any(existing.get(key) != value for key, value in expected.items()):
                raise ValueError("experiment artifact directory belongs to a different session owner or arm")
            return
        self.write_json("session.json", {
            **expected,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "artifact_format_version": 1,
        })

    def append(self, stream, record):
        if stream not in self.STREAMS:
            raise ValueError("unknown experiment artifact stream")
        payload = {
            "athlete_id": self.athlete_id,
            "session_id": self.session_id,
            "selected_arm": self.selected_arm,
            **record,
        }
        line = json.dumps(payload, default=_json_value, allow_nan=False, separators=(",", ":"))
        with (self.session_dir / self.STREAMS[stream]).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def write_json(self, filename, record):
        if Path(filename).name != filename:
            raise ValueError("artifact filename must not contain a path")
        target = self.session_dir / filename
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(
            json.dumps(record, default=_json_value, allow_nan=False, indent=2),
            encoding="utf-8",
        )
        temporary.replace(target)

    def write_camera_sample(
        self,
        *,
        recorded_at,
        host_wall_utc,
        host_monotonic_seconds,
        elbow_angle_included_degrees,
        shoulder_angle_degrees,
        movement_phase,
        elbow_angle_3d_degrees=None,
        frame_retrieved_at_utc=None,
        frame_retrieved_monotonic_seconds=None,
        pose_completed_at_utc=None,
        pose_completed_monotonic_seconds=None,
        camera_source_position_ms=None,
        world_landmark_min_visibility=None,
    ):
        record = {
            "recorded_at": recorded_at,
            "host_wall_utc": host_wall_utc,
            "host_monotonic_seconds": host_monotonic_seconds,
            "elbow_angle_included_degrees": elbow_angle_included_degrees,
            "shoulder_angle_degrees": shoulder_angle_degrees,
            "movement_phase": movement_phase,
            "angle_convention": "2d_image_space_included_angle_degrees",
            "elbow_angle_world_3d_included_degrees": elbow_angle_3d_degrees,
            "world_3d_angle_convention": (
                "mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees"
            ),
            "world_coordinate_units": "meters",
            "world_coordinate_origin": "center_between_hips",
            "frame_retrieved_at_utc": frame_retrieved_at_utc,
            "frame_retrieved_monotonic_seconds": frame_retrieved_monotonic_seconds,
            "pose_completed_at_utc": pose_completed_at_utc,
            "pose_completed_monotonic_seconds": pose_completed_monotonic_seconds,
            "camera_source_position_ms": camera_source_position_ms,
            "world_landmark_min_visibility": world_landmark_min_visibility,
            "recorded_at_semantics": "database_and_artifact_logging_time_after_pose_processing",
        }
        self.append("camera", record)


def read_jsonl(path):
    """Read JSONL while ignoring only a final, incomplete line after a crash."""
    target = Path(path)
    if not target.exists():
        return []
    rows = []
    lines = target.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            if index == len(lines) - 1:
                break
            raise
        if isinstance(row, dict):
            rows.append(row)
    return rows
