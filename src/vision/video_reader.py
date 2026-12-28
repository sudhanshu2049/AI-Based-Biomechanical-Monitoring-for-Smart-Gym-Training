
"""
AI Biomechanical Digital Twin
High-Quality Video Reader

Supports:
- Laptop webcam
- HD camera capture
- Recorded video
- Camera metadata
"""

import cv2
import time
from datetime import datetime, timezone


class VideoReader:

    def __init__(
        self,
        source=0,
        width=1280,
        height=720,
        backend=None
    ):

        self.source = source
        self.cap = None
        self.last_frame_retrieved_monotonic_seconds = None
        self.last_frame_retrieved_at_utc = None
        self.last_source_position_ms = None

        # Initialize camera or video
        if isinstance(source, int):

            if backend is None:
                backend = cv2.CAP_DSHOW if hasattr(
                    cv2, "CAP_DSHOW"
                ) else cv2.CAP_ANY

            self.cap = cv2.VideoCapture(source, backend)

        else:
            self.cap = cv2.VideoCapture(source)

        if not self.cap.isOpened():
            raise RuntimeError(
                f"Cannot open video source: {source}"
            )

        # Configure webcam
        if isinstance(source, int):

            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            self.cap.set(cv2.CAP_PROP_FPS, 30)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        # Read actual properties
        self.width = int(
            self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)
        )

        self.height = int(
            self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
        )

        self.fps = self.cap.get(cv2.CAP_PROP_FPS)

        self.total_frames = int(
            self.cap.get(cv2.CAP_PROP_FRAME_COUNT)
        )

        print("--------------------------------")
        print("VIDEO READER INITIALIZED")
        print("Resolution:", self.width, "x", self.height)
        print("FPS:", self.fps)
        print("--------------------------------")

    def read_frame(self):

        if self.cap is None or not self.cap.isOpened():
            return None

        success, frame = self.cap.read()

        # OpenCV does not expose a portable webcam exposure timestamp. Record
        # when read() returned, and keep it distinct from pose completion.
        self.last_frame_retrieved_monotonic_seconds = time.monotonic()
        self.last_frame_retrieved_at_utc = datetime.now(timezone.utc)
        source_position_ms = self.cap.get(cv2.CAP_PROP_POS_MSEC)
        self.last_source_position_ms = (
            float(source_position_ms)
            if not isinstance(self.source, int)
            and source_position_ms is not None
            and source_position_ms >= 0
            else None
        )

        if not success or frame is None:
            return None

        return frame

    def is_opened(self):

        return (
            self.cap is not None
            and self.cap.isOpened()
        )

    def get_metadata(self):

        return {
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "total_frames": self.total_frames
        }

    def release(self):

        if self.cap is not None:
            if self.cap.isOpened():
                self.cap.release()

            self.cap = None
