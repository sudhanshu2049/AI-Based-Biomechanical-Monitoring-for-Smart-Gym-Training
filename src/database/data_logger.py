"""Schema-aware insert helpers for existing biomechanical database tables."""

import math
import unicodedata
from decimal import Decimal
from sqlalchemy import update

from .database import session_scope
from .models import get_table
from .queries import get_record_by_id, list_athletes


class DuplicateAthleteError(ValueError):
    """Raised when a normalized full name already belongs to a profile."""


class ProtectedDemoAthleteError(ValueError):
    """Raised when a test/demo profile is targeted for editing."""


_UNSET = object()


def _normalize_athlete_name(name):
    normalized = unicodedata.normalize("NFKC", " ".join(name.split()))
    return normalized.casefold()


def _validate_athlete_profile(athlete_name, age, height_cm, weight_kg):
    if not isinstance(athlete_name, str) or not athlete_name.strip():
        raise ValueError("athlete_name must be a non-empty string")
    if len(athlete_name.strip()) > 100:
        raise ValueError("athlete_name must be 100 characters or fewer")
    if age is not None and (
        isinstance(age, bool) or not isinstance(age, int) or age < 0 or age > 65535
    ):
        raise ValueError("age must be an integer from 0 to 65535 or None")
    for field_name, value in (("height_cm", height_cm), ("weight_kg", weight_kg)):
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float, Decimal))
            or not math.isfinite(float(value))
            or value <= 0
            or value > 999.99
        ):
            raise ValueError(f"{field_name} must be greater than 0 and at most 999.99, or None")


def _matching_athletes(athlete_name, *, exclude_athlete_id=None, session=None):
    normalized = _normalize_athlete_name(athlete_name)
    return [
        row for row in list_athletes(limit=None, session=session)
        if row.get("athlete_id") != exclude_athlete_id
        and _normalize_athlete_name(row.get("athlete_name") or "") == normalized
    ]


def _reject_demo_profile(athlete):
    return _normalize_athlete_name(athlete.get("athlete_name") or "") == "demo athlete"


def is_demo_athlete(athlete):
    """Identify the reserved Demo Athlete profile name without adding schema fields."""
    return _reject_demo_profile(athlete)

KNOWN_TABLES = (
    "athletes",
    "workout_sessions",
    "repetition_records",
    "biomechanical_measurements",
    "imu_sensor_data",
    "max30100_sensor_data",
    "imu_repetition_records",
    "technique_analysis",
)


def save_record(table_name, values, *, session=None):
    """Insert one row into an existing table and return its primary key tuple.

    ``values`` must use columns from the existing schema. The caller may pass
    an active SQLAlchemy Session to include the insert in a larger transaction.
    """
    if not isinstance(values, dict) or not values:
        raise ValueError("values must be a non-empty dictionary")
    table = get_table(table_name)
    unknown = set(values) - set(table.c.keys())
    if unknown:
        raise ValueError(f"Unknown column(s) for {table_name}: {', '.join(sorted(unknown))}")

    if session is not None:
        result = session.execute(table.insert().values(**values))
        return tuple(result.inserted_primary_key or ())

    with session_scope() as own_session:
        result = own_session.execute(table.insert().values(**values))
        return tuple(result.inserted_primary_key or ())


def create_athlete(
    athlete_name,
    *,
    age=None,
    height_cm=None,
    weight_kg=None,
    session=None,
):
    """Create an athlete profile and return its generated athlete_id tuple."""
    _validate_athlete_profile(athlete_name, age, height_cm, weight_kg)
    athlete_name = " ".join(athlete_name.split())
    duplicates = _matching_athletes(athlete_name, session=session)
    if duplicates:
        ids = ", ".join(str(row["athlete_id"]) for row in duplicates)
        raise DuplicateAthleteError(
            f"An athlete with this name already exists (athlete_id: {ids}). "
            "Select that profile or edit it instead of creating a duplicate."
        )
    return save_record(
        "athletes",
        {
            "athlete_name": athlete_name.strip(),
            "age": age,
            "height_cm": height_cm,
            "weight_kg": weight_kg,
        },
        session=session,
    )


def update_athlete(
    athlete_id,
    *,
    athlete_name=_UNSET,
    age=_UNSET,
    height_cm=_UNSET,
    weight_kg=_UNSET,
    session=None,
):
    """Update explicitly supplied fields of one existing non-demo athlete profile."""
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")
    current = get_record_by_id("athletes", athlete_id, session=session)
    if current is None:
        raise ValueError(f"athlete_id {athlete_id} does not exist")
    if _reject_demo_profile(current):
        raise ProtectedDemoAthleteError("Demo Athlete test profiles are protected from editing")

    values = {}
    new_name = current["athlete_name"] if athlete_name is _UNSET else athlete_name
    new_age = current.get("age") if age is _UNSET else age
    new_height = current.get("height_cm") if height_cm is _UNSET else height_cm
    new_weight = current.get("weight_kg") if weight_kg is _UNSET else weight_kg
    _validate_athlete_profile(new_name, new_age, new_height, new_weight)

    if athlete_name is not _UNSET:
        normalized_name = " ".join(athlete_name.split())
        duplicates = _matching_athletes(
            normalized_name,
            exclude_athlete_id=athlete_id,
            session=session,
        )
        if duplicates:
            ids = ", ".join(str(row["athlete_id"]) for row in duplicates)
            raise DuplicateAthleteError(
                f"Another profile already uses this name (athlete_id: {ids})."
            )
        values["athlete_name"] = normalized_name
    if age is not _UNSET:
        values["age"] = age
    if height_cm is not _UNSET:
        values["height_cm"] = height_cm
    if weight_kg is not _UNSET:
        values["weight_kg"] = weight_kg
    if not values:
        raise ValueError("Provide at least one profile field to update")
    return update_record("athletes", athlete_id, values, session=session)


