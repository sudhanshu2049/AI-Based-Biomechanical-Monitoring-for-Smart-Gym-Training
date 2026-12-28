# Experimental Technique Risk Indicator (FTFP research stage)

## Prediction feasibility

The current database does not support genuine Future Technique Failure Prediction (FTFP). A read-only audit found zero rows in `technique_analysis`, despite columns named `fatigue_score` and `prediction`. The 106 rows in `repetition_records` contain repetition number, minimum/maximum elbow angle, ROM, duration, timestamp and session ID, but no labeled failure outcome. Existing FQS issue classifications are generated from the same measurements and are not independently observed failure labels. They cannot serve as a valid prediction target.

The dashboard therefore exposes an **Experimental Technique Risk Indicator**, not a trained model, probability, diagnosis, or claim that a future failure will happen. The indicator is a descriptive summary of recent camera-measured pattern changes. No schema or historical records are changed.

## Inputs and windows

The service uses the existing athlete-owned Bicep Curl session analytics and existing FQS calculation. It compares the three repetitions immediately before the latest three repetitions. The trend view repeats this adjacent-window comparison for rolling six-repetition windows. Each new point summarizes measurements ending at that repetition; it is not a forecast horizon.

At least six repetitions are required. ROM and duration need at least two valid values in each three-repetition window. A score also requires at least one additional valid factor (FQS or movement-phase inconsistency). Missing, non-finite, or invalid values are omitted rather than imputed. If required data is missing, the result is unavailable.

## Transparent calculation

Each included factor is a bounded deterioration signal `p ∈ [0,1]`:

| Factor | Calculation |
| --- | --- |
| Recent ROM reduction | `clip((prior mean ROM − recent mean ROM) / prior mean ROM, 0, 1)`; omitted if prior mean is not positive. |
| Duration variation increase | `clip((recent duration CV − prior duration CV) / 0.25, 0, 1)`; duration CV is population standard deviation / mean, and 0.25 is an engineering scale, not a validated threshold. |
| FQS deterioration | `clip((prior mean FQS − recent mean FQS) / 100, 0, 1)` using the existing FQS outputs. |
| Movement-phase inconsistency increase | Increase in mean pairwise total-variation distance between each repetition's timestamped phase-proportion vector, clamped to `[0,1]`. A repetition needs at least three timestamped phase samples; at least two valid repetitions are required in each window. |

The displayed experimental index is `100 × arithmetic_mean(included factor signals)`. Higher numbers mean stronger measured deterioration signals in this particular comparison. **The number is not the likelihood or probability of failure.** Equal weights and clipping/normalization are exploratory design choices, not empirically fitted weights.

## Camera, FQS/TDI/FAS, and IMU limits

- FQS is reused as a camera-derived prototype heuristic. Its issue codes are not ground-truth failure labels.
- TDI is descriptive FQS change and does not independently establish fatigue.
- FAS compares first/last session windows as performance retention. This indicator instead compares the latest three against the preceding three. Neither establishes physiological fatigue or adaptation.
- Raw gyroscope magnitude is not elbow angle. The current indicator excludes IMU data because the stored raw readings do not provide a validated elbow-angle series, verified camera-clock synchronization, or comparable calibration metadata.
- Results stay scoped to the selected athlete and an explicitly selected session. Unassigned legacy sessions are not included in athlete-specific pages.

## Data audit at implementation

`technique_analysis` contained 0 rows; `repetition_records` contained 106 rows and no label/failure fields. The existing camera data supports calculation sufficiency for sessions 9, 10, 11, 12, 13, 16 and 17 (at least six repetitions with camera ROM/duration/FQS and timestamped phase coverage). Sessions 14 and 15 have zero and one repetition and are insufficient. Raw IMU samples exist in sessions 5 and 14–17, but are not used by this calculation. These are data-availability findings, not labels or model validation.

## Validation needed before genuine FTFP

Collect prospectively defined, independently adjudicated technique-failure outcomes with event timestamps, pre-failure measurement windows, adequate examples across athletes and arms, and explicit non-failure/control periods. Split training and evaluation by athlete and workout to prevent leakage; compare against a simple baseline; report sensitivity, specificity, precision/recall, calibration and lead time; test across camera placement, pose quality and different athletes. Until that dataset and external validation exist, keep this view labeled experimental and do not present the index as a prediction.
