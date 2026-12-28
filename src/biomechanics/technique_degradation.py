"""Descriptive technique-quality change across a recorded workout."""

from __future__ import annotations

from statistics import mean


def _interpret_tdi(value):
    if value is None:
        return "Insufficient data"
    if value <= 5:
        return "Stable technique (prototype band)"
    if value <= 15:
        return "Minor technique variation (prototype band)"
    if value <= 30:
        return "Noticeable technique degradation (prototype band)"
    return "Significant technique degradation (prototype band)"


def calculate_tdi(repetition_results):
    """Compare later FQS values with the mean of the first three scorable reps.

    TDI is a descriptive FQS drop and does not independently establish fatigue.
    """
    ordered = sorted(
        repetition_results,
        key=lambda row: (
            row.get("rep_number") if row.get("rep_number") is not None else float("inf"),
            row.get("rep_id") if row.get("rep_id") is not None else float("inf"),
        ),
    )
    scorable = [row for row in ordered if row.get("fqs") is not None]
    baseline_rows = scorable[:3]
    if len(baseline_rows) < 3:
        for row in ordered:
            row["tdi"] = None
        return {
            "status": "insufficient_data",
            "reason": "At least three scorable repetitions are required for the baseline.",
            "baseline_fqs": None,
            "session_tdi": None,
            "interpretation": _interpret_tdi(None),
            "repetitions_analyzed": len(scorable),
            "repetitions_excluded": len(ordered) - len(scorable),
            "data_coverage": len(scorable) / len(ordered) if ordered else 0.0,
            "baseline_repetition_numbers": [row.get("rep_number") for row in baseline_rows],
        }

    baseline = mean(float(row["fqs"]) for row in baseline_rows)
    later_ids = {id(row) for row in baseline_rows}
    later_tdi = []
    for row in ordered:
        score = row.get("fqs")
        if score is None or id(row) in later_ids:
            row["tdi"] = None
            continue
        value = max(0.0, min(100.0, baseline - float(score)))
        row["tdi"] = round(value, 2)
        later_tdi.append(value)

    session_tdi = round(mean(later_tdi), 2) if later_tdi else None
    return {
        "status": "available" if session_tdi is not None else "insufficient_data",
        "reason": None if session_tdi is not None else "No scorable repetitions follow the baseline.",
        "baseline_fqs": round(baseline, 2),
        "session_tdi": session_tdi,
        "interpretation": _interpret_tdi(session_tdi),
        "repetitions_analyzed": len(scorable),
        "repetitions_excluded": len(ordered) - len(scorable),
        "data_coverage": len(scorable) / len(ordered) if ordered else 0.0,
        "baseline_repetition_numbers": [row.get("rep_number") for row in baseline_rows],
    }
