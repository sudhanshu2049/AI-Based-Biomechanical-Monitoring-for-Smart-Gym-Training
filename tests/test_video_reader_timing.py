import unittest
from unittest.mock import patch

from src.vision.video_reader import VideoReader


class FakeCapture:
    def isOpened(self):
        return True

    def read(self):
        return True, "frame"

    def get(self, property_id):
        return 1234.5


class VideoReaderTimingTests(unittest.TestCase):
    def test_frame_read_time_is_labeled_as_retrieval_not_exposure(self):
        reader = VideoReader.__new__(VideoReader)
        reader.cap = FakeCapture()
        reader.source = 0
        with patch("src.vision.video_reader.time.monotonic", return_value=55.25), \
             patch("src.vision.video_reader.datetime") as clock:
            clock.now.return_value = "utc-retrieval"
            self.assertEqual(reader.read_frame(), "frame")
        self.assertEqual(reader.last_frame_retrieved_monotonic_seconds, 55.25)
        self.assertEqual(reader.last_frame_retrieved_at_utc, "utc-retrieval")
        self.assertIsNone(reader.last_source_position_ms)

    def test_file_position_is_kept_separate_when_available(self):
        reader = VideoReader.__new__(VideoReader)
        reader.cap = FakeCapture()
        reader.source = "sample.mp4"
        with patch("src.vision.video_reader.time.monotonic", return_value=55.25), \
             patch("src.vision.video_reader.datetime") as clock:
            clock.now.return_value = "utc-retrieval"
            reader.read_frame()
        self.assertEqual(reader.last_source_position_ms, 1234.5)


if __name__ == "__main__":
    unittest.main()
