"""The reading of recorded history: intervals, paging and the summary."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from custom_components.ha_recorder_ext import history
from custom_components.ha_recorder_ext.history import HistoryResult, read_history
from custom_components.ha_recorder_ext.storage.base import ObservationRecord
from custom_components.ha_recorder_ext.storage.serialization import serialize
from custom_components.ha_recorder_ext.storage.sqlite import SQLiteBackend
from custom_components.ha_recorder_ext.storage.uuid7 import uuid7

_T0 = datetime(2026, 5, 6, 10, 0, 0, tzinfo=UTC)


def _at(minutes: float) -> datetime:
    return _T0 + timedelta(minutes=minutes)


@pytest.fixture
async def backend(tmp_path: Path) -> AsyncIterator[SQLiteBackend]:
    backend = SQLiteBackend(tmp_path / "history.db")
    await backend.initialize()
    yield backend
    await backend.close()


async def _record(
    backend: SQLiteBackend,
    values: list[tuple[float, Any]],
    field: str = "state",
    entity_id: str = "sensor.temp",
    last_seen_offset: float = 0,
) -> Any:
    """Store each (minute, value) as a value first seen at that minute."""
    pk = await backend.get_or_create_entity(entity_id, "sensor", _T0)
    for minute, value in values:
        await backend.insert_observation(
            ObservationRecord(
                id=uuid7(),
                entity_pk=pk,
                field_name=field,
                first_seen=_at(minute),
                last_seen=_at(minute + last_seen_offset),
                **serialize(value),
            )
        )
    return pk


def _intervals(result: HistoryResult) -> list[tuple[float, float, Any]]:
    return [
        (
            (item.start - _T0).total_seconds() / 60,
            (item.end - _T0).total_seconds() / 60,
            item.value,
        )
        for item in result.items
    ]


class TestIntervals:
    async def test_an_item_ends_where_the_next_one_starts(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "on"), (30, "off"), (50, "on")])

        result = await read_history(backend, pk, "state", _at(0), _at(60), 300)

        assert _intervals(result) == [(0, 30, "on"), (30, 50, "off"), (50, 60, "on")]
        assert result.total == 3
        assert result.next_start is None

    async def test_last_seen_does_not_end_the_last_item(
        self, backend: SQLiteBackend
    ) -> None:
        """last_seen is only the last observation, not the end of validity."""
        pk = await _record(backend, [(0, "on")], last_seen_offset=5)

        result = await read_history(backend, pk, "state", _at(0), _at(600), 300)

        assert _intervals(result) == [(0, 600, "on")]

    async def test_the_value_in_effect_at_the_start_is_clipped_to_it(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "on"), (30, "off"), (50, "on")])

        result = await read_history(backend, pk, "state", _at(10), _at(40), 300)

        assert _intervals(result) == [(10, 30, "on"), (30, 40, "off")]
        assert result.total == 2

    async def test_nothing_is_reported_before_the_first_recording(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(30, "on")])

        result = await read_history(backend, pk, "state", _at(0), _at(60), 300)

        assert _intervals(result) == [(30, 60, "on")]

    async def test_a_range_before_any_recording_is_empty(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(30, "on")])

        result = await read_history(backend, pk, "state", _at(0), _at(20), 300)

        assert result.items == []
        assert result.total == 0
        assert result.summary == {}

    async def test_a_value_that_comes_back_is_a_new_item(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "20"), (10, "21"), (20, "20")])

        result = await read_history(backend, pk, "state", _at(0), _at(30), 300)

        assert [value for _, _, value in _intervals(result)] == ["20", "21", "20"]

    async def test_consecutive_rows_with_the_same_value_are_merged(
        self, backend: SQLiteBackend
    ) -> None:
        """An import split in chunks can leave the same value in two rows."""
        pk = await _record(backend, [(0, "on"), (10, "on"), (20, "off")])

        result = await read_history(backend, pk, "state", _at(0), _at(30), 300)

        assert _intervals(result) == [(0, 20, "on"), (20, 30, "off")]
        assert result.total == 2

    async def test_the_same_text_with_another_type_is_not_merged(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "1"), (10, 1), (20, True)], field="a")

        result = await read_history(backend, pk, "a", _at(0), _at(30), 300)

        assert [value for _, _, value in _intervals(result)] == ["1", 1, True]

    async def test_a_field_is_read_apart_from_the_others(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "heat")])
        await _record(backend, [(0, 20.5), (15, 21.0)], field="current_temperature")

        result = await read_history(
            backend, pk, "current_temperature", _at(0), _at(30), 300
        )

        assert _intervals(result) == [(0, 15, 20.5), (15, 30, 21.0)]

    async def test_attribute_values_keep_their_type(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(
            backend, [(0, None), (10, True), (20, ["a", 1]), (30, {"k": "v"})]
        )

        result = await read_history(backend, pk, "state", _at(0), _at(40), 300)

        assert [value for _, _, value in _intervals(result)] == [
            None,
            True,
            ["a", 1],
            {"k": "v"},
        ]


class TestPaging:
    async def test_the_page_is_cut_at_the_limit(self, backend: SQLiteBackend) -> None:
        pk = await _record(backend, [(m, str(m)) for m in range(0, 50, 10)])

        result = await read_history(backend, pk, "state", _at(0), _at(60), 2)

        assert [value for _, _, value in _intervals(result)] == ["0", "10"]
        assert result.total == 5
        assert result.next_start == _at(20)

    async def test_next_start_returns_the_next_page(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(m, str(m)) for m in range(0, 50, 10)])
        seen: list[Any] = []
        start: datetime | None = _at(5)
        totals: list[int] = []

        while start is not None:
            result = await read_history(backend, pk, "state", start, _at(60), 2)
            seen += _intervals(result)
            totals.append(result.total)
            start = result.next_start

        assert seen == [
            (5, 10, "0"),
            (10, 20, "10"),
            (20, 30, "20"),
            (30, 40, "30"),
            (40, 60, "40"),
        ]
        assert totals == [5, 3, 1]

    async def test_everything_fits_when_the_limit_equals_the_total(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "a"), (10, "b")])

        result = await read_history(backend, pk, "state", _at(0), _at(20), 2)

        assert len(result.items) == 2
        assert result.next_start is None

    async def test_a_range_longer_than_a_storage_page_is_read_whole(
        self, backend: SQLiteBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(history, "PAGE_SIZE", 3)
        pk = await _record(backend, [(m, "ab"[m % 2]) for m in range(10)])

        result = await read_history(backend, pk, "state", _at(0), _at(10), 4)

        assert result.total == 10
        assert len(result.items) == 4
        assert result.next_start == _at(4)
        assert result.summary["time_in_value"] == {"a": 300.0, "b": 300.0}

    async def test_a_range_ending_on_a_page_boundary_is_not_cut(
        self, backend: SQLiteBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(history, "PAGE_SIZE", 3)
        pk = await _record(backend, [(m, str(m)) for m in range(7)])

        result = await read_history(backend, pk, "state", _at(0), _at(7), 100)

        assert result.total == 7
        assert _intervals(result)[-1] == (6, 7, "6")


class TestSummary:
    async def test_a_numeric_field_gets_min_max_and_a_time_weighted_average(
        self, backend: SQLiteBackend
    ) -> None:
        # 10 for 10 minutes, then 20 for 30 minutes: the plain mean would be 15
        pk = await _record(backend, [(0, "10"), (10, "20")])

        result = await read_history(backend, pk, "state", _at(0), _at(40), 300)

        assert result.summary == {
            "first": "10",
            "last": "20",
            "min": 10.0,
            "max": 20.0,
            "time_weighted_average": 17.5,
        }

    async def test_missing_readings_do_not_make_a_field_non_numeric(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(
            backend, [(0, "10"), (10, "unavailable"), (20, "30"), (30, "unknown")]
        )

        result = await read_history(backend, pk, "state", _at(0), _at(40), 300)

        # the 20 minutes without a reading weigh nothing
        assert result.summary["time_weighted_average"] == 20.0
        assert result.summary["min"] == 10.0
        assert result.summary["max"] == 30.0
        assert result.summary["last"] == "unknown"

    async def test_numeric_attribute_values_are_numbers_too(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, 20), (30, 21.5)], field="t")

        result = await read_history(backend, pk, "t", _at(0), _at(60), 300)

        assert result.summary["min"] == 20.0
        assert result.summary["max"] == 21.5
        assert result.summary["time_weighted_average"] == 20.75

    async def test_a_text_field_gets_the_time_in_each_value(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "off"), (10, "on"), (40, "off")])

        result = await read_history(backend, pk, "state", _at(0), _at(60), 300)

        assert result.summary == {
            "first": "off",
            "last": "off",
            "time_in_value": {"off": 1800.0, "on": 1800.0},
        }

    async def test_a_field_with_text_among_numbers_is_not_numeric(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "10"), (10, "heat")])

        result = await read_history(backend, pk, "state", _at(0), _at(20), 300)

        assert "min" not in result.summary
        assert result.summary["time_in_value"] == {"10": 600.0, "heat": 600.0}

    @pytest.mark.parametrize("value", [True, "nan", "inf", "1_0", ["1"]])
    async def test_a_value_that_is_not_a_finite_number_is_not_numeric(
        self, backend: SQLiteBackend, value: Any
    ) -> None:
        pk = await _record(backend, [(0, value)])

        result = await read_history(backend, pk, "state", _at(0), _at(10), 300)

        assert "min" not in result.summary
        assert "time_in_value" in result.summary

    async def test_json_values_are_named_by_their_json(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, None), (10, True), (20, {"b": 1, "a": 2})])

        result = await read_history(backend, pk, "state", _at(0), _at(30), 300)

        assert result.summary["time_in_value"] == {
            "null": 600.0,
            "true": 600.0,
            '{"a": 2, "b": 1}': 600.0,
        }

    async def test_only_the_longest_values_are_reported(
        self, backend: SQLiteBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(history, "MAX_REPORTED_VALUES", 2)
        pk = await _record(backend, [(0, "a"), (1, "b"), (3, "c"), (7, "d")])

        result = await read_history(backend, pk, "state", _at(0), _at(17), 300)

        assert result.summary["time_in_value"] == {"d": 600.0, "c": 240.0}

    async def test_the_values_tracked_are_bounded(
        self, backend: SQLiteBackend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(history, "MAX_TRACKED_VALUES", 2)
        pk = await _record(backend, [(0, "a"), (1, "b"), (2, "c"), (3, "a")])

        result = await read_history(backend, pk, "state", _at(0), _at(4), 300)

        # "c" was not tracked, "a" kept adding up
        assert result.summary["time_in_value"] == {"a": 120.0, "b": 60.0}
        assert result.total == 4

    async def test_the_summary_covers_the_range_not_the_page(
        self, backend: SQLiteBackend
    ) -> None:
        pk = await _record(backend, [(0, "10"), (10, "20"), (20, "30")])

        result = await read_history(backend, pk, "state", _at(0), _at(30), 1)

        assert len(result.items) == 1
        assert result.summary["max"] == 30.0
        assert result.summary["last"] == "30"
