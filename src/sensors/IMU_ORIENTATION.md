# Preliminary relative IMU orientation

`src.sensors.imu_orientation.RelativeOrientationEstimator` maintains independent
six-axis estimates for the bicep (`0x68`) and forearm (`0x69`) MPU-6500 packets.
Pass each parsed sample packet to `update(packet)`. It returns `None` until both
sensors have samples within the configured pair-skew window; otherwise it
returns `q_bicep`, `q_forearm`, and `q_relative` as `(w, x, y, z)` unit
quaternions. The relative quaternion is calculated as
`inverse(q_bicep) * q_forearm` and describes forearm sensor orientation in the
bicep sensor frame, subject to the reference-frame limitations below.

Create one estimator per workout session and call `reset()` when changing
sessions or after an ESP32 reboot. For a right-arm workout, construct the
estimator with `selected_arm="right"`. It uses the existing session-15 gyroscope bias profiles
before integrating raw gyro values. The sample packet and MySQL rows are not
modified by the estimator. For a left or unknown arm, calibration is not
applied.

## Filter and timing

The implementation uses a Mahony-style 6-axis complementary filter: calibrated
gyroscope angular velocity is integrated as a quaternion in radians/second,
while normalized accelerometer direction supplies proportional correction
toward gravity. Initial roll/pitch are set by aligning the measured stationary
acceleration vector with reference +Z. Accelerometer correction is most valid
when linear acceleration is small; bicep curls can produce movement acceleration
that temporarily biases tilt. The estimator uses each sensor's own
`elapsed_ms`, supports unsigned 32-bit `millis()` wrap, rejects stale or
out-of-order samples, withholds unsynchronized pairs, and reinitializes tilt
after a gap longer than its configured limit. Call `reset()` after an ESP32
reboot if reusing the estimator instance.

## Interpretation limits

- A six-axis IMU has no magnetometer. Gravity provides roll/pitch correction,
  but yaw/absolute heading is unobservable and gyro-integrated yaw drifts.
- Each sensor's initial gravity alignment chooses an arbitrary zero-yaw frame.
  A common initial reference and repeatable mounting are necessary to interpret
  relative orientation consistently.
- Sensor axes are emitted by firmware as native MPU register axes (X, Y, Z),
  with acceleration in g and gyro in degrees/second. Firmware does not encode
  sensor-to-segment rotation or anatomical axis alignment.
- Relative sensor orientation is not automatically anatomical elbow angle.
  This module intentionally does not produce elbow flexion/extension: segment
  alignment, a calibrated anatomical hinge axis, movement validation, and
  physical comparison against a reference are still required.
- This is preliminary orientation estimation, not complete biomechanical sensor
  fusion or validated elbow-angle measurement.
