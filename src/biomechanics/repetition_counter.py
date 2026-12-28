
"""
AI Biomechanical Digital Twin
Reliable Bicep Curl Counter

Uses a state machine and consecutive-frame
validation to prevent duplicate repetitions.
"""


class BicepCurlCounter:

    def __init__(
        self,
        flexion_threshold=75,
        extension_threshold=135,
        stable_frames=4
    ):

        self.flexion_threshold = flexion_threshold
        self.extension_threshold = extension_threshold
        self.stable_frames = stable_frames

        self.rep_count = 0
        self.phase = "WAITING"

        self.top_frames = 0
        self.extension_frames = 0

        self.reached_top = False
        self.armed = False

    def update(self, elbow_angle):

        if elbow_angle is None:
            return self.get_status()

        # --------------------------------
        # WAIT FOR INITIAL EXTENSION
        # --------------------------------

        if not self.armed:

            if elbow_angle >= self.extension_threshold:

                self.extension_frames += 1

                if self.extension_frames >= self.stable_frames:

                    self.armed = True
                    self.phase = "EXTENDED"
                    self.extension_frames = 0

            else:

                self.extension_frames = 0
                self.phase = "WAITING"

            return self.get_status()

        # --------------------------------
        # DETECT TOP CURL POSITION
        # --------------------------------

        if not self.reached_top:

            if elbow_angle <= self.flexion_threshold:

                self.top_frames += 1

                if self.top_frames >= self.stable_frames:

                    self.reached_top = True
                    self.phase = "TOP"

            else:

                self.top_frames = 0

                if elbow_angle >= self.extension_threshold:
                    self.phase = "EXTENDED"
                else:
                    self.phase = "CURLING_UP"

        # --------------------------------
        # RETURNING TO EXTENDED POSITION
        # --------------------------------

        else:

            if elbow_angle >= self.extension_threshold:

                self.extension_frames += 1

                self.phase = "RETURNING_DOWN"

                if self.extension_frames >= self.stable_frames:

                    # Count exactly once
                    self.rep_count += 1

                    self.reached_top = False
                    self.top_frames = 0
                    self.extension_frames = 0

                    self.phase = "EXTENDED"

            else:

                self.extension_frames = 0
                self.phase = "RETURNING_DOWN"

        return self.get_status()

    def get_status(self):

        return {
            "repetitions": self.rep_count,
            "phase": self.phase,
            "armed": self.armed,
            "reached_top": self.reached_top
        }

    def reset(self):

        self.rep_count = 0
        self.phase = "WAITING"

        self.top_frames = 0
        self.extension_frames = 0

        self.reached_top = False
        self.armed = False
