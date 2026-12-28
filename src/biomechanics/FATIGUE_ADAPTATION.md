# Fatigue Adaptation Score (FAS) — prototype

## Meaning and scope

The current FAS implementation is a **within-session camera performance-retention index**. It summarizes measured change from the first three repetitions to the last three. A lower score means the included recorded performance features changed more over that session. It does **not** establish physiological fatigue, fatigue adaptation, an underlying cause, or a clinical outcome. A single session cannot establish adaptation over time.

The dashboard and API call this `camera_only`. An experimental `camera_imu_experimental` path exists in the pure calculation function, but it is gated by explicit caller declarations that time alignment is verified and calibration is comparable. No current raw IMU database rows satisfy those requirements, so the database service and dashboard exclude IMU from every score. Angular velocity is never treated as elbow angle.

## Formula

The first and last three repetitions form disjoint early and late windows. A score requires at least six repetitions, at least two valid measurements out of three for both ROM and duration in each window, and at least three valid component penalties overall. FQS, ROM-variability, and movement-phase components are optional; invalid values are excluded, never imputed.

For each included camera component, deterioration penalty `p` is clamped to `[0, 1]`. The score is:

```text
FAS_camera = 100 × (1 − arithmetic_mean(included penalties))
```

| Component | Penalty |
| --- | --- |
| Repetition duration slowdown | `clip(((late mean / early mean) − 1) / 0.50, 0, 1)`; a 50% or greater slowdown reaches the cap. |
| Camera ROM drop | `clip((early mean ROM − late mean ROM) / early mean ROM, 0, 1)`. |
| Existing FQS trend | `clip((early mean FQS − late mean FQS) / 100, 0, 1)`. Existing FQS calculation is reused unchanged. |
| ROM consistency | `clip((late ROM CV − early ROM CV) / 0.25, 0, 1)`. CV is population standard deviation divided by mean; at least two positive ROM values are required per window. The `0.25` scale is an engineering normalization choice, not a validated threshold. |
| Movement consistency | Increase in mean pairwise total-variation distance between repetition-level movement-phase proportion vectors, clamped to `[0,1]`. Phase samples are assigned to at most one duration-derived repetition window; at least three timestamped phase rows per repetition and at least two repetitions per window are needed. |

All included components are equally weighted. The fixed equal weighting and component scaling are transparent prototype choices and have not been validated against an external criterion.

Use the pure calculator with existing scored camera repetitions and their timestamped movement-phase rows:

```python
from src.analytics.fatigue_adaptation import get_session_fas

result = get_session_fas(athlete_id=5, session_id=11)
if result and result["score"] is not None:
    print(result["version"], result["score"], result["components"])
```

The analytics service validates session ownership, reuses stored session rows and the existing FQS analysis, and performs read-only queries. To test the mathematical layer without a database, import `calculate_fas` from `src.biomechanics.fatigue_adaptation`.

## Experimental IMU path

The pure API accepts IMU early/late mean angular-velocity magnitudes for both `bicep` and `forearm` only when the caller sets both `time_alignment_verified=True` and `calibration_comparable=True`. Its per-sensor change penalty is `abs(late − early) / max(late, early)`; the IMU score is `100 × (1 − mean(sensor penalties))`. When accepted, the overall experimental score is the equal mean of the camera and IMU scores. Missing, zero-only, invalid, or incomplete IMU inputs exclude the experimental path. This is an exploratory performance-change feature, not an elbow angle, fatigue detector, or validated sensor fusion result.

The current `imu_sensor_data` records contain raw accelerometer/gyroscope axes and recorded timestamps, but do not establish a common camera/sensor clock or comparable calibration metadata. ESP32 elapsed time anchored to host packet receipt is not synchronization proof. The current service therefore reports raw sample presence separately and excludes those values from FAS.

## Available stored-session audit

Read-only audit of current records found 13 sessions, 106 repetition rows, 2,220 timestamped camera measurements and 44,898 raw IMU samples. Athlete-owned Bicep Curl sessions 9, 10, 11, 12, 13, 16 and 17 each have at least six repetitions and valid ROM/duration/FQS coverage in the early/late windows; timestamped camera phase rows are available in both windows. They are eligible to be evaluated by the implemented data sufficiency rules, though the calculation may exclude a component in a particular session if a stored value is invalid. Sessions 14 and 15 have zero and one repetitions and are insufficient. Legacy sessions 4–7 are unassigned and are excluded from athlete-specific dashboard analytics. Raw IMU samples occur in sessions 5 and 14–17; none have verified camera synchronization and comparable calibration metadata for this FAS.

## Assumptions and validation still required

- Repetition order is defined by stored repetition number; session ownership is checked before retrieval.
- Camera timestamps are used only to assign camera movement-phase measurements to repetition windows. This does not synchronize camera and IMU clocks.
- Missing measurements reduce component availability. They do not become zero scores or fabricated values.
- Poorer ROM, longer duration, lower FQS, or inconsistent phase distribution are observed performance changes. They may reflect pacing, rest, voluntary effort, camera/pose quality, or other factors; the score cannot distinguish these from fatigue.
- The score needs prospective validation against an explicit fatigue/adaptation protocol, repeat-session reliability, measurement-quality evaluation, and an appropriate independently collected criterion before it can be interpreted physiologically.
- No historical rows or schema are modified. The dashboard retrieves existing records read-only.
