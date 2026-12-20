from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
import json
import math
from typing import Any

from .base import ObservationRecord


def serialize(value: Any) -> dict[str, Any]:
    """Serialize a Python value to a dict with value_type and the active column."""
    match value:
        case None:
            return {"value_type": "null"}
        case bool():
            # bool must come before int: bool is a subclass of int in Python
            return {"value_type": "bool", "value_bool": int(value)}
        case int():
            return {"value_type": "int", "value_int": value}
        case float() if math.isnan(value) or math.isinf(value):
            # NaN and Inf are not representable in the DB; treat as null
            return {"value_type": "null"}
        case float():
            return {"value_type": "float", "value_float": value}
        case str():
            return {"value_type": "str", "value_str": value}
        case datetime():
            dt = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
            return {"value_type": "datetime", "value_datetime": dt.isoformat()}
        case date():
            return {"value_type": "date", "value_date": value.isoformat()}
        case time():
            return {"value_type": "time", "value_time": value.isoformat()}
        case timedelta():
            return {"value_type": "timedelta", "value_float": value.total_seconds()}
        case list() | dict():
            return {"value_type": "json", "value_json": json.dumps(value, default=str)}
        case _:
            return {"value_type": "json", "value_json": json.dumps(str(value))}


def deserialize(record: ObservationRecord) -> Any:
    """Return the Python value held by a stored observation.

    Date and time values stay ISO 8601 strings and a timedelta is returned as
    total seconds, so the result can be put straight into a JSON response.
    """
    match record.value_type:
        case "str":
            return record.value_str
        case "int":
            return record.value_int
        case "float" | "timedelta":
            return record.value_float
        case "bool":
            return None if record.value_bool is None else bool(record.value_bool)
        case "datetime":
            return record.value_datetime
        case "date":
            return record.value_date
        case "time":
            return record.value_time
        case "json":
            return None if record.value_json is None else json.loads(record.value_json)
        case _:
            return None


def values_equal(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Return True if two serialized observations represent the same value."""
    if a.get("value_type") != b.get("value_type"):
        return False
    col = _active_column(a["value_type"])
    if col is None:
        return True  # both null
    return a.get(col) == b.get(col)


def _active_column(value_type: str) -> str | None:
    return {
        "null": None,
        "str": "value_str",
        "int": "value_int",
        "float": "value_float",
        "bool": "value_bool",
        "datetime": "value_datetime",
        "date": "value_date",
        "time": "value_time",
        "timedelta": "value_float",  # stored as total seconds in value_float
        "json": "value_json",
    }.get(value_type)
