"""Shared calculations for analytics services."""

from datetime import date, datetime
from statistics import mean


def validate_athlete_id(athlete_id):
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")


def validate_session_id(session_id):
    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise ValueError("session_id must be a positive integer")


def average(values):
    values = [float(value) for value in values if value is not None]
    return mean(values) if values else None


def numeric_stats(values):
    values = [float(value) for value in values if value is not None]
    if not values:
        return {"average": None, "minimum": None, "maximum": None, "count": 0}
    return {
        "average": mean(values),
        "minimum": min(values),
        "maximum": max(values),
        "count": len(values),
    }


def session_duration_seconds(session_row):
    duration = session_row.get("duration_seconds")
    if duration is not None:
        return float(duration)
    started, ended = session_row.get("start_time"), session_row.get("end_time")
    if isinstance(started, datetime) and isinstance(ended, datetime):
        return max(0.0, (ended - started).total_seconds())
    return None


def date_in_range(value, start_date=None, end_date=None):
    """Inclusive filtering; date bounds compare calendar dates, datetime bounds exact times."""
    if value is None:
        return start_date is None and end_date is None
    if isinstance(value, datetime):
        comparable = value
    elif isinstance(value, date):
        comparable = value
    else:
        return False

    for bound, is_start in ((start_date, True), (end_date, False)):
        if bound is None:
            continue
        if not isinstance(bound, (date, datetime)):
            raise TypeError("date range bounds must be date or datetime values")
        candidate = comparable
        if isinstance(bound, datetime) and isinstance(candidate, date) and not isinstance(candidate, datetime):
            candidate = datetime.combine(candidate, datetime.min.time())
        if isinstance(bound, date) and not isinstance(bound, datetime) and isinstance(candidate, datetime):
            candidate = candidate.date()
        if is_start and candidate < bound:
            return False
        if not is_start and candidate > bound:
            return False
    return True


def movement_phase_distribution(measurements):
    phases = {}
    for row in measurements:
        phase = row.get("movement_phase")
        if phase is not None:
            phases[phase] = phases.get(phase, 0) + 1
    total = sum(phases.values())
    return {
        phase: {"count": count, "percentage": (100.0 * count / total) if total else 0.0}
        for phase, count in sorted(phases.items())
    }
