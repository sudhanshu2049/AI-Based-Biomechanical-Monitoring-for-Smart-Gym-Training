"""Idempotently add athletes and an optional athlete link to workout sessions.

This migration never updates or removes existing workout rows. The new
workout_sessions.athlete_id column is nullable, so all current sessions remain
unassigned. MySQL DDL commits implicitly; each additive step is safe to rerun.
"""

from sqlalchemy import inspect, text

from ..database import engine


ATHLETES_DDL = """
CREATE TABLE athletes (
    athlete_id BIGINT NOT NULL AUTO_INCREMENT,
    athlete_name VARCHAR(100) NOT NULL,
    age SMALLINT UNSIGNED NULL,
    height_cm DECIMAL(5, 2) NULL,
    weight_kg DECIMAL(5, 2) NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (athlete_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def _has_athlete_fk(inspector):
    for foreign_key in inspector.get_foreign_keys("workout_sessions"):
        if foreign_key.get("constrained_columns") == ["athlete_id"]:
            matches = (
                foreign_key.get("referred_table") == "athletes"
                and foreign_key.get("referred_columns") == ["athlete_id"]
            )
            if not matches:
                raise RuntimeError(
                    "workout_sessions.athlete_id already has a foreign key to a different target"
                )
            return True
    return False


def upgrade(bind=engine):
    """Apply the additive athlete migration and refresh reflected models."""
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())
    if "workout_sessions" not in tables:
        raise RuntimeError("Required table workout_sessions does not exist")

    if "athletes" not in tables:
        with bind.begin() as connection:
            connection.execute(text(ATHLETES_DDL))

    inspector = inspect(bind)
    athlete_columns = {column["name"]: column for column in inspector.get_columns("athletes")}
    required_athlete_columns = {
        "athlete_id", "athlete_name", "age", "height_cm", "weight_kg", "created_at"
    }
    if not required_athlete_columns.issubset(athlete_columns):
        missing = sorted(required_athlete_columns - set(athlete_columns))
        raise RuntimeError(
            "Existing athletes table is missing required columns: " + ", ".join(missing)
        )
    if inspector.get_pk_constraint("athletes").get("constrained_columns") != ["athlete_id"]:
        raise RuntimeError("Existing athletes table must use athlete_id as its primary key")

    session_columns = {column["name"]: column for column in inspector.get_columns("workout_sessions")}
    if "athlete_id" not in session_columns:
        with bind.begin() as connection:
            connection.execute(
                text("ALTER TABLE workout_sessions ADD COLUMN athlete_id BIGINT NULL")
            )
    elif not session_columns["athlete_id"]["nullable"]:
        raise RuntimeError(
            "Existing workout_sessions.athlete_id is NOT NULL; refusing to alter it"
        )

    inspector = inspect(bind)
    indexes = inspector.get_indexes("workout_sessions")
    has_athlete_index = any(
        "athlete_id" in (index.get("column_names") or []) for index in indexes
    )
    if not has_athlete_index:
        with bind.begin() as connection:
            connection.execute(
                text("CREATE INDEX ix_workout_sessions_athlete_id "
                     "ON workout_sessions (athlete_id)")
            )

    inspector = inspect(bind)
    if not _has_athlete_fk(inspector):
        with bind.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE workout_sessions "
                    "ADD CONSTRAINT fk_workout_sessions_athlete_id "
                    "FOREIGN KEY (athlete_id) REFERENCES athletes (athlete_id) "
                    "ON UPDATE CASCADE ON DELETE SET NULL"
                )
            )

    # Refresh the reflected model registry after the schema has changed.
    from ..models import reflect_models

    reflect_models(refresh=True)
    return True


if __name__ == "__main__":
    upgrade()
    print("Athlete migration applied; existing workout sessions remain unassigned.")
