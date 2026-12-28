"""Read helpers for tables in the configured database."""

from sqlalchemy import select

from .database import session_scope
from .models import get_table


def _validate_limit(limit):
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("limit must be a positive integer")


def _fetch_rows(statement, session=None):
    if session is not None:
        return [dict(row) for row in session.execute(statement).mappings().all()]
    with session_scope() as own_session:
        return [dict(row) for row in own_session.execute(statement).mappings().all()]


def _apply_order_and_limit(statement, table, limit, order_by, descending):
    if order_by is not None:
        if order_by not in table.c:
            raise ValueError(f"Unknown column for {table.name}: {order_by}")
        column = table.c[order_by]
        statement = statement.order_by(column.desc() if descending else column.asc())
    if limit is None:
        return statement
    _validate_limit(limit)
    return statement.limit(limit)


def get_records(
    table_name, filters=None, *, limit=100, order_by=None, descending=False, session=None
):
    """Return rows as dictionaries, optionally filtered by column equality."""
    table = get_table(table_name)
    statement = select(table)
    for column_name, value in (filters or {}).items():
        if column_name not in table.c:
            raise ValueError(f"Unknown column for {table_name}: {column_name}")
        statement = statement.where(table.c[column_name] == value)

    statement = _apply_order_and_limit(statement, table, limit, order_by, descending)
    return _fetch_rows(statement, session=session)


def get_record_by_id(table_name, record_id, *, id_column=None, session=None):
    """Fetch one row by its primary key (or an explicitly named key column)."""
    table = get_table(table_name)
    if id_column is None:
        if len(table.primary_key.columns) != 1:
            raise ValueError(f"{table_name} must have a single-column primary key; pass id_column")
        id_column = next(iter(table.primary_key.columns)).name
    if id_column not in table.c:
        raise ValueError(f"Unknown column for {table_name}: {id_column}")

    statement = select(table).where(table.c[id_column] == record_id).limit(1)
    if session is not None:
        row = session.execute(statement).mappings().first()
    else:
        with session_scope() as own_session:
            row = own_session.execute(statement).mappings().first()
    return dict(row) if row is not None else None


def get_workout_sessions(*, limit=100, order_by=None, descending=False, session=None):
    return get_records(
        "workout_sessions", limit=limit, order_by=order_by, descending=descending, session=session
    )


def get_repetition_records(filters=None, *, limit=100, order_by=None, descending=False, session=None):
    return get_records(
        "repetition_records", filters, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_biomechanical_measurements(
    filters=None, *, limit=100, order_by=None, descending=False, session=None
):
    return get_records(
        "biomechanical_measurements", filters, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_imu_sensor_data(
    filters=None, *, limit=100, order_by=None, descending=False, session=None
):
    return get_records(
        "imu_sensor_data", filters, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_max30100_sensor_data(
    filters=None, *, limit=100, order_by="recorded_at", descending=False, session=None
):
    """Read raw MAX30100 estimates from the additive optical sensor table."""
    return get_records(
        "max30100_sensor_data", filters, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_imu_repetition_records(
    filters=None, *, limit=100, order_by="rep_number", descending=False, session=None
):
    """Read derived IMU repetition summaries from the Stage 7 table."""
    return get_records(
        "imu_repetition_records", filters, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_imu_repetition_record_by_session_rep(session_id, rep_number, *, session=None):
    rows = get_imu_repetition_records(
        {"session_id": session_id, "rep_number": rep_number},
        limit=1,
        session=session,
    )
    return rows[0] if rows else None


def get_technique_analysis(filters=None, *, limit=100, order_by=None, descending=False):
    return get_records("technique_analysis", filters, limit=limit, order_by=order_by, descending=descending)


def list_athletes(*, limit=None, order_by="athlete_name", descending=False, session=None):
    return get_records(
        "athletes", limit=limit, order_by=order_by, descending=descending, session=session
    )


def _validate_athlete_id(athlete_id):
    if isinstance(athlete_id, bool) or not isinstance(athlete_id, int) or athlete_id <= 0:
        raise ValueError("athlete_id must be a positive integer")


def get_sessions_by_athlete(
    athlete_id, *, limit=None, order_by="start_time", descending=True, session=None
):
    _validate_athlete_id(athlete_id)
    sessions = get_table("workout_sessions")
    statement = select(sessions).where(sessions.c.athlete_id == athlete_id)
    statement = _apply_order_and_limit(statement, sessions, limit, order_by, descending)
    return _fetch_rows(statement, session=session)


def _get_child_records_by_athlete(
    child_table_name, athlete_id, *, limit=None, order_by="recorded_at", descending=False, session=None
):
    _validate_athlete_id(athlete_id)
    child = get_table(child_table_name)
    sessions = get_table("workout_sessions")
    statement = select(child).join(
        sessions, child.c.session_id == sessions.c.session_id
    ).where(sessions.c.athlete_id == athlete_id)
    statement = _apply_order_and_limit(statement, child, limit, order_by, descending)
    return _fetch_rows(statement, session=session)


def get_repetitions_by_athlete(
    athlete_id, *, limit=None, order_by="recorded_at", descending=False, session=None
):
    return _get_child_records_by_athlete(
        "repetition_records", athlete_id, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_biomechanical_measurements_by_athlete(
    athlete_id, *, limit=None, order_by="recorded_at", descending=False, session=None
):
    return _get_child_records_by_athlete(
        "biomechanical_measurements", athlete_id, limit=limit, order_by=order_by,
        descending=descending, session=session
    )


def get_imu_repetition_records_by_athlete(
    athlete_id,
    *,
    session_ids=None,
    arm=None,
    measurement_status=None,
    limit=None,
    order_by="recorded_at",
    descending=True,
    session=None,
):
    """Read IMU repetition analytics scoped to both athlete and owning session."""
    _validate_athlete_id(athlete_id)
    imu_reps = get_table("imu_repetition_records")
    sessions = get_table("workout_sessions")
    statement = select(imu_reps).join(
        sessions,
        (imu_reps.c.session_id == sessions.c.session_id)
        & (imu_reps.c.athlete_id == sessions.c.athlete_id)
        & (imu_reps.c.arm == sessions.c.selected_arm),
    ).where(
        imu_reps.c.athlete_id == athlete_id,
        sessions.c.athlete_id == athlete_id,
    )
    if session_ids is not None:
        if not isinstance(session_ids, (list, tuple, set)):
            raise ValueError("session_ids must be a list, tuple, or set")
        if not session_ids:
            return []
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in session_ids):
            raise ValueError("session_ids must contain positive integers")
        statement = statement.where(imu_reps.c.session_id.in_(session_ids))
    if arm is not None:
        if arm not in ("left", "right"):
            raise ValueError("arm must be 'left' or 'right'")
        statement = statement.where(imu_reps.c.arm == arm)
    if measurement_status is not None:
        statement = statement.where(imu_reps.c.measurement_status == measurement_status)
    statement = _apply_order_and_limit(statement, imu_reps, limit, order_by, descending)
    return _fetch_rows(statement, session=session)
