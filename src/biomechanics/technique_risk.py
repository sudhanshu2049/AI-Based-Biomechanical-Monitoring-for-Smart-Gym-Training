"""Experimental, descriptive technique-risk signals; not a prediction model."""

from __future__ import annotations

from statistics import mean, pstdev

from src.biomechanics.fatigue_adaptation import _number, _ordered, _phase_consistency, _clip01


WINDOW_REPETITIONS = 3
DURATION_CV_CHANGE_SCALE = 0.25  # engineering normalization, not a validated limit
MIN_WINDOW_COVERAGE = 2


def _values(rows, key, *, minimum=None, maximum=None):
    return [
        value for value in (_number(row.get(key), minimum=minimum, maximum=maximum) for row in rows)
        if value is not None
    ]


def _cv(values):
    if len(values) < 2:
        return None
    center = mean(values)
    return pstdev(values) / center if center > 0 else None


def _compare_windows(prior, recent, measurements):
    factors = {}
    prior_rom = _values(prior, "rom", minimum=0)
    recent_rom = _values(recent, "rom", minimum=0)
    prior_duration = _values(prior, "duration_seconds", minimum=1e-9)
    recent_duration = _values(recent, "duration_seconds", minimum=1e-9)
    prior_fqs = _values(prior, "fqs", minimum=0, maximum=100)
    recent_fqs = _values(recent, "fqs", minimum=0, maximum=100)

    if len(prior_rom) >= MIN_WINDOW_COVERAGE and len(recent_rom) >= MIN_WINDOW_COVERAGE:
        prior_mean, recent_mean = mean(prior_rom), mean(recent_rom)
        if prior_mean > 0:
            factors["rom_reduction"] = {
                "value": _clip01((prior_mean - recent_mean) / prior_mean),
                "prior_mean_degrees": prior_mean,
                "recent_mean_degrees": recent_mean,
            }

    if len(prior_duration) >= MIN_WINDOW_COVERAGE and len(recent_duration) >= MIN_WINDOW_COVERAGE:
        prior_cv, recent_cv = _cv(prior_duration), _cv(recent_duration)
        if prior_cv is not None and recent_cv is not None:
            factors["duration_variation"] = {
                "value": _clip01((recent_cv - prior_cv) / DURATION_CV_CHANGE_SCALE),
                "prior_duration_cv": prior_cv,
                "recent_duration_cv": recent_cv,
                "normalization_scale": DURATION_CV_CHANGE_SCALE,
            }

    if len(prior_fqs) >= MIN_WINDOW_COVERAGE and len(recent_fqs) >= MIN_WINDOW_COVERAGE:
        prior_mean, recent_mean = mean(prior_fqs), mean(recent_fqs)
        factors["fqs_deterioration"] = {
            "value": _clip01((prior_mean - recent_mean) / 100.0),
            "prior_mean": prior_mean,
            "recent_mean": recent_mean,
        }

    # Existing FAS helper computes phase-proportion dispersion in 3-rep windows.
    prior_recent = prior + recent
    prior_dispersion, recent_dispersion = _phase_consistency(prior_recent, measurements)
    if prior_dispersion is not None and recent_dispersion is not None:
        factors["movement_phase_inconsistency"] = {
            "value": _clip01(recent_dispersion - prior_dispersion),
            "prior_dispersion": prior_dispersion,
            "recent_dispersion": recent_dispersion,
        }

    required = {"rom_reduction", "duration_variation"}
    if not required.issubset(factors) or len(factors) < 3:
        return {
            "score": None,
            "status": "insufficient_data",
            "factors": factors,
            "reason": (
                "Requires at least two valid ROM and duration values in each 3-repetition "
                "window plus one additional valid factor (FQS or movement-phase consistency)."
            ),
        }

    score = 100.0 * mean(item["value"] for item in factors.values())
    return {
        "score": round(score, 2),
        "status": "available_experimental",
        "factors": factors,
        "reason": None,
    }


def calculate_technique_risk_indicator(repetitions, measurements=()):
    """Summarize recent camera deterioration patterns and their rolling trend.

    This indicator is not a probability, trained prediction, diagnosis, or a
    statement that technique failure will occur. It needs six repetitions and
    compares the preceding three against the most recent three. Trend points
    use successive six-repetition rolling windows.
    """
    rows = _ordered(repetitions or ())
    result = {
        "score": None,
        "status": "insufficient_data",
        "name": "Experimental Technique Risk Indicator",
        "version": "experimental_camera_only",
        "interpretation": "Observed recent performance-pattern index; not a future-failure prediction.",
        "repetition_count": len(rows),
        "prior_rep_numbers": [],
        "recent_rep_numbers": [],
        "factors": {},
        "trend": [],
        "reason": None,
    }
    if len(rows) < WINDOW_REPETITIONS * 2:
        result["reason"] = "At least six repetitions are required for a preceding-versus-recent comparison."
        return result

    # Moving six-repetition windows make the trend meaningful as more reps accrue.
    for end in range(WINDOW_REPETITIONS * 2, len(rows) + 1):
        window = rows[end - WINDOW_REPETITIONS * 2:end]
        comparison = _compare_windows(
            window[:WINDOW_REPETITIONS],
            window[WINDOW_REPETITIONS:],
            measurements or (),
        )
        if comparison["score"] is not None:
            result["trend"].append({
                "through_rep_number": window[-1].get("rep_number"),
                "score": comparison["score"],
            })

    prior, recent = rows[-2 * WINDOW_REPETITIONS:-WINDOW_REPETITIONS], rows[-WINDOW_REPETITIONS:]
    latest = _compare_windows(prior, recent, measurements or ())
    result.update(latest)
    result["name"] = "Experimental Technique Risk Indicator"
    result["version"] = "experimental_camera_only"
    result["interpretation"] = "Observed recent performance-pattern index; not a future-failure prediction."
    result["repetition_count"] = len(rows)
    result["prior_rep_numbers"] = [row.get("rep_number") for row in prior]
    result["recent_rep_numbers"] = [row.get("rep_number") for row in recent]
    result["trend"] = result.get("trend", [])
    return result
