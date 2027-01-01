"""The behavior every storage backend must share, run against real databases.

SQLite always runs. The server backends run when the matching environment
variable holds the URL of a disposable database, whose tables are dropped:

    TEST_MYSQL_URL=mysql://root:test@127.0.0.1:3306/rx_test
    TEST_POSTGRESQL_URL=postgresql://postgres:test@127.0.0.1:5432/rx_test

The host must be 127.0.0.1: the test harness blocks every other address.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import contextlib
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
import uuid

from homeassistant.core import HomeAssistant
import pytest

from custom_components.ha_recorder_ext import (
    RecorderCoordinator,
    _Rename,
    _StateSnapshot,
)
from custom_components.ha_recorder_ext.const import CONF_FLUSH_INTERVAL
from custom_components.ha_recorder_ext.history import read_history
from custom_components.ha_recorder_ext.storage.base import (
    ObservationRecord,
    RenameResult,
    StorageBackend,
)
from custom_components.ha_recorder_ext.storage.sqlite import SQLiteBackend
from custom_components.ha_recorder_ext.storage.uuid7 import uuid7

_URL_VARIABLES = {"mysql": "TEST_MYSQL_URL", "postgresql": "TEST_POSTGRESQL_URL"}
_INDEXES = {
    "idx_obs_entity_field",
    "idx_obs_entity_field_last",
    "idx_obs_entity_field_first",
    "idx_obs_first_seen",
}
_TABLES = ("observations", "entities", "schema_version")
_T0 = datetime(2026, 5, 6, 10, 0, 0, tzinfo=UTC)


class Database:
    """One disposable database and the raw access the tests need to inspect it."""

    def __init__(self, kind: str, url: str) -> None:
        self.kind = kind
        self._url = url
        self._backends: list[StorageBackend] = []

    async def open(self) -> StorageBackend:
        """Return a new initialized backend; the fixture closes it."""
        backend = self.create()
        self._backends.append(backend)
        await backend.initialize()
        return backend

    def create(self) -> StorageBackend:
        if self.kind == "sqlite":
            return SQLiteBackend(Path(self._url))
        url = urlsplit(self._url)
        args: dict[str, Any] = {
            "host": url.hostname,
            "port": url.port,
            "database": url.path.lstrip("/"),
            "username": url.username,
            "password": url.password,
        }
        if self.kind == "mysql":
            from custom_components.ha_recorder_ext.storage.mysql import MySQLBackend

            return MySQLBackend(**args)
        from custom_components.ha_recorder_ext.storage.postgresql import (
            PostgreSQLBackend,
        )

        return PostgreSQLBackend(**args)

    async def sql(self, statement: str) -> list[tuple[Any, ...]]:
        """Run one statement on a connection of its own and commit it."""
        if self.kind == "sqlite":
            import aiosqlite

            async with aiosqlite.connect(self._url) as conn:
                rows = await (await conn.execute(statement)).fetchall()
                await conn.commit()
                return [tuple(row) for row in rows]

        url = urlsplit(self._url)
        if self.kind == "mysql":
            import aiomysql

            conn = await aiomysql.connect(
                host=url.hostname,
                port=url.port,
                user=url.username,
                password=url.password,
                db=url.path.lstrip("/"),
                autocommit=True,
            )
            try:
                async with conn.cursor() as cur:
                    await cur.execute(statement)
                    return list(await cur.fetchall())
            finally:
                conn.close()

        import asyncpg

        conn = await asyncpg.connect(self._url)
        try:
            return [tuple(row) for row in await conn.fetch(statement)]
        finally:
            await conn.close()

    async def index_names(self) -> set[str]:
        query = {
            "sqlite": "SELECT name FROM sqlite_master WHERE type = 'index'",
            "mysql": (
                "SELECT DISTINCT index_name FROM information_schema.statistics "
                "WHERE table_schema = DATABASE() AND table_name = 'observations'"
            ),
            "postgresql": (
                "SELECT indexname FROM pg_indexes WHERE tablename = 'observations'"
            ),
        }[self.kind]
        return {row[0] for row in await self.sql(query)}

    async def drop_index(self, name: str) -> None:
        table = " ON observations" if self.kind == "mysql" else ""
        await self.sql(f"DROP INDEX {name}{table}")

    async def drop_tables(self) -> None:
        for table in _TABLES:
            await self.sql(f"DROP TABLE IF EXISTS {table}")

    async def close(self) -> None:
        for backend in self._backends:
            await backend.close()


@pytest.fixture(params=["sqlite", "mysql", "postgresql"])
async def database(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[Database]:
    kind: str = request.param
    if kind == "sqlite":
        url = str(tmp_path / "contract.db")
    else:
        url = os.environ.get(_URL_VARIABLES[kind], "")
        if not url:
            pytest.skip(f"{_URL_VARIABLES[kind]} is not set")
        request.getfixturevalue("socket_enabled")

    database = Database(kind, url)
    if kind != "sqlite":
        await database.drop_tables()
    yield database
    await database.close()


def _observation(
    entity_pk: uuid.UUID, value: str, ts: datetime, field: str = "state"
) -> ObservationRecord:
    return ObservationRecord(
        id=uuid7(),
        entity_pk=entity_pk,
        field_name=field,
        value_type="str",
        value_str=value,
        first_seen=ts,
        last_seen=ts,
    )


def _snapshot(
    entity_id: str, state: str, ts: datetime, **attributes: Any
) -> _StateSnapshot:
    return _StateSnapshot(
        entity_id=entity_id, state=state, attributes=attributes, ts=ts
    )


async def _flush(coordinator: RecorderCoordinator, *snapshots: _StateSnapshot) -> None:
    for snapshot in snapshots:
        coordinator._queue.put_nowait(snapshot)
    await coordinator._flush()


async def _stored_states(database: Database) -> list[tuple[str, str]]:
    rows = await database.sql(
        "SELECT e.entity_id, o.value_str FROM observations o "
        "JOIN entities e ON e.id = o.entity_pk "
        "WHERE o.field = 'state' ORDER BY e.entity_id, o.first_seen"
    )
    return [(row[0], row[1]) for row in rows]


class TestBackendContract:
    async def test_fresh_schema_has_version_and_indexes(
        self, database: Database
    ) -> None:
        await database.open()

        assert await database.sql("SELECT version FROM schema_version") == [(3,)]
        assert await database.index_names() >= _INDEXES

    async def test_migration_from_version_2_adds_the_history_index(
        self, database: Database
    ) -> None:
        backend = await database.open()
        await backend.close()
        await database.drop_index("idx_obs_entity_field_first")
        await database.sql("UPDATE schema_version SET version = 2")
        assert "idx_obs_entity_field_first" not in await database.index_names()

        await database.open()

        assert await database.sql("SELECT version FROM schema_version") == [(3,)]
        assert await database.index_names() >= _INDEXES

    async def test_reopening_keeps_data(self, database: Database) -> None:
        backend = await database.open()
        pk = await backend.get_or_create_entity("sensor.kept", "sensor", _T0)
        await backend.insert_observation(_observation(pk, "1", _T0))
        await backend.close()

        backend = await database.open()

        latest = await backend.get_latest_observation(pk, "state")
        assert latest is not None
        assert latest.value_str == "1"
        assert latest.first_seen == _T0

    async def test_migration_from_version_1_restores_indexes(
        self, database: Database
    ) -> None:
        backend = await database.open()
        await backend.close()
        # MariaDB and MySQL need another index on the foreign key column
        await database.sql("CREATE INDEX idx_tmp_fk ON observations(entity_pk)")
        for name in _INDEXES:
            await database.drop_index(name)
        await database.sql("UPDATE schema_version SET version = 1")

        await database.open()

        assert await database.sql("SELECT version FROM schema_version") == [(3,)]
        assert await database.index_names() >= _INDEXES

    async def test_newer_schema_is_refused(self, database: Database) -> None:
        backend = await database.open()
        await backend.close()
        await database.sql("UPDATE schema_version SET version = 99")

        with pytest.raises(RuntimeError, match="newer than integration"):
            await database.open()

    async def test_failed_initialize_leaves_nothing_open(
        self, database: Database
    ) -> None:
        backend = await database.open()
        await backend.close()
        await database.sql("UPDATE schema_version SET version = 99")
        backend = database.create()

        with pytest.raises(RuntimeError):
            await backend.initialize()

        assert getattr(backend, "_conn", None) is None
        assert getattr(backend, "_pool", None) is None

    async def test_writes_are_visible_to_later_reads(self, database: Database) -> None:
        """A read outside a transaction must not keep seeing an old snapshot."""
        backend = await database.open()
        pk = await backend.get_or_create_entity("sensor.reads", "sensor", _T0)
        assert await backend.get_latest_observation(pk, "state") is None

        await backend.insert_observation(_observation(pk, "1", _T0))

        assert await backend.get_latest_observation(pk, "state") is not None
        assert await backend.has_observations_in_range(pk, "state", _T0, _T0)

    async def test_rename_moves_the_history(self, database: Database) -> None:
        backend = await database.open()
        pk = await backend.get_or_create_entity("sensor.old", "sensor", _T0)
        await backend.insert_observation(_observation(pk, "1", _T0))

        result = await backend.rename_entity("sensor.old", "sensor.new")

        assert result is RenameResult.RENAMED
        assert await backend.find_entity("sensor.old") is None
        assert await backend.find_entity("sensor.new") == pk
        assert await _stored_states(database) == [("sensor.new", "1")]

    async def test_rename_never_merges_two_histories(self, database: Database) -> None:
        backend = await database.open()
        for entity_id, value in (("sensor.old", "1"), ("sensor.new", "2")):
            pk = await backend.get_or_create_entity(entity_id, "sensor", _T0)
            await backend.insert_observation(_observation(pk, value, _T0))

        result = await backend.rename_entity("sensor.old", "sensor.new")

        assert result is RenameResult.TARGET_EXISTS
        assert await _stored_states(database) == [
            ("sensor.new", "2"),
            ("sensor.old", "1"),
        ]

    async def test_rename_of_an_unrecorded_entity_creates_nothing(
        self, database: Database
    ) -> None:
        backend = await database.open()

        result = await backend.rename_entity("sensor.old", "sensor.new")

        assert result is RenameResult.NOT_RECORDED
        assert await backend.find_entity("sensor.new") is None

    async def test_history_stays_in_one_piece_across_a_rename(
        self, database: Database, hass: HomeAssistant
    ) -> None:
        backend = await database.open()
        coordinator = RecorderCoordinator(hass, backend, {}, {CONF_FLUSH_INTERVAL: 60})
        later = _T0 + timedelta(minutes=1)
        await _flush(coordinator, _snapshot("sensor.old", "1", _T0))

        coordinator._queue.put_nowait(_Rename("sensor.old", "sensor.new"))
        await _flush(coordinator, _snapshot("sensor.new", "1", later))

        assert await _stored_states(database) == [("sensor.new", "1")]
        pk = await backend.find_entity("sensor.new")
        assert pk is not None
        latest = await backend.get_latest_observation(pk, "state")
        assert latest is not None
        assert (latest.first_seen, latest.last_seen) == (_T0, later)

    async def test_find_entity_reads_without_creating(self, database: Database) -> None:
        backend = await database.open()
        assert await backend.find_entity("sensor.nope") is None
        assert await database.sql("SELECT entity_id FROM entities") == []

        pk = await backend.get_or_create_entity("sensor.known", "sensor", _T0)

        assert await backend.find_entity("sensor.known") == pk

    async def test_observation_at_is_the_latest_first_seen_before_the_time(
        self, database: Database
    ) -> None:
        backend = await database.open()
        pk = await backend.get_or_create_entity("sensor.at", "sensor", _T0)
        for minute, value in ((0, "a"), (10, "b"), (20, "c")):
            await backend.insert_observation(
                _observation(pk, value, _T0 + timedelta(minutes=minute))
            )
        await backend.insert_observation(
            _observation(pk, "x", _T0 + timedelta(minutes=5), field="other")
        )

        async def value_at(minutes: float, field: str = "state") -> str | None:
            found = await backend.get_observation_at(
                pk, field, _T0 + timedelta(minutes=minutes)
            )
            return None if found is None else found.value_str

        assert await value_at(-1) is None
        assert await value_at(0) == "a"
        assert await value_at(9.999) == "a"
        assert await value_at(10) == "b"
        assert await value_at(500) == "c"
        assert await value_at(500, "other") == "x"
        assert await value_at(500, "missing") is None

    async def test_observations_are_listed_oldest_first_within_the_bounds(
        self, database: Database
    ) -> None:
        backend = await database.open()
        pk = await backend.get_or_create_entity("sensor.list", "sensor", _T0)
        other = await backend.get_or_create_entity("sensor.other", "sensor", _T0)
        # Written out of order, with and without a fraction of a second
        for minute in (30, 0, 20, 10, 40):
            await backend.insert_observation(
                _observation(pk, str(minute), _T0 + timedelta(minutes=minute))
            )
        await backend.insert_observation(
            _observation(pk, "frac", _T0 + timedelta(minutes=25, microseconds=5))
        )
        await backend.insert_observation(_observation(other, "no", _T0))

        async def listed(after: float, before: float, limit: int = 100) -> list[str]:
            rows = await backend.list_observations(
                pk,
                "state",
                _T0 + timedelta(minutes=after),
                _T0 + timedelta(minutes=before),
                limit,
            )
            return [row.value_str or "" for row in rows]

        # exclusive on both sides
        assert await listed(0, 40) == ["10", "20", "frac", "30"]
        assert await listed(-1, 41) == ["0", "10", "20", "frac", "30", "40"]
        assert await listed(10, 20) == []
        assert await listed(0, 100, limit=2) == ["10", "20"]
        assert await listed(50, 60) == []

    async def test_history_is_read_the_same_on_every_backend(
        self, hass: HomeAssistant, database: Database
    ) -> None:
        backend = await database.open()
        coordinator = RecorderCoordinator(hass, backend, {})
        for minute, value, level in (
            (0, "heat", 20),
            (10, "heat", 21),
            (30, "off", 21),
        ):
            await _flush(
                coordinator,
                _snapshot(
                    "climate.room",
                    value,
                    _T0 + timedelta(minutes=minute),
                    current_temperature=level,
                ),
            )
        pk = await backend.find_entity("climate.room")
        assert pk is not None
        start, end = _T0 + timedelta(minutes=5), _T0 + timedelta(minutes=60)

        states = await read_history(backend, pk, "state", start, end, 1)
        temperatures = await read_history(
            backend, pk, "current_temperature", start, end, 10
        )

        assert [(i.start, i.end, i.value) for i in states.items] == [
            (start, _T0 + timedelta(minutes=30), "heat")
        ]
        assert states.total == 2
        assert states.next_start == _T0 + timedelta(minutes=30)
        assert states.summary["time_in_value"] == {"heat": 1500.0, "off": 1800.0}
        assert [(i.value) for i in temperatures.items] == [20, 21]
        assert temperatures.summary["time_weighted_average"] == 20.909091

    async def test_rollback_discards_the_transaction(self, database: Database) -> None:
        backend = await database.open()
        await backend.begin()
        pk = await backend.get_or_create_entity("sensor.gone", "sensor", _T0)
        await backend.insert_observation(_observation(pk, "1", _T0))
        await backend.rollback()

        assert await database.sql("SELECT entity_id FROM entities") == []
        assert await database.sql("SELECT field FROM observations") == []

    async def test_deduplication_keeps_validity_intervals(
        self, hass: HomeAssistant, database: Database
    ) -> None:
        coordinator = RecorderCoordinator(hass, await database.open(), {})
        for minute, value in enumerate(("20", "20", "21", "20")):
            await _flush(
                coordinator,
                _snapshot("sensor.temp", value, _T0 + timedelta(minutes=minute)),
            )

        assert await _stored_states(database) == [
            ("sensor.temp", "20"),
            ("sensor.temp", "21"),
            ("sensor.temp", "20"),
        ]
        first = await database.sql(
            "SELECT first_seen, last_seen FROM observations ORDER BY first_seen"
        )
        assert first[0] == (
            _T0.isoformat(),
            (_T0 + timedelta(minutes=1)).isoformat(),
        )

    async def test_rejected_write_does_not_lose_the_batch(
        self, hass: HomeAssistant, database: Database
    ) -> None:
        # A value the database itself refuses: PostgreSQL has no NUL characters
        # in text, and neither SQLite nor MySQL fits this integer
        poison: Any = "a\x00b" if database.kind == "postgresql" else 2**70
        coordinator = RecorderCoordinator(hass, await database.open(), {})

        await _flush(
            coordinator,
            _snapshot("sensor.first", "1", _T0),
            _snapshot("sensor.bad", "2", _T0, poison=poison),
            _snapshot("sensor.third", "3", _T0),
        )

        stored = await _stored_states(database)
        assert ("sensor.first", "1") in stored
        assert ("sensor.third", "3") in stored
        assert coordinator.failed_snapshots_total == 1
        assert coordinator.consecutive_failed_flushes == 0

    async def test_stop_during_a_flush_does_not_hang(
        self, hass: HomeAssistant, database: Database
    ) -> None:
        backend = await database.open()
        insert = backend.insert_observation
        flushing = asyncio.Event()

        async def _slow_insert(obs: ObservationRecord) -> None:
            flushing.set()
            await asyncio.sleep(0.05)
            await insert(obs)

        backend.insert_observation = _slow_insert  # type: ignore[method-assign]
        coordinator = RecorderCoordinator(
            hass, backend, {}, {CONF_FLUSH_INTERVAL: 0.01}
        )
        hass.states.async_set("sensor.first", "1")
        await coordinator.start()
        await flushing.wait()
        hass.states.async_set("sensor.second", "2")  # queued during the flush

        async with asyncio.timeout(10):
            await coordinator.stop()

        assert await _stored_states(database) == [
            ("sensor.first", "1"),
            ("sensor.second", "2"),
        ]

    async def test_cancelled_writer_leaves_the_backend_usable(
        self, database: Database
    ) -> None:
        backend = await database.open()
        pk = await backend.get_or_create_entity("sensor.busy", "sensor", _T0)

        async def _write_until_cancelled() -> None:
            while True:
                await backend.insert_observation(_observation(pk, "1", _T0))

        writer = asyncio.create_task(_write_until_cancelled())
        await asyncio.sleep(0.2)
        writer.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await writer

        async with asyncio.timeout(10):
            await backend.begin()
            await backend.insert_observation(
                _observation(pk, "after", _T0, field="other")
            )
            await backend.commit()

        latest = await backend.get_latest_observation(pk, "other")
        assert latest is not None
        assert latest.value_str == "after"
