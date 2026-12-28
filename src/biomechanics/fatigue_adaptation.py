"""Transparent within-session performance-retention calculations.

FAS is a descriptive performance-change index, not a physiological fatigue score.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from statistics import mean, pstdev


EARLY_REPETITIONS = 3
LATE_REPETITIONS = 3
MIN_REPETITIONS = EARLY_REPETITIONS + LATE_REPETITIONS
MIN_WINDOW_COVERAGE = 2 / 3
ROM_CV_CHANGE_SCALE = 0.25  # engineering normalization, not a clinical threshold


def _number(value, *, minimum=None, maximum=None):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(result):
        return None
    if minimum is not None and result < minimum:
        return None
    if maximum is not None and result > maximum:
        return None
    return result


def _clip01(value):
    return min(1.0, max(0.0, value))


def _ordered(repetitions):
    valid = [row for row in repetitions if isinstance(row, dict)]
    return sorted(valid, key=lambda row: (
        row.get("rep_number") is None,
        row.get("rep_number") if row.get("rep_number") is not None else 0,
        row.get("rep_id") if row.get("rep_id") is not None else 0,
    ))


def _cv(values):
    if len(values) < 2:
        return None
    center = mean(values)
    if center <= 0:
        return None
    return pstdev(values) / center


def _timestamp(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    return None


def _phase_consistency(repetitions, measurements):
    """Return early/late mean pairwise TV distances of per-rep phase proportions."""
    windows = []
    for index, rep in enumerate(repetitions):
        end = _timestamp(rep.get("recorded_at"))
        duration = _number(rep.get("duration_seconds"), minimum=1e-9)
        if end is None or duration is None:
            continue
        try:
            start = end - timedelta(seconds=duration)
            midpoint = (start + (end - start) / 2).timestamp()
        except (OverflowError, OSError, ValueError):
            continue
        windows.append((index, start, end, midpoint))

    phases_by_rep = {index: {} for index, *_ in windows}
    for measurement in measurements:
        if not isinstance(measurement, dict):
            continue
        stamp = _timestamp(measurement.get("recorded_at"))
        phase = measurement.get("movement_phase")
        if stamp is None or not isinstance(phase, str) or not phase.strip():
            continue
        try:
            stamp_value = stamp.timestamp()
            candidates = [row for row in windows if row[1] <= stamp <= row[2]]
        except (OverflowError, OSError, TypeError, ValueError):
            continue
        if not candidates:
            continue
        # An individual timestamp can contribute to one repetition only.
        index, _, _, _ = min(candidates, key=lambda row: abs(stamp_value - row[3]))
        name = phase.strip().upper()
        phases_by_rep[index][name] = phases_by_rep[index].get(name, 0) + 1

    vectors = {}
    for index, counts in phases_by_rep.items():
        total = sum(counts.values())
        if total >= 3:
            vectors[index] = {key: count / total for key, count in counts.items()}

    def dispersion(indexes):
        selected = [vectors[index] for index in indexes if index in vectors]
        if len(selected) < 2:
            return None
        distances = []
        for first_index, first in enumerate(selected):
            for second in selected[first_index + 1:]:
                keys = set(first) | set(second)
                # Total variation distance is bounded from 0 to 1.
                distances.append(0.5 * sum(abs(first.get(key, 0) - second.get(key, 0)) for key in keys))
        return mean(distances) if distances else None

    return dispersion(range(0, EARLY_REPETITIONS)), dispersion(
        range(len(repetitions) - LATE_REPETITIONS, len(repetitions))
    )


def calculate_fas(repetitions, measurements=(), *, imu_features=None):
    """Calculate a first-to-last within-session performance-retention score.

    Camera result compares first and last three repetitions. All included
    penalties are deterioration amounts bounded to [0, 1], equally weighted.
    Optional IMU fusion is experimental and requires explicit synchronization
    and calibration comparability declarations in ``imu_features``.
    """
    rows = _ordered(repetitions or ())
    result = {
        "score": None,
        "status": "insufficient_data",
        "version": "camera_only",
        "interpretation": "Within-session performance retention; not physiological fatigue.",
        "repetition_count": len(rows),
        "components": {},
        "early_window_rep_numbers": [],
        "late_window_rep_numbers": [],
        "excluded_components": [],
        "reason": None,
    }
    if len(rows) < MIN_REPETITIONS:
        result["reason"] = f"At least {MIN_REPETITIONS} repetitions are required for disjoint 3-repetition windows."
        return result

    early, late = rows[:EARLY_REPETITIONS], rows[-LATE_REPETITIONS:]
    result["early_window_rep_numbers"] = [r.get("rep_number") for r in early]
    result["late_window_rep_numbers"] = [r.get("rep_number") for r in late]

    def window_values(window, key, *, minimum=None, maximum=None):
        return [value for value in (_number(row.get(key), minimum=minimum, maximum=maximum) for row in window) if value is not None]

    early_durations = window_values(early, "duration_seconds", minimum=1e-9)
    late_durations = window_values(late, "duration_seconds", minimum=1e-9)
    early_rom = window_values(early, "rom", minimum=0)
    late_rom = window_values(late, "rom", minimum=0)
    early_fqs = window_values(early, "fqs", minimum=0, maximum=100)
    late_fqs = window_values(late, "fqs", minimum=0, maximum=100)

    window_requirements = math.ceil(EARLY_REPETITIONS * MIN_WINDOW_COVERAGE)
    components = {}
    if len(early_durations) >= window_requirements and len(late_durations) >= window_requirements:
        early_mean, late_mean = mean(early_durations), mean(late_durations)
        components["duration_slowdown"] = {
            "penalty": _clip01(((late_mean / early_mean) - 1.0) / 0.50),
            "early_mean_seconds": early_mean,
            "late_mean_seconds": late_mean,
            "normalization": "50% slowdown maps to maximum penalty",
        }
    else:
        result["excluded_components"].append("duration_slowdown: insufficient valid duration coverage")

    if len(early_rom) >= window_requirements and len(late_rom) >= window_requirements:
        early_mean, late_mean = mean(early_rom), mean(late_rom)
        penalty = 0.0 if early_mean <= 0 else _clip01((early_mean - late_mean) / early_mean)
        components["rom_drop"] = {
            "penalty": penalty,
            "early_mean_degrees": early_mean,
            "late_mean_degrees": late_mean,
        }
    else:
        result["excluded_components"].append("rom_drop: insufficient valid ROM coverage")

    if len(early_fqs) >= window_requirements and len(late_fqs) >= window_requirements:
        components["fqs_drop"] = {
            "penalty": _clip01((mean(early_fqs) - mean(late_fqs)) / 100.0),
            "early_mean": mean(early_fqs),
            "late_mean": mean(late_fqs),
        }
    else:
        result["excluded_components"].append("fqs_drop: insufficient valid FQS coverage")

    early_rom_windows = window_values(early, "rom", minimum=1e-9)
    late_rom_windows = window_values(late, "rom", minimum=1e-9)
    early_cv, late_cv = _cv(early_rom_windows), _cv(late_rom_windows)
    if early_cv is not None and late_cv is not None:
        components["rom_consistency"] = {
            "penalty": _clip01((late_cv - early_cv) / ROM_CV_CHANGE_SCALE),
            "early_rom_cv": early_cv,
            "late_rom_cv": late_cv,
            "normalization_scale": ROM_CV_CHANGE_SCALE,
        }
    else:
        result["excluded_components"].append("rom_consistency: at least two positive ROM values per window required")

    phase_early, phase_late = _phase_consistency(rows, measurements or ())
    if phase_early is not None and phase_late is not None:
        components["movement_consistency"] = {
            "penalty": _clip01(phase_late - phase_early),
            "early_phase_dispersion": phase_early,
            "late_phase_dispersion": phase_late,
            "method": "mean pairwise total-variation distance of per-repetition phase proportions",
        }
    else:
        result["excluded_components"].append("movement_consistency: insufficient timestamped phase coverage")

    required = {"duration_slowdown", "rom_drop"}
    if not required.issubset(components) or len(components) < 3:
        result["components"] = components
        result["reason"] = "Duration, ROM, and at least one additional valid component are required."
        return result

    camera_penalties = [component["penalty"] for component in components.values()]
    camera_score = 100.0 * (1.0 - mean(camera_penalties))
    result["camera_score"] = round(camera_score, 2)
    result["components"] = components

    imu = _valid_imu_features(imu_features)
    if imu is not None:
        imu_penalties = [feature["penalty"] for feature in imu.values()]
        imu_score = 100.0 * (1.0 - mean(imu_penalties))
        result["experimental_imu_components"] = imu
        result["experimental_imu_score"] = round(imu_score, 2)
        result["score"] = round((camera_score + imu_score) / 2.0, 2)
        result["version"] = "camera_imu_experimental"
        result["interpretation"] = (
            "Experimental equal-modality performance retention; synchronization and calibration "
            "were explicitly declared by the caller. Not physiological fatigue."
        )
    else:
        result["score"] = round(camera_score, 2)
    result["status"] = "available"
    result["reason"] = None
    return result


def _valid_imu_features(features):
    """Gate exploratory IMU features on explicit comparable metadata and complete windows."""
    if not isinstance(features, dict):
        return None
    if features.get("time_alignment_verified") is not True or features.get("calibration_comparable") is not True:
        return None
    values = features.get("angular_velocity_magnitude", {})
    if not isinstance(values, dict):
        return None
    result = {}
    for sensor in ("bicep", "forearm"):
        sensor_values = values.get(sensor)
        if not isinstance(sensor_values, dict):
            return None
        early = _number(sensor_values.get("early_mean"), minimum=0)
        late = _number(sensor_values.get("late_mean"), minimum=0)
        if early is None or late is None or max(early, late) <= 0:
            return None
        result[sensor] = {
            "penalty": abs(late - early) / max(early, late),
            "early_mean_degrees_per_second": early,
            "late_mean_degrees_per_second": late,
        }
    return result