def save_workout_session(values, *, session=None):
    if not isinstance(values, dict) or values.get("athlete_id") is None:
        raise ValueError("new workout sessions require an explicitly selected athlete_id")
    athlete_id = values["athlete_id"]
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")
    return save_record("workout_sessions", values, session=session)


def assign_workout_session_to_athlete(session_id, athlete_id):
    """Explicitly map one existing workout; migration never calls this."""
    if isinstance(session_id, bool) or not isinstance(session_id, int) or session_id <= 0:
        raise ValueError("session_id must be a positive integer")
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")
    return update_record(
        "workout_sessions", session_id, {"athlete_id": athlete_id}
    )


def save_repetition_record(values, *, session=None):
    return save_record("repetition_records", values, session=session)


def save_biomechanical_measurement(values, *, session=None):
    return save_record("biomechanical_measurements", values, session=session)


def save_imu_sensor_data(values, *, session=None):
    return save_record("imu_sensor_data", values, session=session)


def save_max30100_sensor_data(values, *, session=None):
    """Persist one validated optical sample in its dedicated sensor table."""
    if values.get("sensor_id") != "MAX30100":
        raise ValueError("sensor_id for MAX30100 data must be 'MAX30100'")
    for flag in ("valid", "heart_rate_valid", "spo2_valid"):
        if not isinstance(values.get(flag), bool):
            raise ValueError(f"{flag} must be a boolean")
    if values["valid"] != (values["heart_rate_valid"] and values["spo2_valid"]):
        raise ValueError("valid must match combined heart rate and SpO2 validity")
    timestamp_ms = values.get("timestamp_ms")
    if isinstance(timestamp_ms, bool) or not isinstance(timestamp_ms, int) or not 0 <= timestamp_ms < (1 << 32):
        raise ValueError("timestamp_ms must be an unsigned 32-bit integer")

    heart_rate = values.get("heart_rate_bpm")
    if values["heart_rate_valid"]:
        if (
            isinstance(heart_rate, bool)
            or not isinstance(heart_rate, (int, float, Decimal))
            or not math.isfinite(float(heart_rate))
            or not 30 <= float(heart_rate) <= 220
        ):
            raise ValueError("valid heart rate must be finite and between 30 and 220 bpm")
    elif heart_rate is not None:
        raise ValueError("invalid heart rate must be stored as None")

    spo2 = values.get("spo2_percent")
    if values["spo2_valid"]:
        if (
            isinstance(spo2, bool)
            or not isinstance(spo2, (int, float, Decimal))
            or not math.isfinite(float(spo2))
            or not float(spo2).is_integer()
            or not 70 <= float(spo2) <= 100
        ):
            raise ValueError("valid SpO2 must be an integer between 70 and 100 percent")
    elif spo2 is not None:
        raise ValueError("invalid SpO2 must be stored as None")
    return save_record("max30100_sensor_data", values, session=session)


def save_imu_repetition_record(values, *, session=None):
    """Insert a derived IMU repetition into the additive IMU analytics table."""
    if values.get("source_modality") != "imu":
        raise ValueError("source_modality for this table must be 'imu'")
    if values.get("is_valid") is not True:
        raise ValueError("invalid IMU repetition analytics cannot be persisted")
    return save_record("imu_repetition_records", values, session=session)


def save_technique_analysis(values, *, session=None):
    return save_record("technique_analysis", values, session=session)


def update_record(table_name, primary_key, values, *, id_column=None, session=None):
    """Update one existing row by its primary key and return affected rows."""
    if not isinstance(values, dict) or not values:
        raise ValueError("values must be a non-empty dictionary")
    table = get_table(table_name)
    if id_column is None:
        if len(table.primary_key.columns) != 1:
            raise ValueError(f"{table_name} must have a single-column primary key")
        id_column = next(iter(table.primary_key.columns)).name
    if id_column not in table.c:
        raise ValueError(f"Unknown key column for {table_name}: {id_column}")
    unknown = set(values) - set(table.c.keys())
    if unknown:
        raise ValueError(f"Unknown column(s) for {table_name}: {', '.join(sorted(unknown))}")

    statement = update(table).where(table.c[id_column] == primary_key).values(**values)
    if session is not None:
        return session.execute(statement).rowcount
    with session_scope() as own_session:
        return own_session.execute(statement).rowcount
