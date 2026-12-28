"""Tests for per-sensor receiver-side sequence accounting."""

import unittest

from src.sensors.sequence_tracking import SequenceTracker


def sample(position, sequence=None, elapsed_ms=0):
    packet = {
        "type": "sample",
        "sensor_position": position,
        "elapsed_ms": elapsed_ms,
    }
    if sequence is not None:
        packet["sequence"] = sequence
    return packet


class SequenceTrackerTests(unittest.TestCase):
    def test_normal_sequences_are_tracked_separately_per_sensor(self):
        tracker = SequenceTracker()
        self.assertEqual(tracker.observe(sample("bicep", 0, 0)), "first")
        self.assertEqual(tracker.observe(sample("forearm", 0, 0)), "first")
        self.assertEqual(tracker.observe(sample("bicep", 1, 10)), "in_order")
        self.assertEqual(tracker.observe(sample("forearm", 1, 10)), "in_order")
        summary = tracker.summary()
        self.assertEqual(summary["bicep"]["total_received_samples"], 2)
        self.assertEqual(summary["forearm"]["total_received_samples"], 2)
        self.assertEqual(summary["bicep"]["missing_sequence_numbers"], 0)

    def test_missing_sequence_numbers_are_counted(self):
        tracker = SequenceTracker()
        tracker.observe(sample("bicep", 10, 100))
        tracker.observe(sample("bicep", 11, 110))
        self.assertEqual(tracker.observe(sample("bicep", 15, 150)), "gap")
        stats = tracker.summary()["bicep"]
        self.assertEqual(stats["missing_sequence_numbers"], 3)
        self.assertEqual(stats["total_received_samples"], 3)

    def test_duplicates_and_out_of_order_packets_are_counted_without_moving_baseline(self):
        tracker = SequenceTracker()
        tracker.observe(sample("forearm", 20, 200))
        tracker.observe(sample("forearm", 21, 210))
        self.assertEqual(tracker.observe(sample("forearm", 21, 210)), "duplicate")
        self.assertEqual(tracker.observe(sample("forearm", 19, 190)), "out_of_order")
        self.assertEqual(tracker.observe(sample("forearm", 22, 220)), "in_order")
        stats = tracker.summary()["forearm"]
        self.assertEqual(stats["duplicate_packets"], 1)
        self.assertEqual(stats["out_of_order_packets"], 1)
        self.assertEqual(stats["missing_sequence_numbers"], 0)
        self.assertEqual(stats["total_received_samples"], 5)

    def test_legacy_packets_are_counted_and_break_sequence_continuity(self):
        tracker = SequenceTracker()
        tracker.observe(sample("bicep", 5, 50))
        self.assertEqual(tracker.observe(sample("bicep", elapsed_ms=60)), "legacy_unsequenced")
        self.assertEqual(tracker.observe(sample("bicep", 20, 70)), "first")
        stats = tracker.summary()["bicep"]
        self.assertEqual(stats["total_received_samples"], 3)
        self.assertEqual(stats["legacy_unsequenced_samples"], 1)
        self.assertEqual(stats["missing_sequence_numbers"], 0)

    def test_elapsed_clock_reset_identifies_esp32_restart(self):
        tracker = SequenceTracker()
        tracker.observe(sample("bicep", 100, 1000))
        tracker.observe(sample("bicep", 101, 1010))
        self.assertEqual(tracker.observe(sample("bicep", 0, 0)), "sequence_reset")
        self.assertEqual(tracker.observe(sample("bicep", 1, 10)), "in_order")
        stats = tracker.summary()["bicep"]
        self.assertEqual(stats["sequence_resets"], 1)
        self.assertEqual(stats["missing_sequence_numbers"], 0)

    def test_reset_is_detected_even_when_initial_post_restart_packets_were_missed(self):
        tracker = SequenceTracker()
        tracker.observe(sample("forearm", 5000, 50000))
        self.assertEqual(tracker.observe(sample("forearm", 1500, 15000)), "sequence_reset")
        self.assertEqual(tracker.summary()["forearm"]["sequence_resets"], 1)

    def test_uint32_sequence_rollover_is_not_reported_as_restart_or_loss(self):
        tracker = SequenceTracker()
        tracker.observe(sample("forearm", (1 << 32) - 2, 100))
        tracker.observe(sample("forearm", (1 << 32) - 1, 110))
        self.assertEqual(tracker.observe(sample("forearm", 0, 120)), "in_order")
        self.assertEqual(tracker.observe(sample("forearm", 1, 130)), "in_order")
        stats = tracker.summary()["forearm"]
        self.assertEqual(stats["sequence_resets"], 0)
        self.assertEqual(stats["missing_sequence_numbers"], 0)


if __name__ == "__main__":
    unittest.main()
