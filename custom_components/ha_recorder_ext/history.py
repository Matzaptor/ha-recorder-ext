"""Read the recorded history of one entity field as validity intervals.

The storage keeps one row per value with the time it was first and last
observed. A value stays valid until the next one is first observed, which is
how Home Assistant itself reads a state, so the end of an interval is the start
of the next one and the last interval ends where the requested range ends.

This module holds no Home Assistant code: it only walks the rows a storage
backend returns, a page at a time, so memory stays constant however long the
range is.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
import json
import math
from typing import Any
import uuid

from .storage.base import StorageBackend
from .storage.serialization import deserialize

# Rows requested from the storage per query while walking a range.
PAGE_SIZE = 2000

# Distinct values whose time is tracked for the summary of a non-numeric
# field, and how many of them (the longest) the summary reports.
MAX_TRACKED_VALUES = 1000
MAX_REPORTED_VALUES = 50

# Values that carry no reading: a numeric field is still numeric when it was
# sometimes one of these.
_MISSING_STATES = frozenset({"unknown", "unavailable"})

_SECONDS_DECIMALS = 3
_AVERAGE_DECIMALS = 6


@dataclass(frozen=True)
class HistoryItem:
    """One value and the interval during which it was valid."""

    start: datetime
    end: datetime
    value: Any

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass(frozen=True)
class HistoryResult:
    """One page of items plus figures about the whole range."""

    items: list[HistoryItem]
    # Items in the whole range, not only in this page.
    total: int
    # Start of the first item left out of this page; None on the last page.
    next_start: datetime | None
    summary: dict[str, Any]


async def read_history(
    backend: StorageBackend,
    entity_pk: uuid.UUID,
    field_name: str,
    start: datetime,
    end: datetime,
    limit: int,
) -> HistoryResult:
    """Return the first `limit` items of [start, end) and the summary of all of them.

    `start` and `end` must be timezone-aware and `end` must be after `start`.
    """
    items: list[HistoryItem] = []
    total = 0
    next_start: datetime | None = None
    summary = _SummaryBuilder()

    async for item in _iter_items(backend, entity_pk, field_name, start, end):
        total += 1
        summary.add(item)
        if total <= limit:
            items.append(item)
        elif next_start is None:
            next_start = item.start

    return HistoryResult(
        items=items, total=total, next_start=next_start, summary=summary.build()
    )


async def _iter_items(
    backend: StorageBackend,
    entity_pk: uuid.UUID,
    field_name: str,
    start: datetime,
    end: datetime,
) -> AsyncIterator[HistoryItem]:
    """Yield the items of [start, end) oldest first.

    The value in effect at `start` comes first, clipped to `start`. Nothing is
    yielded for the time before the field was first recorded. Consecutive rows
    with the same value, which an import can leave at a chunk boundary, are
    merged into one item.
    """
    pending = await backend.get_observation_at(entity_pk, field_name, start)
    pending_start = start if pending is None else max(pending.first_seen, start)
    pending_value = None if pending is None else deserialize(pending)

    after = start
    while True:
        rows = await backend.list_observations(
            entity_pk, field_name, after, end, PAGE_SIZE
        )
        for row in rows:
            value = deserialize(row)
            if (
                pending is not None
                and row.value_type == pending.value_type
                and value == pending_value
            ):
                continue
            if pending is not None:
                yield HistoryItem(pending_start, row.first_seen, pending_value)
            pending, pending_start, pending_value = row, row.first_seen, value
        if len(rows) < PAGE_SIZE:
            break
        after = rows[-1].first_seen

    if pending is not None:
        yield HistoryItem(pending_start, end, pending_value)


def _as_number(value: Any) -> float | None:
    """Return a stored value as a finite number, or None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        if "_" in value:
            # float() accepts digit separators, which no sensor reports
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value in _MISSING_STATES)


def _value_key(value: Any) -> str:
    """Return the name a value goes by in the time-per-value summary."""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, default=str)


@dataclass
class _SummaryBuilder:
    """Fold the items of a range into figures, one item at a time."""

    has_items: bool = False
    first: Any = None
    last: Any = None
    # A field is numeric when every value is a number or a missing value
    numeric_seen: bool = False
    other_seen: bool = False
    minimum: float = math.inf
    maximum: float = -math.inf
    weighted_total: float = 0.0
    numeric_seconds: float = 0.0
    seconds_by_value: dict[str, float] = field(default_factory=dict)

    def add(self, item: HistoryItem) -> None:
        if not self.has_items:
            self.has_items = True
            self.first = item.value
        self.last = item.value

        seconds = item.seconds
        key = _value_key(item.value)
        if (
            key in self.seconds_by_value
            or len(self.seconds_by_value) < MAX_TRACKED_VALUES
        ):
            self.seconds_by_value[key] = self.seconds_by_value.get(key, 0.0) + seconds

        number = _as_number(item.value)
        if number is not None:
            self.numeric_seen = True
            self.minimum = min(self.minimum, number)
            self.maximum = max(self.maximum, number)
            self.weighted_total += number * seconds
            self.numeric_seconds += seconds
        elif not _is_missing(item.value):
            self.other_seen = True

    def build(self) -> dict[str, Any]:
        if not self.has_items:
            return {}
        summary: dict[str, Any] = {"first": self.first, "last": self.last}
        if self.numeric_seen and not self.other_seen:
            average = (
                self.weighted_total / self.numeric_seconds
                if self.numeric_seconds > 0
                else self.minimum
            )
            summary["min"] = self.minimum
            summary["max"] = self.maximum
            summary["time_weighted_average"] = round(average, _AVERAGE_DECIMALS)
        else:
            longest = sorted(self.seconds_by_value.items(), key=lambda kv: -kv[1])
            summary["time_in_value"] = {
                key: round(seconds, _SECONDS_DECIMALS)
                for key, seconds in longest[:MAX_REPORTED_VALUES]
            }
        return summary
