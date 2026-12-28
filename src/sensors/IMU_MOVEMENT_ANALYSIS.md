# Stage 5: IMU movement analysis

`ImuMovementAnalyzer` is a reusable Python state machine that consumes valid
Stage 4 configured-axis results. It detects `REST`, `FLEXION`, and `EXTENSION`,
counts complete cycles, and emits one repetition summary when the arm returns
through the extension threshold. It is independent of Streamlit, MySQL, serial
I/O, firmware, and the MediaPipe repetition counter.

All reported angles and repetitions are **preliminary sensor-derived
measurements**, not clinically validated anatomical measurements.

## Input contract and direction

The analyzer consumes the mapping returned by
`NeutralPoseReference.analyze()`. It accepts an angle only when `valid` and
`angle_valid` are true, `status` is
`preliminary_configured_axis_estimate`, `angle_kind` is
`unvalidated_configured_hinge_axis_rotation`, and
`anatomical_angle_validated` is false. A sensor-only Stage 4 result has no
angle and cannot drive phases or repetitions.

Stage 4's positive sign follows the configured hinge-axis convention; it does
not intrinsically mean flexion. Configure `flexion_sign=+1` or `-1` only after
checking the axis and movement direction with the physically aligned sensors.
The analyzer multiplies Stage 4 signed angle by this sign, so positive
normalized values are the configured flexion direction. No direction is
guessed.

Stage 4 provides a neutral-relative signed twist angle `theta` (degrees). The
movement analyzer unwraps adjacent samples using the shortest angular
difference:

```text
delta = ((theta_new - theta_previous + 180) mod 360) - 180
theta_unwrapped_new = theta_unwrapped_previous + delta
movement_angle = flexion_sign * theta_unwrapped
angular_velocity = (movement_angle_new - movement_angle_previous) / dt
```

The unwrap is for continuity around ±180°, not an orientation correction. Every
input sample must have a strictly increasing `elapsed_ms_extended` timestamp,
acceptable `pair_skew_ms`, and a gap within the configured maximum. Missing,
invalid, stale, unsynchronized, or delayed samples abort the in-progress
candidate; they cannot be bridged to produce a repetition.

## Configuration and usage

The thresholds below are software defaults for initial experiments, not
validated exercise standards. Tune them against physical data and document the
chosen values for the particular alignment, athlete, sampling rate, and
exercise protocol.

```python
from src.sensors.imu_articulation import NeutralPoseReference
from src.sensors.imu_movement_analysis import ImuMovementAnalyzer

# `reference` must have explicit sensor-to-segment alignment, hinge axis, and
# a captured neutral pose before it can produce an angle.
movement = ImuMovementAnalyzer(
    flexion_sign=1,                 # set only after physical sign verification
    flexion_start_degrees=20.0,
    extension_return_degrees=15.0,
    minimum_peak_degrees=60.0,
    minimum_velocity_dps=5.0,
    debounce_samples=2,
    max_pair_skew_ms=50.0,
    max_sample_gap_ms=250,
    session_id=current_session_id,
)

for orientation_result in synchronized_orientation_results:
    angle_result = reference.analyze(orientation_result)
    event = movement.update(angle_result)
    if event["completed_repetition"] is not None:
        print(event["completed_repetition"])

# At the start of another workout, use a fresh count and session context.
movement.reset(session_id=next_session_id)
```

The Stage 7 workout pipeline can initialize the counter from the highest IMU
repetition number already stored for a resumed session, preventing a restart
from reusing a persisted repetition key.

The first rising crossing of `flexion_start_degrees` must be sustained for
`debounce_samples` while angular velocity exceeds `minimum_velocity_dps` to
enter FLEXION. A sustained negative velocity transitions to EXTENSION. A rep
is counted only after the signal reaches `minimum_peak_degrees`, enters
EXTENSION, and remains at or below `extension_return_degrees` for the debounce
count. A candidate that returns without reaching the minimum peak is discarded.
The return threshold is below the start threshold to provide hysteresis.

## Outputs

Each `update()` result contains validity/status, normalized `angle_degrees`,
current phase, cumulative repetition count, session ID, and an optional
`completed_repetition`. A completed summary contains:

- Minimum and maximum observed normalized angle, peak angle, and ROM
  (`maximum - minimum`) in degrees.
- Start, peak, and end elapsed sensor times in milliseconds.
- Concentric duration (candidate start to peak), eccentric duration (peak to
  completed return), and total repetition duration in seconds.
- Mean angular speed for each phase and for the complete rep in degrees/second,
  computed as ROM divided by that phase's duration where duration is positive.
- Sequence number and session ID, so consumers can keep summaries scoped to a
  workout.

The summary uses the sampled extrema; it does not interpolate unsampled peaks.
The repetition start timestamp is the latest REST sample at or below the return
threshold immediately before the sustained flexion crossing; the crossing time
is not interpolated. Consequently, durations have approximately one sample of
onset quantization. Movement speed is a mean ROM/time value, not instantaneous
joint velocity.

## Limitations and validation

The analyzer cannot make an unaligned sensor angle anatomical. Sensor-to-
segment transforms, hinge axis, and flexion sign must first be physically
determined as described in `IMU_ARTICULATION.md`. The six-axis MPU-6500 has no
magnetometer; yaw drift, acceleration during motion, mounting/strap movement,
sensor synchronization, gyro bias, and axis cross-talk can affect the Stage 4
angle. The Stage 5 state machine has only synthetic validation at this stage.

Before using results as anatomical elbow measurements, validate both sensor
mounts and hinge direction against a physical angle reference over repeated
flexion/extension trials, including neutral and end-range positions. Thresholds
must also be tuned and checked for missed and duplicate counts under real
sampling jitter and representative movement speeds. No Stage 5 result changes
raw MySQL readings, schema, firmware packets, camera behavior, or the existing
MediaPipe repetition counter.
