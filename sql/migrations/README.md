# Stage 7 database migration

`20261127_create_imu_repetition_records.sql` is the proposed additive migration
for persisting derived IMU repetitions. The existing tables cannot safely hold
these rows: `repetition_records` is the camera repetition source used by
existing counts, `technique_analysis` stores camera FQS/TDI data keyed to
camera `rep_id`, `biomechanical_measurements` stores camera angle/phase samples,
and `imu_sensor_data` is the immutable raw accelerometer/gyroscope stream.

The new table retains athlete/session/arm identity, one stable rep number per
session, elapsed sensor times, optional host wall-clock time, IMU ROM/tempo and
mean-speed summaries, validity/status, source modality, calibration profile,
and the exact sensor alignment and hinge-axis configuration used. The unique
`(session_id, rep_number)` key makes retries idempotent; foreign keys restrict
deleting referenced athlete/session records. No existing table or row is
changed.

**This migration has not been applied to MySQL.** Review the DDL and run it
against the intended database only when ready. The application reports a safe
unavailable state until the new table exists. Tests use an isolated SQLite
schema and do not write production/test rows to MySQL.


## MAX30100 optical samples

`20261223_create_max30100_sensor_data.sql` adds a dedicated table for the
MAX30100's host timestamp, HR/SpO2 estimates, validity flags, and signal-quality
label. The MPU-only `imu_sensor_data` table is unchanged. The additive table
was applied to the configured MySQL database on 2026-12-23; no sample rows were
inserted or modified during migration.
