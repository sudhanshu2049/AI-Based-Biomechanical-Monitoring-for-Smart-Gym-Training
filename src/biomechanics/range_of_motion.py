
"""

from datetime import datetime
AI Biomechanical Digital Twin
Range of Motion Analysis

Exercise: Bicep Curl

Calculates elbow ROM for every
completed repetition.
"""


class RangeOfMotionTracker:

    def __init__(self):

        self.min_angle = None
        self.max_angle = None

        self.last_rep_count = 0

        self.rom_history = []
        self.rep_started_at = None
        self.completed_rep = None

    def update(self, elbow_angle, rep_count, armed, timestamp=None, movement_phase=None):

        self.completed_rep = None
        timestamp = timestamp or datetime.now()

        if elbow_angle is None:
            return self.get_status()

        # Synchronize with repetition counter resets
        if rep_count < self.last_rep_count:
            self.last_rep_count = rep_count
            self.min_angle = None
            self.max_angle = None
            self.rep_started_at = None

        if not armed:
            return self.get_status()

        # Track minimum and maximum elbow angles. Duration starts at the first
        # active movement phase, not when the counter first arms in extension.
        if self.min_angle is None:

            self.min_angle = elbow_angle
            self.max_angle = elbow_angle

        else:

            self.min_angle = min(
                self.min_angle,
                elbow_angle
            )

            self.max_angle = max(
                self.max_angle,
                elbow_angle
            )

        if (
            self.rep_started_at is None
            and movement_phase in {"CURLING_UP", "TOP", "RETURNING_DOWN"}
        ):
            self.rep_started_at = timestamp

        # Detect completed repetition
        if rep_count > self.last_rep_count:

            if self.min_angle is not None:

                rom = self.max_angle - self.min_angle
                duration = None
                if self.rep_started_at is not None:
                    measured_duration = (timestamp - self.rep_started_at).total_seconds()
                    if measured_duration >= 0:
                        duration = measured_duration
                self.completed_rep = {
                    "minimum_elbow_angle": round(self.min_angle, 2),
                    "maximum_elbow_angle": round(self.max_angle, 2),
                    "rom": round(rom, 2),
                    "duration_seconds": round(duration, 3) if duration is not None else None,
                }

                # Store valid ROM measurements
                if rom > 0:
                    self.rom_history.append(round(rom, 2))

            # Reset measurements for next repetition
            self.min_angle = elbow_angle
            self.max_angle = elbow_angle
            self.rep_started_at = None

        self.last_rep_count = rep_count

        return self.get_status()

    def take_completed_rep(self):
        """Return and clear the event for the repetition just completed."""
        completed_rep = self.completed_rep
        self.completed_rep = None
        return completed_rep

    def get_status(self):

        latest_rom = (
            self.rom_history[-1]
            if self.rom_history
            else 0
        )

        average_rom = (
            sum(self.rom_history) / len(self.rom_history)
            if self.rom_history
            else 0
        )

        return {
            "latest_rom": round(latest_rom, 2),
            "average_rom": round(average_rom, 2),
            "total_repetitions": len(self.rom_history)
        }

    def reset(self):

        self.min_angle = None
        self.max_angle = None

        self.last_rep_count = 0

        self.rom_history = []
        self.rep_started_at = None
        self.completed_rep = None
