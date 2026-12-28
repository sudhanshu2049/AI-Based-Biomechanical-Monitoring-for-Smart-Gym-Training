"""Per-sensor receiver-side analysis of ESP32 sample sequence numbers."""

UINT32_MODULUS = 1 << 32
UINT32_MAX = UINT32_MODULUS - 1
HALF_UINT32_RANGE = UINT32_MODULUS >> 1
RESTART_SEQUENCE_WINDOW = 1024
RESET_BACKSTEP_THRESHOLD = 16


def _empty_stats():
    return {
        "total_received_samples": 0,
        "sequenced_samples": 0,
        "legacy_unsequenced_samples": 0,
        "missing_sequence_numbers": 0,
        "duplicate_packets": 0,
        "out_of_order_packets": 0,
        "sequence_resets": 0,
    }


class SequenceTracker:
    """Track sequence continuity independently for bicep and forearm.

    Sequence numbers are uint32 and wrap modulo 2**32. A simultaneous
    ``elapsed_ms`` rollback (outside its own uint32 rollover window) marks an
    ESP32 restart/reset. Legacy packets clear the current sequence baseline so
    the tracker does not invent gaps across unnumbered data.
    """

    def __init__(self):
        self._stats = {position: _empty_stats() for position in ("bicep", "forearm")}
        self._last_sequence = {position: None for position in self._stats}
        self._last_elapsed_ms = {position: None for position in self._stats}

    @staticmethod
    def _is_elapsed_rollover(previous, current):
        return previous > 0xF0000000 and current < 0x0FFFFFFF

    def observe(self, packet):
        """Record one validated sample packet and return its continuity status."""
        if not isinstance(packet, dict) or packet.get("type") != "sample":
            raise ValueError("sequence tracking requires a parsed sample packet")
        position = packet.get("sensor_position")
        if position not in self._stats:
            raise ValueError("sensor_position must be bicep or forearm")
        elapsed_ms = packet.get("elapsed_ms")
        if isinstance(elapsed_ms, bool) or not isinstance(elapsed_ms, int) or not 0 <= elapsed_ms <= UINT32_MAX:
            raise ValueError("elapsed_ms must be an unsigned 32-bit integer")

        stats = self._stats[position]
        stats["total_received_samples"] += 1
        sequence = packet.get("sequence")
        if sequence is None:
            stats["legacy_unsequenced_samples"] += 1
            self._last_sequence[position] = None
            self._last_elapsed_ms[position] = elapsed_ms
            return "legacy_unsequenced"
        if isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= UINT32_MAX:
            raise ValueError("sequence must be an unsigned 32-bit integer")

        stats["sequenced_samples"] += 1
        previous_sequence = self._last_sequence[position]
        previous_elapsed = self._last_elapsed_ms[position]
        if previous_sequence is None:
            self._last_sequence[position] = sequence
            self._last_elapsed_ms[position] = elapsed_ms
            return "first"

        elapsed_reset = (
            previous_elapsed is not None
            and elapsed_ms < previous_elapsed
            and not self._is_elapsed_rollover(previous_elapsed, elapsed_ms)
        )
        sequence_restarted = (
            sequence == 0
            or (
                previous_sequence > RESTART_SEQUENCE_WINDOW
                and sequence <= RESTART_SEQUENCE_WINDOW
            )
            or (
                sequence < previous_sequence
                and previous_sequence - sequence > RESET_BACKSTEP_THRESHOLD
            )
        )
        if elapsed_reset and sequence_restarted:
            stats["sequence_resets"] += 1
            self._last_sequence[position] = sequence
            self._last_elapsed_ms[position] = elapsed_ms
            return "sequence_reset"

        delta = (sequence - previous_sequence) % UINT32_MODULUS
        if delta == 0:
            stats["duplicate_packets"] += 1
            return "duplicate"
        if delta >= HALF_UINT32_RANGE:
            stats["out_of_order_packets"] += 1
            return "out_of_order"

        if delta > 1:
            stats["missing_sequence_numbers"] += delta - 1
            status = "gap"
        else:
            status = "in_order"
        self._last_sequence[position] = sequence
        self._last_elapsed_ms[position] = elapsed_ms
        return status

    def summary(self):
        """Return detached cumulative receiver statistics for each sensor."""
        return {position: dict(stats) for position, stats in self._stats.items()}
