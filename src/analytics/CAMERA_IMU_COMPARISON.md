# Stage 6: Camera and IMU synchronization and comparison

## Architecture and available data

`src.analytics.camera_imu_comparison` is a read-only service. Its pure
`compare_repetition_events()` function accepts camera and IMU repetition events
and performs timestamp normalization, clock correction, one-to-one matching,
and descriptive ROM/duration comparison. It does not run pose estimation,
sensor fusion, Streamlit, or database writes.

The camera pipeline saves each completed repetition with `recorded_at` from
the host wall clock and has measured ROM and duration summaries. Stage 5 IMU
events report `ended_at_ms` on the ESP32 elapsed-time clock and contain sampled
ROM and duration summaries. The existing `imu_sensor_data` table stores raw
sensor rows only. Stage 7 proposes a separate `imu_repetition_records` table
for derived summaries; see `sql/migrations/README.md`. That migration has not
been applied to MySQL. Until it is applied and valid IMU summaries are
persisted, historical repetition/angle comparison remains unavailable. The
existing schema has no camera/IMU clock calibration metadata, so the dashboard
requires an explicit clock offset and timezone mapping. It does not derive
elbow angles from raw rows because the physical alignment and neutral
reference are not stored with those raw records.

## Timestamp and clock model

Supported event timestamps:

- `timestamp`, `recorded_at`, `completed_at`, or `ended_at`: Python `datetime`
  or ISO-8601 string. Timezone-aware values are normalized to UTC. Naive values
  are rejected unless `naive_utc_offset_minutes` explicitly identifies the
  local clock's offset from UTC (e.g. `330` for UTC+05:30).
- `timestamp_epoch_seconds`: Unix seconds.
- IMU `ended_at_ms` or `elapsed_ms`: milliseconds from sensor elapsed time,
  requiring an explicit `imu_elapsed_anchor` wall-clock datetime.

The caller must supply `imu_clock_offset_seconds`, added to the normalized IMU
clock to express it on the camera clock. An omitted offset makes the service
return `clock_offset_unconfigured` with no matches. An explicit zero is valid
only when clock equivalence has actually been established. If event timestamps
represent host receipt time, a measured `imu_latency_seconds` is subtracted. A
drift correction is optional and requires both `imu_drift_ppm` and
`imu_drift_anchor`:

```text
t_imu_on_camera_clock = t_imu
                       + imu_clock_offset_seconds
                       - imu_latency_seconds
                       + (t_imu - imu_drift_anchor) * imu_drift_ppm / 1,000,000
```

This is an explicit configurable clock model, not automatic clock discovery.
For live comparison, callers can set `max_event_age_seconds` and
`reference_time`; stale events are excluded from matches and listed as
unmatched. Historical comparisons normally omit the age limit.

## Matching and metrics

Events are sorted chronologically and matched one-to-one in temporal order.
Dynamic programming selects the largest number of pairs within
`tolerance_seconds`, then the lowest total timestamp residual. No event can be
reused. Unmatched events include a reason, such as invalid measurement,
unavailable timestamp, stale event, unconfigured clock offset, or no match
within tolerance.

Each matched pair reports timestamp residual, a heuristic synchronization
confidence (`max(0, 1 - residual / tolerance)`; exact-only tolerance has exact
matches at confidence 1), camera and IMU ROM, absolute ROM difference, and
relative ROM difference as a percentage of the camera value when camera ROM is
nonzero. It also reports both durations, signed duration difference
(`IMU - camera`), and absolute duration difference. Mean absolute ROM and
duration differences use only matched pairs with both corresponding valid
values. Values are not imputed.

Session metrics include camera and IMU event counts, count discrepancy
(`IMU - camera`), exact count agreement, count-agreement percentage,
matched-repetition percentage (matched over the larger event count), unmatched
counts, mean timestamp residual, and mean heuristic confidence. Empty metric
sets return `None` for their means/percentages. The scores describe the
provided records and do not establish accuracy or a ground truth modality.

## In-memory usage

```python
from datetime import datetime, timezone
from src.analytics.camera_imu_comparison import compare_repetition_events

camera_reps = [
    {"rep_number": 1, "recorded_at": datetime.now(timezone.utc),
     "rom": 82.0, "duration_seconds": 2.1},
]
imu_reps = [
    {"repetition_number": 1, "ended_at_ms": 12500,
     "rom_degrees": 79.5, "total_duration_seconds": 2.0, "valid": True},
]
result = compare_repetition_events(
    camera_reps,
    imu_reps,
    imu_elapsed_anchor=imu_session_wall_clock_anchor,
    imu_clock_offset_seconds=measured_imu_to_camera_offset_seconds,
    imu_latency_seconds=measured_reader_latency_seconds,
    tolerance_seconds=0.5,
)
```

The Stage 5 in-memory repetition event already contains `ended_at_ms`,
`rom_degrees`, and `total_duration_seconds`. Its elapsed time must first be
anchored to a known wall-clock instant and the relative clock offset must be
measured. `get_camera_imu_session_snapshot(athlete_id, session_id)` provides a
read-only, athlete-owned snapshot of stored camera repetition summaries and a
bounded raw IMU sample presence check; it deliberately returns no derived IMU
repetitions or comparison when those values are not stored.

## Dashboard and limitations

The read-only **Camera vs IMU Comparison** page uses the shared athlete and
session filters, displays camera rep ROM/duration and raw IMU sample
availability, and clearly explains why derived comparison is unavailable for
current historical rows. It does not treat raw accelerometer or gyroscope axes
as elbow angles.

Clock offset and latency must be measured in an actual synchronized capture;
timestamp matching tolerance should reflect acquisition rate and event-time
uncertainty. The heuristic confidence is not a probability or clinical
agreement statistic. Camera and IMU ROM definitions, neutral references,
sampling, filtering, mounting, and repetition boundaries can differ. Physical
clock synchronization, sensor alignment, and repeated movement validation are
required before claiming camera–IMU agreement. Neither modality is treated as
ground truth. No schema, firmware, camera counter, raw readings, or historical
record is changed by this stage.
