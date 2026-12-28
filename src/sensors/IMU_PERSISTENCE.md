# Stage 7: persistent IMU repetition analytics

## Persistence design

Camera `repetition_records` stay camera-only. The existing `technique_analysis`
rows remain keyed to camera `rep_id`; `biomechanical_measurements` remain the
camera elbow/shoulder time series; `imu_sensor_data` remains the raw MPU
accelerometer/gyroscope stream. Stage 7 writes a completed Stage 5 repetition
to the separate `imu_repetition_records` table so existing camera counts,
relationships, and raw sensor rows are not mixed or overwritten.

The proposed additive table stores athlete, session, arm, repetition number,
elapsed sensor start/peak/end times, optional host wall-clock event time,
sampled angle extrema and ROM, concentric/eccentric/total durations and mean
speeds, source modality, validity/status, calibration profile, and the exact
sensor-to-segment quaternions plus hinge axis/sign used. The unique
`(session_id, rep_number)` constraint plus a transactional existence check
makes persistence idempotent. The workout session must exist, belong to the
given athlete, and have the same selected arm. On reader restart, the pipeline
resumes its rep sequence from the highest persisted rep number for that
athlete/session/arm.

The SQL migration is `sql/migrations/20261127_create_imu_repetition_records.sql`.
It has **not** been applied to MySQL. Review and execute it manually before
enabling derived persistence. The application never creates or alters schema
automatically. The tests build an isolated SQLite table matching the migration.

## Validity and calibration provenance

The persistence adapter accepts a repetition only when it is a complete valid
Stage 5 event and its associated Stage 4 result is valid, has an explicitly
configured hinge estimate, and carries `anatomical_angle_validated=False`.
Rows are labeled `preliminary_unvalidated`; their angle values must not be
reported as clinically validated anatomical angles. Missing alignment, hinge
axis, neutral reference, invalid status, or unusable measurements stop the save.

Alignment and hinge configuration are stored as JSON with frame labels. The
calibration profile is required by the caller. The live reader's `right` arm
uses the existing right-arm profile label
`right_arm_stationary_session_15_2026-11-26`; a left-arm session records
`none_left_arm_bias_not_configured` and the orientation estimator does not
apply the right-side gyro bias. Raw packet axes are persisted by the existing
reader before derived processing and are never changed by the persistence
adapter.

## Live reader integration

The current `config.yaml` has no physical sensor-to-segment alignment or hinge
axis values. Do not add guessed identity transforms. Prepare a JSON file from
the measured alignment procedure in `IMU_ARTICULATION.md`:

```json
{
  "alignment": {
    "q_bicep_segment_from_sensor": ["w", "x", "y", "z"],
    "q_forearm_segment_from_sensor": ["w", "x", "y", "z"]
  },
  "hinge_axis": {
    "axis_bicep_segment": ["x", "y", "z"],
    "positive_rotation_sign": 1
  },
  "flexion_sign": 1,
  "movement": {
    "flexion_start_degrees": 20,
    "extension_return_degrees": 15,
    "minimum_peak_degrees": 60,
    "minimum_velocity_dps": 5,
    "debounce_samples": 2
  }
}
```

The quoted strings are placeholders, **not valid settings**. Replace them only
with physically measured numeric values and a verified direction. Then start
the existing active workout session using the same athlete/session selected
for camera capture, and run:

```powershell
.\.venv\Scripts\python.exe -m src.sensors.imu_reader `
  --port COM11 `
  --session-id <active_session_id> `
  --analysis-config <path_to_measured_alignment.json> `
  --capture-neutral-on-start
```

The explicit neutral flag means the athlete must hold the configured neutral
pose before starting; the first synchronized bicep/forearm orientation pair is
captured as zero. Without analysis options, the existing command continues to
save raw samples only. The CLI refuses analysis for sessions without an
athlete and a selected `left` or `right` arm. It also needs the additive table
to have been migrated.

The reader maps the Stage 5 event time to host-local `recorded_at` using its
existing ESP32 elapsed-clock mapper. If no wall-clock mapping is provided by a
programmatic caller, `recorded_at` is null and camera/IMU timestamp comparison
is unavailable. The in-memory API is `ImuWorkoutPipeline`; raw-row persistence
remains the caller's first step. Failed derived writes remain pending in
memory for retry and do not modify the raw sample rows.

## Dashboard and camera comparison

The IMU Workout History page uses the selected athlete plus current exercise,
arm, and date-filtered sessions. It displays per-repetition ROM, peak,
concentric/eccentric/total duration, arm, calibration and validity status.
All records are checked against their athlete-owned session and arm.

The Camera vs IMU Comparison page requires a measured clock offset and explicit
timezone offset for naive database datetimes. It accepts an additional reader
latency correction and tolerance. It calls the Stage 6 one-to-one matcher only
when both modalities have records, every IMU result is valid/preliminary, and
all timestamps are usable. Results describe cross-modal differences; neither
modality is a reference standard.

## Validation limits

Unit and isolated database tests do not validate physical sensor alignment,
gyro bias transfer, camera/IMU clock offset, reader latency, or elbow-angle
accuracy. The six-axis MPU-6500 has no magnetometer and yaw drifts. Strap motion,
axis misalignment, acceleration, synchronization, and differing camera/IMU ROM
definitions can all change the measured values. Physical alignment and repeated
movement testing against an independent angle reference remain necessary.
