# Performance Balance Score (PBS)

## Purpose and status

PBS is a descriptive left/right parity score for an explicitly selected pair
of Bicep Curl sessions belonging to the same athlete. It describes similarity
of recorded measures; it does not diagnose an impairment, identify a better
arm, or infer fatigue. Camera-only PBS is available when the camera data gates
below pass. Camera+IMU PBS remains conditional on comparable calibrated sensor
features and verified time alignment.

## Pairing and data-quality gates

- The caller selects one left-arm and one right-arm Bicep Curl session for the
  same athlete. The dashboard never pairs sessions from different athletes.
- The user must confirm that both sessions represent comparable workouts and
  the same testing protocol. Time proximity alone is not proof of comparability.
- At least three completed repetitions per side are required.
- Camera ROM and FQS must each have at least 80% valid repetition coverage on
  both sides. Otherwise PBS is unavailable.
- Duration parity is included when duration coverage reaches 80% on both sides;
  otherwise it is omitted and reported.

## Formula

For a positive-valued metric such as average ROM or duration, define bilateral
parity as:

```text
P(x_left, x_right) = 100 * min(x_left, x_right) / max(x_left, x_right)
```

For average FQS values in `[0, 100]`:

```text
P_FQS = 100 * (1 - abs(FQS_left - FQS_right) / 100)
```

Each component is bounded to `[0, 100]`. ROM and FQS are required. Duration is
optional if its two-sided coverage is inadequate. Camera balance is the
unweighted mean of the included camera components.

If comparable IMU features are available, bicep and forearm mean angular
velocity magnitudes (degrees/second) are compared separately using the
positive-value parity formula above. This represents angular-speed magnitude
parity only; it is not elbow angle. Both sensor positions are required on both
arms, and callers must confirm time alignment and comparable gyro calibration.
The IMU balance is the mean of the two sensor-position parity values. The
combined PBS is the equal-modality mean of camera balance and IMU balance.
When valid IMU inputs are unavailable, the dashboard reports a camera-only
PBS and identifies that basis rather than imputing an IMU value.

Duration parity says whether average durations are similar; it does not say
whether either duration is desirable. Likewise, angular-speed parity is not a
quality or effort judgment.

## Current database audit (2 December 2026)

The read-only audit found 13 sessions: four legacy sessions without an athlete
assignment, two assigned to athlete 4, and seven assigned to athlete 5. Athlete
5 sessions 11 (right) and 12 (left) each have 10/10 repetitions with ROM,
duration and scorable FQS; they were captured back-to-back on 25 November 2026.
They are a plausible camera-only comparison pair after explicit confirmation.
Neither has IMU samples.

Athlete 5 sessions 14–17 contain IMU samples. Session 14 has zero repetitions,
session 15 has one and no scorable FQS, and sessions 16–17 are both left-arm
sessions. Session 17's stored camera and IMU timestamp ranges overlap; sessions
14–16 do not. This overlap is not verified clock synchronization. The existing
right-arm bias profile has no corresponding left-arm profile. Thus the current
records do not support a fair bilateral IMU contribution to PBS.

## Limitations and validation

Sessions remain separate workouts; the UI requires explicit user confirmation
because load, rest, fatigue, camera placement and workout protocol may differ.
The 3-repetition/80%-coverage gates are engineering safeguards, not validated
scientific cutoffs. The score is not population-normalized and has no clinical
interpretation. IMU features stay excluded until both arms have comparable
calibration and a measured camera/IMU clock correction within each selected
session. Raw gyroscope magnitudes are never interpreted as elbow angles.
