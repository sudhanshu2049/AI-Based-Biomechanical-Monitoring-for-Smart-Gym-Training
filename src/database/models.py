"""SQLAlchemy mappings reflected from the existing MySQL schema.

No tables are created or altered here. Model classes are generated from the
tables that already exist in the configured database.
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import registry

from .database import engine

mapper_registry = registry()
metadata: MetaData = mapper_registry.metadata
_models = {}


def reflect_models(refresh=False):
    """Reflect existing tables and return ``{table_name: model_class}``."""
    if _models and not refresh:
        return dict(_models)

    mapper_registry.dispose()
    metadata.clear()
    _models.clear()
    metadata.reflect(bind=engine)
    for table in metadata.sorted_tables:
        # SQLAlchemy ORM requires a primary key; keep keyless tables available
        # through get_table() for Core inserts and selects.
        if not table.primary_key.columns:
            continue
        model = type(_class_name(table.name), (), {"__table__": table})
        mapper_registry.map_imperatively(model, table)
        _models[table.name] = model
    return dict(_models)


def get_model(table_name):
    """Get a mapped class for an existing table, reflecting on first use."""
    models = reflect_models()
    try:
        return models[table_name]
    except KeyError as exc:
        raise KeyError(f"Table {table_name!r} does not exist in the database") from exc


def _class_name(table_name):
    return "".join(part.capitalize() for part in table_name.split("_"))


def get_table(table_name):
    """Get a reflected SQLAlchemy Table for an existing table."""
    reflect_models()
    try:
        return metadata.tables[table_name]
    except KeyError as exc:
        raise KeyError(f"Table {table_name!r} does not exist in the database") from exc
