# Experimental camera–IMU validity and DBCI

This is a read-only, session-scoped experiment path. It adds no SQL tables or
columns and does not change existing 2D camera angles, historical records,
repetition counting, FQS, TDI, PBS, FAS, ETRI or raw IMU MySQL values. New
camera and IMU metadata is stored in sidecars under
`data/processed/camera_imu/session-{session_id}/`.

## Camera angle definitions

The existing camera pipeline calculates an included angle from 2D normalized
image landmarks converted to pixels. That behavior remains unchanged and its
database values remain 2D image-space angles.

The existing `mp.solutions.pose.Pose` result also supplies
`pose_world_landmarks`. The new independent calculation uses shoulder, elbow
and wrist world landmarks and computes

```text
u = shoulder - elbow
v = wrist - elbow
angle = acos(clamp(dot(u, v) / (|u| |v|), -1, 1))
```

The result is an included angle in degrees from 0 to 180. Each required
landmark must have finite coordinates and visibility >= 0.5; missing,
degenerate or low-visibility geometry yields no value. The MediaPipe Pose
documentation describes world landmarks as model-estimated coordinates in
metres, with origin at the midpoint between hips. Their angle is translation
and scale invariant, but it is **not ground truth**. The algorithm does not
assume a particular world-axis orientation. The 3D value is stored separately
in the camera sidecar; it never replaces the existing 2D measurement.

DBCI uses only `mediapipe_pose_world_shoulder_elbow_wrist_included_angle_degrees`
camera samples. It rejects a 2D-only session. The 3D included-angle series is
converted to neutral-relative flexion as `neutral_included_angle - current`.
It is compared with the IMU's configured-axis, neutral-relative segment rotation
only after both are explicitly represented as
`neutral_relative_elbow_flexion_degrees`. These are still different estimates:
MediaPipe estimates a 3D joint geometry, while the IMU estimates rotation about
a configured hinge axis. No modality is treated as ground truth.

## Camera timing semantics

OpenCV does not expose a portable webcam exposure timestamp through this
`VideoCapture` API. The camera sidecar now records:

- `frame_retrieved_*`: host time immediately after `cap.read()` returns. This
  is retrieval completion, not sensor exposure.
- `pose_completed_*`: host time immediately after MediaPipe processing returns.
- `host_monotonic_seconds` and `recorded_at`: the post-processing sample/logging
  time used by the existing rate-limited camera save.
- `camera_source_position_ms`: file position from `CAP_PROP_POS_MSEC` for
  non-webcam sources when provided; it is not taken as an exposure clock.

The time-series is sampled at the existing configured interval. No row is added
for every frame.

## IMU timing and synchronization limits

The firmware keeps the legacy `elapsed_ms` loop timestamp and now adds
`acquired_at_us`, sampled immediately after each sensor's I2C register read
completes. This reports per-sensor read-completion timing and skew. It does not
prove when the MPU internally latched its output registers: each sensor is read
sequentially and their data-ready phases are not synchronized. Separate
Bluetooth/USB output tasks and bounded queues add transport delay. The Python
reader records host UTC and monotonic receipt timestamps and uses acquisition
microseconds for optional orientation integration when present; old firmware
packets without the field remain parseable but DBCI is withheld.

`DeviceClockSynchronizer` regresses the ESP32 loop clock against host receipt
times. The dashboard reports estimated host-minus-device offset, drift, and
p50/p95/max **receipt residuals**. The regression absorbs constant transport
delay into its offset and its residuals measure jitter around that fitted line;
they are not acquisition-time uncertainty or proof that camera and IMU samples
were simultaneous. Camera retrieval and pose completion add their own unknown
latency. Synchronization is therefore classified as **estimated**.

DBCI is withheld unless `synchronization_validation` contains a documented
physical acquisition synchronization method, a signed receipt-latency
correction, a timing uncertainty, a declared maximum uncertainty, and
`acquisition_sync_confirmed: true`; the declared uncertainty must not exceed
the maximum. These values are experimenter-attested and cannot be verified by
the software. Do not copy receipt-fit residuals into the uncertainty field. A
strong validation protocol needs an external high-speed reference or a common
hardware trigger/event observable by both systems, plus an end-to-end latency
measurement.

The additive `acquired_at_us` field is now implemented while retaining
`elapsed_ms` and every previous packet field. It is a read-completion timestamp,
not an internal sample-latch marker. Host-clock mapping still needs measured
transport latency and uncertainty before DBCI is enabled.

## Calibration and DBCI formula

The experiment estimates separate gyro means for each sensor during a fresh
3–5 second stationary window and subtracts them before orientation integration.
It checks acceleration stationarity and gravity norm, but a single unknown
pose does not identify independent accelerometer-axis bias. Raw MySQL samples
remain unchanged.

DBCI is:

```text
MAE = mean(abs(IMU angle - 3D camera angle))
DBCI = 100 * max(0, 1 - MAE / tau)
```

`tau` must be a positive predeclared `dbci_tolerance_degrees` with a non-empty
`dbci_tolerance_source` recorded in the per-experiment configuration. It must
come from a validation protocol, not be tuned to the session being scored. The
service also requires fresh accepted calibration, explicit measured alignment,
neutral references, compatible angle-convention tags, externally documented
timing validation, at least 10 matched samples and at least 50% camera sample
coverage. IMU interpolation is only between valid bracketing samples no more
than 0.20 seconds apart; it does not extrapolate. Failure of any gate returns
an unavailable state and reason.

DBCI remains a descriptive experimental agreement index, not an accuracy
percentage, clinical outcome or research novelty claim. A 6-axis IMU has yaw
drift; gravity correction mainly constrains roll and pitch. Sensor-to-segment
alignment, hinge axis, flexion sign and neutral pose still need physical
measurement. Validate repeated cycles against an independent reference and
report bias, limits of agreement, coverage and timing uncertainty before
interpreting a score.

## Physical configuration

Copy `CAMERA_IMU_ALIGNMENT_TEMPLATE.json` to a private file. Enter only
physically measured sensor-to-segment quaternions, hinge axis and sign values.
The quaternion order is `(w, x, y, z)`; the hinge axis is a unit vector in the
bicep segment frame. The template is intentionally empty. Do not set
`physical_alignment_confirmed` true before measuring the mounting and direction
conventions. Fill timing validation and the predeclared tolerance only from a
documented external procedure. See the previous calibration review for the
physical alignment measurement steps.

## Run after calibration and timing validation

1. Fill the private alignment/configuration JSON from physical measurements.
2. Start camera capture, select athlete and arm, press `S`, and note the session
   ID:

   ```powershell
   .venv\Scripts\python.exe -m src.vision.pose_estimation
   ```

3. Start the reader for that exact session. COM8 is specified for the supplied
   hardware context:

   ```powershell
   .venv\Scripts\python.exe -m src.sensors.imu_reader --port COM8 --session-id <SESSION_ID> --experiment --analysis-config <PATH_TO_MEASURED_CONFIG_JSON>
   ```

   Hold the neutral pose through the four-second stationary window, then do
   curls. Stop the reader with Ctrl+C before closing camera capture with `Q`.
4. Start the read-only dashboard:

   ```powershell
   .venv\Scripts\python.exe -m streamlit run src\dashboard\app.py
   ```

   Choose **Experimental Camera–IMU DBCI** and the same athlete/session. The
   page shows source angle conventions, timing diagnostics and withheld-score
   reasons. No hardware validation has been performed by offline tests.
