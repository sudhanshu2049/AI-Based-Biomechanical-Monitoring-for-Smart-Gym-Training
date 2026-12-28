"""Transparent heuristic Form Quality Score for recorded bicep curls."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import median, pstdev

import yaml


DEFAULT_CONFIG = {
    "target_rom_degrees": 60.0,
    "incomplete_rom_fraction": 0.80,
    "shoulder_issue_excursion_degrees": 15.0,
    "shoulder_zero_score_excursion_degrees": 30.0,
    "minimum_shoulder_samples": 3,
    "minimum_tempo_repetitions": 3,
    "inconsistent_tempo_cv": 0.25,
    "tempo_deviation_scale": 1.0,
    "fqs_weights": {"rom": 0.50, "shoulder": 0.30, "tempo": 0.20},
}


@lru_cache(maxsize=1)
def load_bicep_curl_config():
    """Load scoring thresholds from config.yaml with safe prototype defaults."""
    config_path = Path(__file__).resolve().parents[2] / "config.yaml"
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            root = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError):
        root = {}
    supplied = (root.get("biomechanics") or {}).get("bicep_curl") or {}
    config = dict(DEFAULT_CONFIG)
    config.update({key: value for key, value in supplied.items() if key != "fqs_weights"})
    config["fqs_weights"] = {**DEFAULT_CONFIG["fqs_weights"], **supplied.get("fqs_weights", {})}
    _validate_config(config)
    return config


def _validate_config(config):
    positive = (
        "target_rom_degrees",
        "shoulder_issue_excursion_degrees",
        "shoulder_zero_score_excursion_degrees",
        "minimum_shoulder_samples",
        "minimum_tempo_repetitions",
        "tempo_deviation_scale",
    )
    for key in positive:
        value = config[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"biomechanics.bicep_curl.{key} must be greater than zero")
    for key in ("minimum_shoulder_samples", "minimum_tempo_repetitions"):
        if isinstance(config[key], bool) or not isinstance(config[key], int):
            raise ValueError(f"biomechanics.bicep_curl.{key} must be an integer")
    if not math.isfinite(config["incomplete_rom_fraction"]) or not 0 < config["incomplete_rom_fraction"] <= 1:
        raise ValueError("incomplete_rom_fraction must be in (0, 1]")
    if not math.isfinite(config["inconsistent_tempo_cv"]) or not 0 <= config["inconsistent_tempo_cv"]:
        raise ValueError("inconsistent_tempo_cv cannot be negative")
    weights = config["fqs_weights"]
    if set(weights) != {"rom", "shoulder", "tempo"} or any(
        not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0
        for value in weights.values()
    ):
        raise ValueError("fqs_weights must define nonnegative rom, shoulder and tempo weights")
    if not math.isclose(sum(weights.values()), 1.0, rel_tol=0, abs_tol=1e-6):
        raise ValueError("fqs_weights must sum to 1.0")


def _finite_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _interpret_fqs(score):
    if score is None:
        return "Insufficient data"
    if score >= 90:
        return "Excellent (prototype band)"
    if score >= 80:
        return "Good (prototype band)"
    if score >= 70:
        return "Needs Improvement (prototype band)"
    return "Poor (prototype band)"


def _rep_key(repetition, index):
    return repetition.get("rep_id", repetition.get("rep_number", index))


def associate_measurements_to_repetitions(repetitions, measurements):
    """Assign each timestamped sample to at most one duration-derived rep window.

    Repetition records have no measurement foreign key. The returned quality is
    therefore explicitly approximate and based only on timestamp-window fit.
    """
    assigned = { _rep_key(rep, i): [] for i, rep in enumerate(repetitions) }
    windows = []
    for index, rep in enumerate(repetitions):
        key = _rep_key(rep, index)
        end = rep.get("recorded_at")
        duration = _finite_number(rep.get("duration_seconds"))
        if not isinstance(end, datetime) or duration is None or duration <= 0:
            continue
        start = end - timedelta(seconds=duration)
        windows.append((key, start, end, duration))

    for measurement in measurements:
        stamp = measurement.get("recorded_at")
        if not isinstance(stamp, datetime):
            continue
        value = _finite_number(measurement.get("shoulder_angle"))
        if value is None:
            continue
        candidates = [row for row in windows if row[1] <= stamp <= row[2]]
        if not candidates:
            continue
        # At shared/overlapping boundaries, attach to the closest rep midpoint.
        key, _, _, _ = min(
            candidates,
            key=lambda row: abs((stamp - (row[1] + (row[2] - row[1]) / 2)).total_seconds()),
        )
        assigned[key].append(measurement)
    return assigned


def _tempo_statistics(repetitions, config):
    durations = [
        value for value in (_finite_number(rep.get("duration_seconds")) for rep in repetitions)
        if value is not None and value > 0
    ]
    if len(durations) < config["minimum_tempo_repetitions"]:
        return {"median_seconds": None, "cv": None, "consistent": None, "count": len(durations)}
    mean_duration = sum(durations) / len(durations)
    cv = pstdev(durations) / mean_duration if mean_duration > 0 else None
    return {
        "median_seconds": median(durations),
        "cv": cv,
        "consistent": cv < config["inconsistent_tempo_cv"],
        "count": len(durations),
    }


def score_repetition(
    repetition,
    shoulder_measurements,
    *,
    tempo_statistics,
    config=None,
    index=0,
):
    """Return measured components, coverage, a weighted FQS, and evidence-based issues."""
    config = config or load_bicep_curl_config()
    _validate_config(config)
    rep_key = _rep_key(repetition, index)
    rom = _finite_number(repetition.get("rom"))
    duration = _finite_number(repetition.get("duration_seconds"))
    shoulder_values = [
        value for value in (
            _finite_number(row.get("shoulder_angle")) for row in shoulder_measurements
        ) if value is not None
    ]
    weights = config["fqs_weights"]
    components = {
        "rom": {"score": None, "measured_rom_degrees": rom, "weight": weights["rom"]},
        "shoulder": {
            "score": None,
            "excursion_degrees": None,
            "valid_samples": len(shoulder_values),
            "weight": weights["shoulder"],
        },
        "tempo": {
            "score": None,
            "duration_seconds": duration,
            "median_duration_seconds": tempo_statistics.get("median_seconds"),
            "weight": weights["tempo"],
        },
    }
    issues = []
    if rom is not None and rom >= 0:
        components["rom"]["score"] = min(100.0, 100.0 * rom / config["target_rom_degrees"])
        threshold = config["target_rom_degrees"] * config["incomplete_rom_fraction"]
        if rom < threshold:
            issues.append({
                "code": "incomplete_rom",
                "label": "Incomplete ROM",
                "measured": rom,
                "unit": "degrees",
                "threshold": threshold,
                "comparison": "below",
            })

    if len(shoulder_values) >= config["minimum_shoulder_samples"]:
        excursion = max(shoulder_values) - min(shoulder_values)
        shoulder_score = max(
            0.0,
            100.0 * (1.0 - excursion / config["shoulder_zero_score_excursion_degrees"]),
        )
        components["shoulder"].update({
            "score": shoulder_score,
            "excursion_degrees": excursion,
            "minimum_angle_degrees": min(shoulder_values),
            "maximum_angle_degrees": max(shoulder_values),
        })
        threshold = config["shoulder_issue_excursion_degrees"]
        if excursion >= threshold:
            issues.append({
                "code": "possible_shoulder_compensation",
                "label": "Possible shoulder compensation",
                "measured": excursion,
                "unit": "degrees excursion",
                "threshold": threshold,
                "comparison": "at least",
                "evidence": "Shoulder-angle excursion only; this does not establish torso swinging.",
            })

    median_duration = tempo_statistics.get("median_seconds")
    if duration is not None and duration > 0 and median_duration and median_duration > 0:
        relative_deviation = abs(duration - median_duration) / median_duration
        tempo_score = max(
            0.0,
            100.0 * (1.0 - relative_deviation / config["tempo_deviation_scale"]),
        )
        components["tempo"]["score"] = tempo_score
        components["tempo"]["relative_deviation"] = relative_deviation

    available_weight = sum(
        component["weight"] for component in components.values() if component["score"] is not None
    )
    score = None
    if components["rom"]["score"] is not None and available_weight >= 0.70:
        score = sum(
            component["score"] * component["weight"]
            for component in components.values() if component["score"] is not None
        ) / available_weight
    if score is not None:
        score = round(max(0.0, min(100.0, score)), 2)

    if score is None:
        classification = "Insufficient data"
    elif issues:
        classification = "Technique issue observed"
    else:
        classification = "Stable recorded movement"
    association_quality = (
        "good" if len(shoulder_values) >= config["minimum_shoulder_samples"]
        else "limited" if shoulder_values else "unavailable"
    )
    return {
        "rep_id": repetition.get("rep_id"),
        "rep_number": repetition.get("rep_number"),
        "fqs": score,
        "interpretation": _interpret_fqs(score),
        "components": components,
        "coverage": {"weight": round(available_weight, 3), "percentage": round(available_weight * 100, 1)},
        "shoulder_association": {
            "quality": association_quality,
            "valid_sample_count": len(shoulder_values),
            "method": "approximate duration-derived timestamp window",
        },
        "issues": issues,
        "classification": classification,
        "duration_seconds": duration,
        "stored_duration_seconds": repetition.get("_stored_duration_seconds", duration),
        "duration_source": repetition.get("_duration_source", "stored_record"),
    }


def analyze_repetition_set(repetitions, measurements, *, config=None):
    """Score ordered repetitions and return their per-repetition FQS results."""
    config = config or load_bicep_curl_config()
    ordered = sorted(
        repetitions,
        key=lambda rep: (
            rep.get("rep_number") if rep.get("rep_number") is not None else float("inf"),
            rep.get("rep_id") if rep.get("rep_id") is not None else float("inf"),
        ),
    )
    associated = associate_measurements_to_repetitions(ordered, measurements)
    tempo = _tempo_statistics(ordered, config)
    results = []
    for index, rep in enumerate(ordered):
        key = _rep_key(rep, index)
        result = score_repetition(
            rep,
            associated.get(key, ()),
            tempo_statistics=tempo,
            config=config,
            index=index,
        )
        results.append(result)
    session_issues = []
    if tempo["cv"] is not None and not tempo["consistent"]:
        session_issues.append({
            "code": "inconsistent_tempo",
            "level": "session",
            "label": "Inconsistent session tempo",
            "measured": tempo["cv"],
            "unit": "coefficient of variation",
            "threshold": config["inconsistent_tempo_cv"],
            "comparison": "at least",
        })
    return {
        "repetitions": results,
        "tempo_statistics": tempo,
        "session_issues": session_issues,
    }
