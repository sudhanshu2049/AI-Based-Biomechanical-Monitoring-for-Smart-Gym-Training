# Stage 4: sensor alignment and preliminary elbow-axis angle

This module builds a configurable mathematical path from the two MPU-6500
orientation estimates to a preliminary hinge-axis rotation. It does **not** claim
validated anatomical elbow-angle accuracy. The ESP32 emits native MPU X/Y/Z
register axes (acceleration in g, angular rate in degrees/second); neither the
firmware nor calibration profile encodes how a sensor is mounted on an arm.

## Coordinate frames and quaternion convention

All quaternions are normalized Hamilton quaternions `(w, x, y, z)` and actively
rotate vectors from the frame named after `from` to the frame named before
`from`:

- `S_b`, `S_f`: native bicep and forearm sensor frames.
- `A_b`, `A_f`: caller-defined upper-arm and forearm segment frames.
- `W`: the arbitrary reference frame used by the six-axis orientation filter.
- `q_W_from_S`: orientation estimator output mapping a sensor vector into W.
- `q_A_from_S`: configured sensor-to-segment rotation mapping sensor vectors
  into their segment axes.
- `q_W_from_A = q_W_from_S * inverse(q_A_from_S)`.

The relative segment orientation and neutral-relative spatial change are:

```text
q_A_b_from_A_f = inverse(q_W_from_A_b) * q_W_from_A_f
q_delta_A_b = q_A_b_from_A_f_current * inverse(q_A_b_from_A_f_neutral)
```

`q_delta_A_b` is a spatial rotation change expressed in the bicep segment
coordinate frame. Hamilton multiplication order is intentional; reversing it
changes the frame in which the delta is expressed.

## Configure sensor-to-segment rotations

`SensorSegmentAlignment` requires both rotations explicitly. Do not use identity
unless the sensor axes have been physically verified to match the chosen segment
axes.

```python
from src.sensors.imu_articulation import SensorSegmentAlignment

alignment = SensorSegmentAlignment(
    q_bicep_segment_from_sensor=(w_b, x_b, y_b, z_b),
    q_forearm_segment_from_sensor=(w_f, x_f, y_f, z_f),
)
```

The module normalizes and validates these quaternions. To determine them later:

1. Define and document right-handed anatomical triads for upper arm and
   forearm, including the positive direction of every axis. Use landmarks or a
   rigid alignment fixture; do not infer the triads from the firmware's X/Y/Z
   names.
2. Measure each sensor's rotation relative to its segment frame with a known
   fixture, optical reference, or repeatable multi-pose alignment procedure.
   Store the resulting sensor-to-segment transforms as `q_A_from_S`.
3. Verify the transform by placing the segment in known orientations and
   comparing the transformed sensor orientation against the reference.
4. Record strap placement and orientation. Reconfigure and recapture neutral
   whenever either sensor is remounted.

A single stationary gravity vector cannot determine rotation about gravity, so
it cannot fully calibrate sensor heading or the three-dimensional sensor-to-
segment transform.

## Configure the hinge axis and sign

`ElbowHingeAxis` requires a nonzero finite vector in **the bicep anatomical
segment frame `A_b`**. It normalizes the vector. No axis is selected by default.
`positive_rotation_sign=1` uses the right-hand rule about the supplied vector;
`-1` reverses the signed convention after a physical direction check.

```python
from src.sensors.imu_articulation import ElbowHingeAxis

# Illustrative only: this axis must be measured for the actual sensor mounts.
hinge = ElbowHingeAxis(
    axis_bicep_segment=(axis_x, axis_y, axis_z),
    positive_rotation_sign=1,
)
```

To establish the hinge axis later, collect controlled elbow-only motion while
the upper arm is stabilized, use a physical angle reference, estimate the
rotation axis in the configured bicep segment frame, then verify it through
repeated flexion and extension. Set the sign only after confirming which
right-hand direction corresponds to flexion. The code reports positive,
negative, or neutral rotation; it does not guess which sign means flexion.

## Neutral capture and output

Neutral capture requires an orientation-estimator result containing both
quaternions, `pair_skew_ms`, and monotonic `elapsed_ms_extended`:

```python
from src.sensors.imu_articulation import (
    ElbowHingeAxis,
    NeutralPoseReference,
    SensorSegmentAlignment,
)
from src.sensors.imu_orientation import RelativeOrientationEstimator

orientation = RelativeOrientationEstimator(selected_arm="right")
alignment = SensorSegmentAlignment(
    q_bicep_segment_from_sensor=(w_b, x_b, y_b, z_b),
    q_forearm_segment_from_sensor=(w_f, x_f, y_f, z_f),
)
hinge = ElbowHingeAxis((axis_x, axis_y, axis_z), positive_rotation_sign=1)
reference = NeutralPoseReference(
    alignment=alignment,
    hinge_axis=hinge,
    max_pair_skew_ms=50,
    max_sample_gap_ms=250,
)

pair = orientation.update(packet)
if pair is not None:
    if not reference.calibrated:
        # Capture once while the athlete holds the defined neutral pose.
        reference.capture_neutral(pair)
    else:
        # Analyze subsequent synchronized results against that reference.
        estimate = reference.analyze(pair)
```

Use one orientation estimator/reference per workout and the existing
right-arm gyro calibration only for right-arm sessions. The neutral pose defines
relative angle zero; it is not assumed to be full extension. Missing samples
return no result. Unsynchronized, stale, and long-gap samples return invalid
status without angle fields. Quaternion inputs and alignment rotations are
normalized; invalid and zero quaternions are rejected.

When alignment or hinge axis is unavailable, results contain relative sensor
rotation only and omit `signed_angle_degrees`. With both configured, the
estimator projects `q_delta_A_b` onto the hinge axis by swing/twist
decomposition:

```text
v_parallel = dot(q_delta.xyz, axis_A_b) * axis_A_b
q_twist = normalize((q_delta.w, v_parallel))
angle = positive_rotation_sign * wrap_to_[-180,180](2 * atan2(dot(q_twist.xyz, axis_A_b), q_twist.w))
```

The result includes signed degrees, absolute magnitude, positive/negative/
neutral direction, off-axis swing magnitude, validity status, and
`anatomical_angle_validated=False`. A 180-degree swing perpendicular to the
hinge axis makes twist undefined and produces no angle. Compound rotations are
noncommutative: twist projection is a mathematical component, not proof that
motion occurred only at the elbow.

## Physical limitations and validation status

1. **Relative sensor rotation** is calculated from the two filtered sensor
   quaternions.
2. **Configured-axis angle** is the neutral-relative quaternion twist about a
   caller-supplied, frame-specific axis. It becomes a preliminary elbow
   flexion/extension estimate only after sensor alignment, hinge-axis, neutral
   pose, and sign assumptions are physically established.
3. **Validated anatomical elbow angle** additionally requires repeatable
   physical alignment and movement testing against a reference angle. This
   project has not done that validation.

The six-axis MPU-6500 has no magnetometer: gravity helps correct roll/pitch when
linear acceleration is small, while yaw/heading remains unobservable and drifts
under gyro integration. Curl acceleration, skin/strap motion, axis cross-talk,
alignment error, pair delay, and gyroscope bias affect the estimate. The Stage 4
software does not alter raw MySQL readings, database schema, ESP32 firmware,
Bluetooth packets, or the MediaPipe repetition counter.
