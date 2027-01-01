from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.setup import async_setup_component
import pytest
import voluptuous as vol

from custom_components.ha_recorder_ext import (
    RecorderCoordinator,
    _Rename,
    _StateSnapshot,
)
from custom_components.ha_recorder_ext.const import (
    CONF_DB_PATH,
    CONF_DB_TYPE,
    CONF_EXCLUDE_ATTRIBUTES,
    CONF_EXCLUDE_DOMAINS,
    CONF_EXCLUDE_ENTITIES,
    CONF_FAILED_FLUSH_THRESHOLD,
    CONF_FLUSH_INTERVAL,
    CONF_QUEUE_MAX_SIZE,
    DB_TYPE_MYSQL,
    DB_TYPE_SQLITE,
    DEFAULT_FAILED_FLUSH_THRESHOLD,
    DOMAIN,
    ISSUE_RECORDING_FAILING,
    RENAME_MAX_ATTEMPTS,
    SERVICE_GET_ATTRIBUTE_HISTORY,
    SERVICE_GET_HISTORY,
    SERVICE_IMPORT_FROM_EXTERNAL_DB,
    SERVICE_IMPORT_FROM_RECORDER,
)
from custom_components.ha_recorder_ext.storage.base import (
    ObservationRecord,
    RenameResult,
)
from custom_components.ha_recorder_ext.storage.serialization import serialize
from custom_components.ha_recorder_ext.storage.sqlite import SQLiteBackend
from custom_components.ha_recorder_ext.storage.uuid7 import uuid7
from tests.common import MockConfigEntry


