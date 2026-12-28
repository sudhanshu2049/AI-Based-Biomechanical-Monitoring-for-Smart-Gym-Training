# Dual-Modal Biomechanical Consistency Index (DBCI)

## Status

DBCI has an **experimental, sidecar-backed MVP** for new sessions that satisfy
strict prerequisites. It is not a validated agreement metric. Historical
sessions remain unavailable because `imu_sensor_data` stores raw acceleration
(`g`) and angular velocity (`degrees/second`), not timestamped IMU
elbow-angle samples or host monotonic receipt timestamps. Raw gyro magnitude is
not elbow angle.

The Experimental Camera–IMU DBCI dashboard reads session-scoped JSONL artifacts
created by camera capture and the IMU reader. It accepts only MediaPipe 3D
world-landmark included-angle samples, never the legacy 2D image angle. It
requires fresh stationary gyro calibration, explicit physically measured
sensor alignment and hinge axis, a neutral reference, per-sensor acquisition
timestamps, external latency correction and an uncertainty bound, stable 3D
camera neutral samples, valid bracketed IMU angles, and sufficient matched
coverage. Firmware now adds per-sensor `acquired_at_us` read-completion stamps
while preserving the previous packet fields. This measures I2C read-completion
skew, not the exact internal MPU register-latch time. The receipt-time clock fit
remains **estimated** and its residuals are not treated as acquisition-time
uncertainty. The SQL schema and raw MySQL records are unchanged. Any failed or missing prerequisite yields an
unavailable result with a reason. See
`../sensors/CAMERA_IMU_EXPERIMENT.md` for implementation, configuration and run
instructions.

## Calculation

The pure function `calculate_dbci` compares samples already represented using
the same `neutral_relative_elbow_flexion_degrees` convention. It verifies each
sample's athlete and session, applies explicit clock offset/latency corrections,
and performs chronological one-to-one matching within a configured tolerance.

For each matched pair `i`, let `e_i = abs(theta_imu_i - theta_camera_i)`.

```text
MAE = mean(e_i)
DBCI = 100 * max(0, 1 - MAE / tau)
```

`tau` is a required, predeclared angular tolerance. The MVP does not infer it
from a workout. Interpolation is limited to valid IMU samples bracketing each
camera time, without extrapolation and with a maximum gap of 0.20 seconds. At
least ten matched samples and 50% camera sample coverage are required.

## Synchronization and limits

The firmware's per-sensor unsigned 32-bit `acquired_at_us` read-completion
ticks are unwrapped and regressed against Python host `time.monotonic()` receipt
timestamps. The legacy `elapsed_ms` field is retained. A fit reports estimated
offset, drift, receipt residuals and read-completion skew. Residuals include
transport/queue jitter and do not independently verify MPU register-latch or
camera exposure time. The two clocks are never assumed physically synchronized.
Existing historical timestamps are not retrospectively treated as synchronized.

Eligible camera angles are MediaPipe world-landmark 3D shoulder/elbow/wrist
included angles. They are converted to neutral-relative flexion. The existing
2D image-space measurements remain available for other project functionality,
but are rejected by DBCI because they are a different angle definition. IMU
angles use the existing 6-axis estimator and configured segment alignment and
hinge-axis twist. The comparison remains preliminary: camera world landmarks
are model estimates, and IMU output is a configured-axis rotation rather than a
validated anatomical angle. Yaw drift, cross-axis motion, mounting error,
camera viewpoint, latency and synchronization error can all affect comparison.
Neither modality is ground truth.

Before interpretation, validate alignment, sign and neutral procedure against
an independent reference over repeated movements and held-out sessions. Measure
end-to-end latency and drift, and report MAE, bias, limits of agreement, coverage
and synchronization residuals alongside DBCI. Until then, it is descriptive
agreement only, not accuracy, clinical validity or evidence of research
novelty.

## Other index implementation status

- **FQS:** camera-derived prototype heuristic using ROM, shoulder-angle
  excursion and repetition tempo.
- **TDI:** descriptive change from the first three scorable FQS repetitions;
  does not establish fatigue.
- **FAS:** camera-only within-session performance-retention prototype; does not
  establish physiological fatigue or adaptation.
- **PBS:** descriptive prototype for explicitly paired left/right Bicep Curl
  sessions.
- **FTFP:** no labeled failure outcomes or validated prediction are available;
  the dashboard offers an experimental camera-only technique-pattern
  indicator, not a future-failure model.

No existing index is a validated camera+IMU fused metric.
