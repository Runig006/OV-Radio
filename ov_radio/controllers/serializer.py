from typing import Any

from sqlalchemy import inspect

from ov_radio.database.base import Entity


def serialize_model(model: Entity) -> dict[str, Any]:
    # Columns plus the relations the query loaded; unloaded ones are left out, never fetched
    state = inspect(model)
    values = {}
    for column_name in state.mapper.columns.keys():
        values[column_name] = getattr(model, column_name)
    for relationship in state.mapper.relationships:
        if relationship.key in state.unloaded:
            continue
        related = getattr(model, relationship.key)
        if isinstance(related, list):
            values[relationship.key] = serialize_models(related)
        elif related is None:
            values[relationship.key] = None
        else:
            values[relationship.key] = serialize_model(related)
    return values


def serialize_models(models: list[Entity]) -> list[dict[str, Any]]:
    result = []
    for model in models:
        result.append(serialize_model(model))
    return result