def _make_entry(hass: HomeAssistant, **overrides) -> MockConfigEntry:
    data = {
        CONF_DB_TYPE: DB_TYPE_SQLITE,
        CONF_DB_PATH: "test.db",
        CONF_EXCLUDE_DOMAINS: [],
        CONF_EXCLUDE_ENTITIES: [],
        CONF_EXCLUDE_ATTRIBUTES: [],
        **overrides,
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    return entry


def _mock_backend() -> MagicMock:
    backend = AsyncMock()
    backend.savepoint = MagicMock(side_effect=nullcontext)
    backend.get_latest_observation.return_value = None
    backend.get_or_create_entity.return_value = __import__("uuid").uuid4()
    return backend


@pytest.fixture
def mock_backend():
    return _mock_backend()


@pytest.fixture
def patched_factory(mock_backend):
    with patch(
        "custom_components.ha_recorder_ext.create_backend",
        return_value=mock_backend,
    ):
        yield mock_backend


class TestSetupAndUnload:
    async def test_setup_creates_coordinator(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert hasattr(entry, "runtime_data")
        assert entry.runtime_data.is_running

    async def test_unload_stops_coordinator(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not coordinator.is_running

    async def test_unload_closes_backend(
        self, hass: HomeAssistant, patched_factory, mock_backend
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert await hass.config_entries.async_unload(entry.entry_id)
        mock_backend.close.assert_called_once()

    async def test_setup_failure_sets_retry_state(self, hass: HomeAssistant) -> None:
        from homeassistant.config_entries import ConfigEntryState

        entry = _make_entry(hass)
        with patch("custom_components.ha_recorder_ext.create_backend") as mock_factory:
            mock_backend = AsyncMock()
            mock_backend.savepoint = MagicMock(side_effect=nullcontext)
            mock_backend.initialize.side_effect = OSError("disk full")
            mock_factory.return_value = mock_backend

            # HA catches ConfigEntryNotReady internally and schedules a retry.
            await hass.config_entries.async_setup(entry.entry_id)
            assert entry.state == ConfigEntryState.SETUP_RETRY


class TestGracefulShutdown:
    async def test_ha_stop_triggers_flush(
        self, hass: HomeAssistant, patched_factory, mock_backend
    ) -> None:
        from custom_components.ha_recorder_ext import _StateSnapshot

        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        # Pre-populate queue so flush has actual work to do
        coordinator._queue.put_nowait(
            _StateSnapshot(
                entity_id="sensor.test",
                state="25.0",
                attributes={},
                ts=datetime(2026, 5, 6, 10, 0, 0, tzinfo=UTC),
            )
        )

        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()

        # begin() is invoked during flush when the queue is non-empty
        assert mock_backend.begin.called

    async def test_stop_is_idempotent(
        self, hass: HomeAssistant, patched_factory, mock_backend
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        await coordinator.stop()
        await coordinator.stop()  # second call must not raise

        assert not coordinator.is_running


class TestEntityFilters:
    async def test_excluded_domain_not_tracked(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass, **{CONF_EXCLUDE_DOMAINS: ["automation"]})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        assert not coordinator._should_track_entity("automation.morning_routine")
        assert coordinator._should_track_entity("sensor.temperature")

    async def test_excluded_entity_not_tracked(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass, **{CONF_EXCLUDE_ENTITIES: ["sensor.noisy_sensor"]})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        assert not coordinator._should_track_entity("sensor.noisy_sensor")
        assert coordinator._should_track_entity("sensor.temperature")

    async def test_excluded_attribute_not_tracked(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(
            hass, **{CONF_EXCLUDE_ATTRIBUTES: ["entity_picture", "icon"]}
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        assert not coordinator._should_track_attribute("entity_picture")
        assert not coordinator._should_track_attribute("icon")
        assert coordinator._should_track_attribute("unit_of_measurement")

    async def test_state_change_for_excluded_entity_is_ignored(
        self, hass: HomeAssistant, patched_factory, mock_backend
    ) -> None:
        entry = _make_entry(hass, **{CONF_EXCLUDE_DOMAINS: ["sun"]})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        hass.states.async_set("sun.sun", "above_horizon")
        await hass.async_block_till_done()

        # Nothing should land in the queue for sun.sun
        coordinator = entry.runtime_data
        assert coordinator.queue_size == 0


class TestQueueBehavior:
    async def test_queue_full_during_start_drops_snapshot(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        """When the queue fills up during initial snapshot, extras are silently dropped."""
        hass.states.async_set("sensor.a", "1")
        hass.states.async_set("sensor.b", "2")
        hass.states.async_set("sensor.c", "3")
        await hass.async_block_till_done()

        # Queue max size of 1 forces overflow during start().
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_DB_TYPE: DB_TYPE_SQLITE,
                CONF_DB_PATH: "test.db",
                CONF_EXCLUDE_DOMAINS: [],
                CONF_EXCLUDE_ENTITIES: [],
                CONF_EXCLUDE_ATTRIBUTES: [],
            },
            options={CONF_FLUSH_INTERVAL: 30, CONF_QUEUE_MAX_SIZE: 1},
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        # Queue may hold at most 1 item; the rest were dropped without raising.
        assert coordinator.queue_size <= 1
        assert coordinator.is_running

    async def test_queue_full_on_state_change_drops_event(
        self, hass: HomeAssistant
    ) -> None:
        """State-change events are dropped (not raised) when the queue is full."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_DB_TYPE: DB_TYPE_SQLITE,
                CONF_DB_PATH: "test.db",
                CONF_EXCLUDE_DOMAINS: [],
                CONF_EXCLUDE_ENTITIES: [],
                CONF_EXCLUDE_ATTRIBUTES: [],
            },
            options={CONF_FLUSH_INTERVAL: 300, CONF_QUEUE_MAX_SIZE: 1},
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=_mock_backend(),
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

            coordinator = entry.runtime_data
            # Fill the queue completely.
            from custom_components.ha_recorder_ext import _StateSnapshot

            while not coordinator._queue.full():
                coordinator._queue.put_nowait(
                    _StateSnapshot("sensor.x", "1", {}, datetime.now(UTC))
                )

            # This state change must not raise despite a full queue.
            hass.states.async_set("sensor.extra", "42")
            await hass.async_block_till_done()


class TestImportServices:
    async def test_import_from_recorder_service_registered(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert hass.services.has_service(DOMAIN, SERVICE_IMPORT_FROM_RECORDER)

    async def test_import_from_external_db_service_registered(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert hass.services.has_service(DOMAIN, SERVICE_IMPORT_FROM_EXTERNAL_DB)

    async def test_import_services_removed_on_unload(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert await hass.config_entries.async_unload(entry.entry_id)
        assert not hass.services.has_service(DOMAIN, SERVICE_IMPORT_FROM_RECORDER)
        assert not hass.services.has_service(DOMAIN, SERVICE_IMPORT_FROM_EXTERNAL_DB)

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_IMPORT_FROM_RECORDER, {}),
            (
                SERVICE_IMPORT_FROM_EXTERNAL_DB,
                {CONF_DB_TYPE: DB_TYPE_SQLITE, CONF_DB_PATH: "/etc/passwd"},
            ),
        ],
    )
    async def test_import_services_reject_non_admin_user(
        self, hass: HomeAssistant, patched_factory, service: str, data: dict
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # The first user created on a fresh auth store becomes the owner (and
        # therefore an administrator), so create a throwaway owner first.
        await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
        user = await hass.auth.async_create_user(
            "Regular user", group_ids=[GROUP_ID_USER]
        )
        assert not user.is_admin
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN, service, data, blocking=True, context=Context(user_id=user.id)
            )
        assert not entry.runtime_data.is_importing

    @pytest.mark.parametrize(
        ("service", "data"),
        [
            (SERVICE_IMPORT_FROM_RECORDER, {}),
            (
                SERVICE_IMPORT_FROM_EXTERNAL_DB,
                {CONF_DB_TYPE: DB_TYPE_SQLITE},
            ),
        ],
    )
    async def test_import_services_allow_admin_user(
        self, hass: HomeAssistant, patched_factory, service: str, data: dict
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
        try:
            await hass.services.async_call(
                DOMAIN, service, data, blocking=True, context=Context(user_id=admin.id)
            )
        except ServiceValidationError:
            # The external-DB call has no db_path, so the handler's own
            # validation rejects it. Reaching that validation at all proves
            # the admin check let the call through.
            assert service == SERVICE_IMPORT_FROM_EXTERNAL_DB
        await hass.async_block_till_done()

    async def test_import_from_external_db_missing_server_fields_raises(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_IMPORT_FROM_EXTERNAL_DB,
                {CONF_DB_TYPE: DB_TYPE_MYSQL},
                blocking=True,
            )

    async def test_import_from_external_db_missing_sqlite_path_raises(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_IMPORT_FROM_EXTERNAL_DB,
                {CONF_DB_TYPE: DB_TYPE_SQLITE},
                blocking=True,
            )

    async def test_import_from_recorder_rejects_concurrent_call(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        """A call while an import is already running must be rejected.

        The real first-call-then-second-call race is exercised at the unit
        level in __init__.py (the flag is set synchronously, with no `await`
        between the check and the set). Racing two real service calls here
        would be nondeterministic: the first import's background task can
        finish (and reset the flag) before the second call runs, depending on
        event-loop scheduling. Set the flag directly instead to test the
        guard itself deterministically.
        """
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        coordinator.async_set_importing(True)
        try:
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_IMPORT_FROM_RECORDER, {}, blocking=True
                )
        finally:
            coordinator.async_set_importing(False)

    async def test_import_from_external_db_rejects_concurrent_call(
        self, hass: HomeAssistant, patched_factory, tmp_path
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        coordinator.async_set_importing(True)
        try:
            data = {
                CONF_DB_TYPE: DB_TYPE_SQLITE,
                CONF_DB_PATH: str(tmp_path / "nonexistent.db"),
            }
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_IMPORT_FROM_EXTERNAL_DB, data, blocking=True
                )
        finally:
            coordinator.async_set_importing(False)

    async def test_import_from_recorder_allows_new_call_after_completion(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        await hass.services.async_call(
            DOMAIN, SERVICE_IMPORT_FROM_RECORDER, {}, blocking=True
        )
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        assert not coordinator.is_importing

        # Must not raise now that the previous import has finished.
        await hass.services.async_call(
            DOMAIN, SERVICE_IMPORT_FROM_RECORDER, {}, blocking=True
        )
        await hass.async_block_till_done()

    async def test_import_from_recorder_accepts_exclude_entities(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Must not raise a schema validation error for a well-formed list.
        await hass.services.async_call(
            DOMAIN,
            SERVICE_IMPORT_FROM_RECORDER,
            {"exclude_entities": ["sensor.noisy"]},
            blocking=True,
        )
        await hass.async_block_till_done()

    async def test_import_from_recorder_accepts_exclude_attributes(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Must not raise a schema validation error for a well-formed list.
        await hass.services.async_call(
            DOMAIN,
            SERVICE_IMPORT_FROM_RECORDER,
            {"exclude_attributes": ["battery_level"]},
            blocking=True,
        )
        await hass.async_block_till_done()

    async def test_import_from_recorder_passes_configured_filters_to_importer(
        self, hass: HomeAssistant, patched_factory
    ) -> None:
        entry = _make_entry(
            hass,
            **{
                CONF_EXCLUDE_DOMAINS: ["binary_sensor"],
                CONF_EXCLUDE_ENTITIES: ["sensor.noisy"],
                CONF_EXCLUDE_ATTRIBUTES: ["battery_level"],
            },
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        mock_importer = MagicMock()
        mock_importer.run = AsyncMock(return_value=0)
        with patch(
            "custom_components.ha_recorder_ext.importer.RecorderImporter",
            return_value=mock_importer,
        ) as mock_importer_cls:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_IMPORT_FROM_RECORDER,
                {"exclude_attributes": ["signal_strength"]},
                blocking=True,
            )
            await hass.async_block_till_done()

        mock_importer_cls.assert_called_once_with(
            hass,
            coordinator.backend,
            coordinator.exclude_domains,
            coordinator.exclude_entities,
            coordinator.exclude_attributes,
        )
        mock_importer.run.assert_awaited_once()
        args = mock_importer.run.await_args.args
        assert args[3] is None  # exclude_entities not passed in this call
        assert args[4] == ["signal_strength"]  # exclude_attributes forwarded

    async def test_import_from_external_db_passes_configured_filters_to_importer(
        self, hass: HomeAssistant, patched_factory, tmp_path
    ) -> None:
        entry = _make_entry(
            hass,
            **{
                CONF_EXCLUDE_DOMAINS: ["binary_sensor"],
                CONF_EXCLUDE_ENTITIES: ["sensor.noisy"],
                CONF_EXCLUDE_ATTRIBUTES: ["battery_level"],
            },
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = entry.runtime_data
        mock_reader = AsyncMock()
        mock_importer = MagicMock()
        mock_importer.run = AsyncMock(return_value=0)
        with (
            patch(
                "custom_components.ha_recorder_ext.external_recorder_reader"
                ".create_external_recorder_reader",
                return_value=mock_reader,
            ),
            patch(
                "custom_components.ha_recorder_ext.importer.ExternalRecorderImporter",
                return_value=mock_importer,
            ) as mock_importer_cls,
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_IMPORT_FROM_EXTERNAL_DB,
                {
                    CONF_DB_TYPE: DB_TYPE_SQLITE,
                    CONF_DB_PATH: str(tmp_path / "external.db"),
                    "exclude_attributes": ["signal_strength"],
                },
                blocking=True,
            )
            await hass.async_block_till_done()

        mock_importer_cls.assert_called_once_with(
            hass,
            coordinator.backend,
            mock_reader,
            coordinator.exclude_domains,
            coordinator.exclude_entities,
            coordinator.exclude_attributes,
        )
        mock_importer.run.assert_awaited_once()
        args = mock_importer.run.await_args.args
        assert args[4] == ["signal_strength"]  # exclude_attributes forwarded


class TestUnloadDuringImport:
    @pytest.mark.parametrize(
        "service", [SERVICE_IMPORT_FROM_RECORDER, SERVICE_IMPORT_FROM_EXTERNAL_DB]
    )
    async def test_unload_cancels_the_import_before_closing_the_backend(
        self, hass: HomeAssistant, patched_factory, mock_backend, service: str
    ) -> None:
        events: list[str] = []
        started = asyncio.Event()

        async def _run_forever(*args: object) -> int:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                events.append("import cancelled")
                raise
            return 0

        importer = MagicMock()
        importer.run = _run_forever
        reader = AsyncMock()
        reader.close.side_effect = lambda: events.append("reader closed")
        mock_backend.close.side_effect = lambda: events.append("backend closed")
        data = {}
        if service == SERVICE_IMPORT_FROM_EXTERNAL_DB:
            data = {CONF_DB_TYPE: DB_TYPE_SQLITE, CONF_DB_PATH: "x.db"}

        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = entry.runtime_data
        package = "custom_components.ha_recorder_ext"
        with (
            patch(
                f"{package}.external_recorder_reader.create_external_recorder_reader",
                return_value=reader,
            ),
            patch(f"{package}.importer.RecorderImporter", return_value=importer),
            patch(
                f"{package}.importer.ExternalRecorderImporter", return_value=importer
            ),
        ):
            await hass.services.async_call(DOMAIN, service, data, blocking=True)
            async with asyncio.timeout(5):
                await started.wait()
            assert await hass.config_entries.async_unload(entry.entry_id)

        expected = ["import cancelled", "backend closed"]
        if service == SERVICE_IMPORT_FROM_EXTERNAL_DB:
            expected.insert(1, "reader closed")
        assert events == expected
        assert not coordinator.is_importing


class TestImportAndQueuedChanges:
    async def test_import_does_not_duplicate_changes_still_queued(
        self, hass: HomeAssistant, tmp_path
    ) -> None:
        from custom_components.ha_recorder_ext.importer import RecorderImporter

        database = tmp_path / "queued.db"
        entry = _make_entry(hass, **{CONF_DB_PATH: str(database)})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        states = []
        for value in ("a", "b", "c"):
            hass.states.async_set("sensor.queued", value)
            states.append(hass.states.get("sensor.queued"))
        await hass.async_block_till_done()

        async def _fetch_states(*args: object) -> dict:
            return {"sensor.queued": states}

        with patch.object(RecorderImporter, "_fetch_states", _fetch_states):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_IMPORT_FROM_RECORDER,
                {
                    "start_date": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
                    "entity_ids": ["sensor.queued"],
                },
                blocking=True,
            )
            await hass.async_block_till_done(wait_background_tasks=True)
        assert await hass.config_entries.async_unload(entry.entry_id)

        with sqlite3.connect(database) as conn:
            rows = conn.execute(
                "SELECT value_str FROM observations WHERE field = 'state' "
                "ORDER BY first_seen"
            ).fetchall()
        assert [row[0] for row in rows] == ["a", "b", "c"]

    async def test_unload_lets_the_flush_of_an_import_finish(
        self, hass: HomeAssistant, patched_factory, mock_backend
    ) -> None:
        events: list[str] = []
        writing = asyncio.Event()

        async def _slow_insert(*args: object) -> None:
            writing.set()
            await asyncio.sleep(0.05)

        mock_backend.insert_observation.side_effect = _slow_insert
        mock_backend.commit.side_effect = lambda: events.append("commit")
        mock_backend.close.side_effect = lambda: events.append("backend closed")
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        hass.states.async_set("sensor.queued", "1")
        await hass.async_block_till_done()

        await hass.services.async_call(
            DOMAIN, SERVICE_IMPORT_FROM_RECORDER, {}, blocking=True
        )
        async with asyncio.timeout(5):
            await writing.wait()
        assert await hass.config_entries.async_unload(entry.entry_id)

        assert events == ["commit", "backend closed"]


class TestImportDates:
    """How the import actions read start_date and end_date."""

    async def _run_import(
        self, hass: HomeAssistant, service: str, data: dict
    ) -> tuple[datetime, datetime]:
        """Call an import action and return the range given to the importer."""
        await hass.config.async_set_time_zone("Europe/Rome")
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        importer = MagicMock()
        importer.run = AsyncMock(return_value=0)
        if service == SERVICE_IMPORT_FROM_EXTERNAL_DB:
            data = {CONF_DB_TYPE: DB_TYPE_SQLITE, CONF_DB_PATH: "x.db", **data}
        package = "custom_components.ha_recorder_ext"
        with (
            patch(
                f"{package}.external_recorder_reader.create_external_recorder_reader",
                return_value=AsyncMock(),
            ),
            patch(f"{package}.importer.RecorderImporter", return_value=importer),
            patch(
                f"{package}.importer.ExternalRecorderImporter", return_value=importer
            ),
        ):
            await hass.services.async_call(DOMAIN, service, data, blocking=True)
            await hass.async_block_till_done()

        start, end = importer.run.await_args.args[:2]
        return start, end

    @pytest.mark.parametrize(
        "service", [SERVICE_IMPORT_FROM_RECORDER, SERVICE_IMPORT_FROM_EXTERNAL_DB]
    )
    async def test_explicit_offset_is_converted(
        self, hass: HomeAssistant, patched_factory, service: str
    ) -> None:
        start, end = await self._run_import(
            hass,
            service,
            {
                "start_date": "2026-01-01T00:00:00+02:00",
                "end_date": "2026-01-02T12:00:00Z",
            },
        )

        assert start == datetime(2025, 12, 31, 22, tzinfo=UTC)
        assert end == datetime(2026, 1, 2, 12, tzinfo=UTC)

    @pytest.mark.parametrize(
        "service", [SERVICE_IMPORT_FROM_RECORDER, SERVICE_IMPORT_FROM_EXTERNAL_DB]
    )
    async def test_value_without_offset_uses_home_assistant_time_zone(
        self, hass: HomeAssistant, patched_factory, service: str
    ) -> None:
        start, end = await self._run_import(
            hass,
            service,
            {"start_date": "2026-01-01", "end_date": "2026-07-01T12:00:00"},
        )

        # Rome is UTC+1 in January and UTC+2 in July
        assert start == datetime(2025, 12, 31, 23, tzinfo=UTC)
        assert end == datetime(2026, 7, 1, 10, tzinfo=UTC)

    @pytest.mark.parametrize(
        "service", [SERVICE_IMPORT_FROM_RECORDER, SERVICE_IMPORT_FROM_EXTERNAL_DB]
    )
    async def test_invalid_date_is_rejected(
        self, hass: HomeAssistant, patched_factory, service: str
    ) -> None:
        with pytest.raises(ServiceValidationError, match="Invalid date"):
            await self._run_import(hass, service, {"start_date": "yesterday"})


class TestFlushRollback:
    async def test_flush_rollback_on_commit_failure(self, hass: HomeAssistant) -> None:
        """When commit raises, rollback is called and the coordinator stays running."""
        backend = _mock_backend()
        backend.commit.side_effect = OSError("disk full")

        entry = _make_entry(hass)

        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=backend,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

            coordinator = entry.runtime_data
            from custom_components.ha_recorder_ext import _StateSnapshot

            coordinator._queue.put_nowait(
                _StateSnapshot("sensor.t", "1", {}, datetime.now(UTC))
            )
            await coordinator._flush()

        backend.rollback.assert_called_once()
        assert coordinator.is_running

    async def test_flush_begin_failure_requeues_snapshots(
        self, hass: HomeAssistant
    ) -> None:
        """When begin() raises (e.g. a timed-out dead connection), the queued
        snapshots must be put back for the next cycle rather than lost, and
        the failure must not propagate out of _flush()."""
        backend = _mock_backend()
        backend.begin.side_effect = TimeoutError("connection dead")

        entry = _make_entry(hass)

        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=backend,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

            coordinator = entry.runtime_data
            from custom_components.ha_recorder_ext import _StateSnapshot

            coordinator._queue.put_nowait(
                _StateSnapshot("sensor.t", "1", {}, datetime.now(UTC))
            )
            await coordinator._flush()  # must not raise

        backend.begin.assert_called_once()
        backend.commit.assert_not_called()
        assert coordinator.queue_size == 1

    async def test_flush_rollback_failure_does_not_raise(
        self, hass: HomeAssistant
    ) -> None:
        """If rollback() also fails after a failed commit(), _flush() must
        still not propagate — a broken connection on the way out must not
        crash the flush loop on top of the original commit failure."""
        backend = _mock_backend()
        backend.commit.side_effect = OSError("disk full")
        backend.rollback.side_effect = TimeoutError("connection dead")

        entry = _make_entry(hass)

        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=backend,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

            coordinator = entry.runtime_data
            from custom_components.ha_recorder_ext import _StateSnapshot

            coordinator._queue.put_nowait(
                _StateSnapshot("sensor.t", "1", {}, datetime.now(UTC))
            )
            await coordinator._flush()  # must not raise

        backend.rollback.assert_called_once()

    async def test_flush_loop_survives_exception_in_flush(
        self, hass: HomeAssistant
    ) -> None:
        """An unexpected exception out of _flush() must not kill the
        background flush loop — otherwise live recording would stop
        permanently and silently until the next HA restart."""
        backend = _mock_backend()
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_DB_TYPE: DB_TYPE_SQLITE,
                CONF_DB_PATH: "test.db",
                CONF_EXCLUDE_DOMAINS: [],
                CONF_EXCLUDE_ENTITIES: [],
                CONF_EXCLUDE_ATTRIBUTES: [],
            },
            options={CONF_FLUSH_INTERVAL: 0},
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=backend,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

            coordinator = entry.runtime_data
            coordinator._flush = AsyncMock(side_effect=RuntimeError("boom"))

            for _ in range(5):
                await asyncio.sleep(0)

            assert coordinator._flush_task is not None
            assert not coordinator._flush_task.done()
            assert coordinator._flush.call_count >= 2

            # Restore a working _flush so unload's final flush doesn't raise.
            coordinator._flush = AsyncMock()
            assert await hass.config_entries.async_unload(entry.entry_id)


class TestFlushHealth:
    """Write-health tracking: counters, the Repairs issue and recovery."""

    @staticmethod
    async def _setup(hass: HomeAssistant, backend: MagicMock):
        entry = _make_entry(hass)
        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=backend,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
        return entry.runtime_data

    @staticmethod
    async def _flush_with(coordinator, count: int = 1) -> None:
        from custom_components.ha_recorder_ext import _StateSnapshot

        for i in range(count):
            coordinator._queue.put_nowait(
                _StateSnapshot(f"sensor.t{i}", "1", {}, datetime.now(UTC))
            )
        await coordinator._flush()

    @staticmethod
    def _issue(hass: HomeAssistant):
        return ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_RECORDING_FAILING)

    async def test_all_snapshots_failing_counts_as_failed_flush(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.get_or_create_entity.side_effect = RuntimeError("boom")
        coordinator = await self._setup(hass, backend)

        await self._flush_with(coordinator, count=2)

        assert coordinator.consecutive_failed_flushes == 1
        assert coordinator.failed_snapshots_total == 2
        assert coordinator.last_error_type == "RuntimeError"
        assert coordinator.last_error_at is not None
        assert coordinator.last_successful_write is None
        assert not coordinator.has_write_problem
        assert self._issue(hass) is None

    async def test_problem_and_issue_raised_at_threshold(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.get_or_create_entity.side_effect = RuntimeError("boom")
        coordinator = await self._setup(hass, backend)

        for _ in range(DEFAULT_FAILED_FLUSH_THRESHOLD):
            await self._flush_with(coordinator)

        assert coordinator.has_write_problem
        issue = self._issue(hass)
        assert issue is not None
        assert issue.severity == ir.IssueSeverity.ERROR
        assert issue.translation_placeholders == {"error_type": "RuntimeError"}

    async def test_recovery_clears_problem_and_issue(self, hass: HomeAssistant) -> None:
        backend = _mock_backend()
        backend.get_or_create_entity.side_effect = RuntimeError("boom")
        coordinator = await self._setup(hass, backend)
        for _ in range(DEFAULT_FAILED_FLUSH_THRESHOLD):
            await self._flush_with(coordinator)
        assert coordinator.has_write_problem

        backend.get_or_create_entity.side_effect = None
        backend.get_or_create_entity.return_value = __import__("uuid").uuid4()
        await self._flush_with(coordinator)

        assert coordinator.consecutive_failed_flushes == 0
        assert not coordinator.has_write_problem
        assert coordinator.last_successful_write is not None
        assert self._issue(hass) is None
        # The last error stays visible after recovery, for post-mortems.
        assert coordinator.last_error_type == "RuntimeError"

    async def test_partial_failure_is_not_a_failed_flush(
        self, hass: HomeAssistant
    ) -> None:
        """One bad entity must not keep the problem sensor on forever."""
        backend = _mock_backend()
        good_pk = __import__("uuid").uuid4()
        backend.get_or_create_entity.side_effect = [good_pk, RuntimeError("bad")]
        coordinator = await self._setup(hass, backend)

        await self._flush_with(coordinator, count=2)

        assert coordinator.consecutive_failed_flushes == 0
        assert coordinator.failed_snapshots_total == 1
        assert coordinator.last_successful_write is not None

    async def test_begin_failure_counts_but_does_not_lose_snapshots(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.begin.side_effect = OSError("db down")
        coordinator = await self._setup(hass, backend)

        await self._flush_with(coordinator, count=2)

        assert coordinator.consecutive_failed_flushes == 1
        assert coordinator.last_error_type == "OSError"
        # Re-queued for the next cycle, so not (yet) lost.
        assert coordinator.failed_snapshots_total == 0
        assert coordinator.queue_size == 2

    async def test_commit_failure_loses_the_whole_batch(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.commit.side_effect = OSError("disk full")
        coordinator = await self._setup(hass, backend)

        await self._flush_with(coordinator, count=3)

        assert coordinator.consecutive_failed_flushes == 1
        assert coordinator.failed_snapshots_total == 3
        assert coordinator.last_error_type == "OSError"
        assert coordinator.last_successful_write is None

    async def test_dropped_snapshots_are_counted(self, hass: HomeAssistant) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_DB_TYPE: DB_TYPE_SQLITE,
                CONF_DB_PATH: "test.db",
                CONF_EXCLUDE_DOMAINS: [],
                CONF_EXCLUDE_ENTITIES: [],
                CONF_EXCLUDE_ATTRIBUTES: [],
            },
            options={CONF_FLUSH_INTERVAL: 300, CONF_QUEUE_MAX_SIZE: 1},
        )
        entry.add_to_hass(hass)
        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=_mock_backend(),
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
            coordinator = entry.runtime_data
            from custom_components.ha_recorder_ext import _StateSnapshot

            while not coordinator._queue.full():
                coordinator._queue.put_nowait(
                    _StateSnapshot("sensor.x", "1", {}, datetime.now(UTC))
                )
            before = coordinator.dropped_snapshots_total

            hass.states.async_set("sensor.extra", "42")
            await hass.async_block_till_done()

        assert coordinator.dropped_snapshots_total == before + 1

    async def test_listeners_notified_after_flush(self, hass: HomeAssistant) -> None:
        coordinator = await self._setup(hass, _mock_backend())
        listener = MagicMock()
        coordinator.async_add_listener(listener)

        await self._flush_with(coordinator)

        listener.assert_called()

    async def test_stop_clears_open_issue(self, hass: HomeAssistant) -> None:
        backend = _mock_backend()
        backend.get_or_create_entity.side_effect = RuntimeError("boom")
        coordinator = await self._setup(hass, backend)
        for _ in range(DEFAULT_FAILED_FLUSH_THRESHOLD):
            await self._flush_with(coordinator)
        assert self._issue(hass) is not None

        await coordinator.stop()

        assert self._issue(hass) is None

    async def test_threshold_is_configurable_through_options(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.get_or_create_entity.side_effect = RuntimeError("boom")
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_DB_TYPE: DB_TYPE_SQLITE,
                CONF_DB_PATH: "test.db",
                CONF_EXCLUDE_DOMAINS: [],
                CONF_EXCLUDE_ENTITIES: [],
                CONF_EXCLUDE_ATTRIBUTES: [],
            },
            options={CONF_FAILED_FLUSH_THRESHOLD: 1},
        )
        entry.add_to_hass(hass)
        with patch(
            "custom_components.ha_recorder_ext.create_backend",
            return_value=backend,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
        coordinator = entry.runtime_data

        assert coordinator.failed_flush_threshold == 1
        await self._flush_with(coordinator)

        assert coordinator.has_write_problem
        assert self._issue(hass) is not None

    async def test_default_threshold_when_option_missing(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = await self._setup(hass, _mock_backend())
        assert coordinator.failed_flush_threshold == DEFAULT_FAILED_FLUSH_THRESHOLD


_NOW = datetime(2026, 5, 6, 12, 0, 0, tzinfo=UTC)


def _minutes_ago(minutes: float) -> datetime:
    return _NOW - timedelta(minutes=minutes)


@pytest.fixture
async def history_entry(hass: HomeAssistant, tmp_path: Path):
    """A set-up entry on a real SQLite database holding some history."""
    backend = SQLiteBackend(tmp_path / "history.db")
    with (
        patch("custom_components.ha_recorder_ext.create_backend", return_value=backend),
        patch(
            "custom_components.ha_recorder_ext.history_service.dt_util.utcnow",
            return_value=_NOW,
        ),
    ):
        entry = _make_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pk = await backend.get_or_create_entity("climate.room", "climate", _NOW)
        for field, minute, value in (
            ("state", 120, "heat"),
            ("state", 60, "off"),
            ("current_temperature", 120, 20.0),
            ("current_temperature", 90, 21.5),
        ):
            await backend.insert_observation(
                ObservationRecord(
                    id=uuid7(),
                    entity_pk=pk,
                    field_name=field,
                    first_seen=_minutes_ago(minute),
                    last_seen=_minutes_ago(minute),
                    **serialize(value),
                )
            )
        yield entry
        await hass.config_entries.async_unload(entry.entry_id)


async def _history(
    hass: HomeAssistant,
    service: str = SERVICE_GET_HISTORY,
    context: Context | None = None,
    **data: object,
) -> dict:
    data.setdefault("entity_id", "climate.room")
    data.setdefault("start_time", _minutes_ago(180).isoformat())
    response = await hass.services.async_call(
        DOMAIN,
        service,
        data,
        blocking=True,
        return_response=True,
        context=context,
    )
    assert response is not None
    return response


class TestHistoryServices:
    async def test_state_history(self, hass: HomeAssistant, history_entry) -> None:
        response = await _history(hass)

        assert response == {
            "items": [
                {
                    "start": _minutes_ago(120).isoformat(),
                    "end": _minutes_ago(60).isoformat(),
                    "state": "heat",
                },
                {
                    "start": _minutes_ago(60).isoformat(),
                    "end": _NOW.isoformat(),
                    "state": "off",
                },
            ],
            "total": 2,
            "summary": {
                "first": "heat",
                "last": "off",
                "time_in_value": {"heat": 3600.0, "off": 3600.0},
            },
        }

    async def test_attribute_history(self, hass: HomeAssistant, history_entry) -> None:
        response = await _history(
            hass, SERVICE_GET_ATTRIBUTE_HISTORY, attribute="current_temperature"
        )

        assert [(i["value"], i["start"]) for i in response["items"]] == [
            (20.0, _minutes_ago(120).isoformat()),
            (21.5, _minutes_ago(90).isoformat()),
        ]
        assert response["summary"]["min"] == 20.0
        assert response["summary"]["max"] == 21.5
        assert "next_start" not in response

    async def test_paging_returns_next_start(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        first = await _history(hass, limit=1)

        assert [i["state"] for i in first["items"]] == ["heat"]
        assert first["total"] == 2
        assert first["next_start"] == _minutes_ago(60).isoformat()

        second = await _history(hass, limit=1, start_time=first["next_start"])

        assert [i["state"] for i in second["items"]] == ["off"]
        assert "next_start" not in second

    async def test_end_time_in_the_future_stops_at_now(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        response = await _history(hass, end_time=(_NOW + timedelta(days=1)).isoformat())

        assert response["items"][-1]["end"] == _NOW.isoformat()

    async def test_a_time_without_offset_is_read_in_the_home_assistant_zone(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        await hass.config.async_set_time_zone("Europe/Rome")  # UTC+2 in May

        response = await _history(hass, start_time="2026-05-06 11:00:00")

        # 11:00 in Rome is 09:00 UTC, before the first recording at 10:00 UTC.
        # Read as UTC it would be 11:00 and the first item would start there.
        assert response["items"][0]["start"] == _minutes_ago(120).isoformat()

    async def test_services_are_removed_on_unload(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        for service in (SERVICE_GET_HISTORY, SERVICE_GET_ATTRIBUTE_HISTORY):
            assert hass.services.has_service(DOMAIN, service)

        assert await hass.config_entries.async_unload(history_entry.entry_id)

        for service in (SERVICE_GET_HISTORY, SERVICE_GET_ATTRIBUTE_HISTORY):
            assert not hass.services.has_service(DOMAIN, service)

    async def test_an_entity_never_recorded_is_an_error(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        with pytest.raises(ServiceValidationError) as err:
            await _history(hass, entity_id="sensor.unknown")

        assert err.value.translation_key == "entity_not_recorded"

    async def test_a_start_in_the_future_is_an_error(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        with pytest.raises(ServiceValidationError) as err:
            await _history(hass, start_time=(_NOW + timedelta(minutes=1)).isoformat())

        assert err.value.translation_key == "start_time_in_future"

    async def test_an_end_not_after_the_start_is_an_error(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        start = _minutes_ago(30).isoformat()
        with pytest.raises(ServiceValidationError) as err:
            await _history(hass, start_time=start, end_time=start)

        assert err.value.translation_key == "end_time_not_after_start_time"

    @pytest.mark.parametrize("limit", [0, 1001, "many"])
    async def test_the_limit_is_bounded(
        self, hass: HomeAssistant, history_entry, limit: object
    ) -> None:
        with pytest.raises(vol.Invalid):
            await _history(hass, limit=limit)

    async def test_the_attribute_is_required_for_attribute_history(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        with pytest.raises(vol.Invalid):
            await _history(hass, SERVICE_GET_ATTRIBUTE_HISTORY)

    async def test_a_call_without_a_user_is_allowed(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        assert (await _history(hass, context=Context()))["total"] == 2

    async def test_a_non_admin_user_can_read(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
        user = await hass.auth.async_create_user("Guest", group_ids=[GROUP_ID_USER])
        assert not user.is_admin

        response = await _history(hass, context=Context(user_id=user.id))

        assert response["total"] == 2

    async def test_a_user_who_may_not_read_the_entity_is_refused(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        user = MagicMock()
        user.permissions.check_entity.return_value = False
        with (
            patch.object(hass.auth, "async_get_user", AsyncMock(return_value=user)),
            pytest.raises(Unauthorized),
        ):
            await _history(hass, context=Context(user_id="some-user"))

        user.permissions.check_entity.assert_called_once_with("climate.room", "read")

    async def test_an_unknown_user_is_refused(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        with pytest.raises(UnknownUser):
            await _history(hass, context=Context(user_id="nobody"))

    async def test_a_refused_user_learns_nothing_about_the_entity(
        self, hass: HomeAssistant, history_entry
    ) -> None:
        """The permission check comes before the lookup of the entity."""
        user = MagicMock()
        user.permissions.check_entity.return_value = False
        with (
            patch.object(hass.auth, "async_get_user", AsyncMock(return_value=user)),
            pytest.raises(Unauthorized),
        ):
            await _history(
                hass, entity_id="sensor.unknown", context=Context(user_id="u")
            )


class TestEntityRename:
    """The history follows a changed entity_id, as in Home Assistant's recorder."""

    async def test_history_follows_a_rename_made_in_the_registry(
        self, hass: HomeAssistant, tmp_path
    ) -> None:
        database = tmp_path / "rename.db"
        # Set up first, so that the entity hears of the rename before we do
        assert await async_setup_component(
            hass, "input_boolean", {"input_boolean": {"old": {}}}
        )
        entry = _make_entry(hass, **{CONF_DB_PATH: str(database)})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        er.async_get(hass).async_update_entity(
            "input_boolean.old", new_entity_id="input_boolean.new"
        )
        await hass.async_block_till_done()
        await hass.services.async_call(
            "input_boolean",
            "turn_on",
            {"entity_id": "input_boolean.new"},
            blocking=True,
        )
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(entry.entry_id)

        with sqlite3.connect(database) as conn:
            rows = conn.execute(
                "SELECT e.entity_id, o.value_str FROM observations o "
                "JOIN entities e ON e.id = o.entity_pk "
                "WHERE o.field = 'state' AND e.domain = 'input_boolean' "
                "ORDER BY o.first_seen"
            ).fetchall()
            entities = conn.execute(
                "SELECT entity_id FROM entities WHERE domain = 'input_boolean'"
            ).fetchall()
        assert entities == [("input_boolean.new",)]
        assert rows == [("input_boolean.new", "off"), ("input_boolean.new", "on")]

    async def _setup(
        self, hass: HomeAssistant, backend: MagicMock, **options: int
    ) -> RecorderCoordinator:
        coordinator = RecorderCoordinator(hass, backend, {}, options)
        await coordinator.start()
        return coordinator

    def _queue_rename_and_change(self, coordinator: RecorderCoordinator) -> None:
        coordinator._queue.put_nowait(_Rename("sensor.old", "sensor.new"))
        coordinator._queue.put_nowait(
            _StateSnapshot("sensor.new", "1", {}, datetime.now(UTC))
        )

    async def test_failed_rename_holds_back_what_follows(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.rename_entity.side_effect = [OSError("db"), RenameResult.RENAMED]
        coordinator = await self._setup(hass, backend)
        self._queue_rename_and_change(coordinator)

        await coordinator._flush()

        backend.get_or_create_entity.assert_not_called()
        assert coordinator.queue_size == 2
        assert coordinator.consecutive_failed_flushes == 1

        await coordinator._flush()

        assert backend.rename_entity.await_count == 2
        backend.get_or_create_entity.assert_awaited_once()
        assert coordinator.queue_size == 0
        assert coordinator.consecutive_failed_flushes == 0
        await coordinator.stop()

    async def test_rename_is_given_up_after_repeated_failures(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        backend.rename_entity.side_effect = OSError("db")
        coordinator = await self._setup(hass, backend)
        self._queue_rename_and_change(coordinator)

        for _ in range(RENAME_MAX_ATTEMPTS):
            await coordinator._flush()

        assert backend.rename_entity.await_count == RENAME_MAX_ATTEMPTS
        backend.get_or_create_entity.assert_awaited_once()
        assert coordinator.queue_size == 0
        assert coordinator.failed_snapshots_total == 1
        await coordinator.stop()

    async def test_commit_failure_keeps_the_rename(self, hass: HomeAssistant) -> None:
        backend = _mock_backend()
        backend.commit.side_effect = [OSError("disk full"), None]
        coordinator = await self._setup(hass, backend)
        self._queue_rename_and_change(coordinator)

        await coordinator._flush()

        assert coordinator.queue_size == 1
        assert coordinator.failed_snapshots_total == 1

        await coordinator._flush()

        assert backend.rename_entity.await_count == 2
        await coordinator.stop()

    async def test_requeued_items_stay_ahead_of_newer_ones(
        self, hass: HomeAssistant
    ) -> None:
        backend = _mock_backend()
        coordinator = await self._setup(hass, backend)
        coordinator._queue.put_nowait(_Rename("sensor.old", "sensor.new"))

        async def _fail() -> None:
            # A change reported while the database was not answering
            coordinator._queue.put_nowait(
                _StateSnapshot("sensor.new", "1", {}, datetime.now(UTC))
            )
            raise TimeoutError

        backend.begin.side_effect = _fail
        await coordinator._flush()

        assert isinstance(coordinator._queue.get_nowait(), _Rename)
        await coordinator.stop()

    async def test_rename_goes_ahead_of_states_already_under_the_new_id(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = await self._setup(hass, _mock_backend())
        # Left by an earlier entity that had the same entity_id
        before = _StateSnapshot(
            "sensor.new", "1", {}, datetime.now(UTC) - timedelta(minutes=1)
        )
        after = _StateSnapshot(
            "sensor.new", "2", {}, datetime.now(UTC) + timedelta(minutes=1)
        )
        coordinator._queue.put_nowait(before)
        coordinator._queue.put_nowait(after)

        hass.bus.async_fire(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            {
                "action": "update",
                "old_entity_id": "sensor.old",
                "entity_id": "sensor.new",
                "changes": {},
            },
        )
        await hass.async_block_till_done()

        queued = [coordinator._queue.get_nowait() for _ in range(3)]
        assert queued == [before, _Rename("sensor.old", "sensor.new"), after]
        await coordinator.stop()

    async def test_rename_of_an_own_entity_keeps_it_unrecorded(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = await self._setup(hass, _mock_backend())
        coordinator.register_own_entity("binary_sensor.own")

        hass.bus.async_fire(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            {
                "action": "update",
                "old_entity_id": "binary_sensor.own",
                "entity_id": "binary_sensor.renamed",
                "changes": {},
            },
        )
        hass.states.async_set("binary_sensor.renamed", "on")
        await hass.async_block_till_done()

        assert coordinator.queue_size == 0
        await coordinator.stop()

    async def test_rename_is_reported_when_the_queue_is_full(
        self, hass: HomeAssistant, caplog: pytest.LogCaptureFixture
    ) -> None:
        coordinator = await self._setup(
            hass, _mock_backend(), **{CONF_QUEUE_MAX_SIZE: 1}
        )
        coordinator._queue.put_nowait(
            _StateSnapshot("sensor.t", "1", {}, datetime.now(UTC))
        )

        hass.bus.async_fire(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            {
                "action": "update",
                "old_entity_id": "sensor.old",
                "entity_id": "sensor.new",
                "changes": {},
            },
        )
        await hass.async_block_till_done()

        assert "will not follow its rename" in caplog.text
        await coordinator.stop()
