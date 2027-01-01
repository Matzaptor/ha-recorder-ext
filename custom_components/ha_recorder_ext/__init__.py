from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, EVENT_STATE_CHANGED
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    ServiceCall,
    callback,
)
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    CONF_DB_HOST,
    CONF_DB_NAME,
    CONF_DB_PASSWORD,
    CONF_DB_PATH,
    CONF_DB_PORT,
    CONF_DB_TYPE,
    CONF_DB_USERNAME,
    CONF_EXCLUDE_ATTRIBUTES,
    CONF_EXCLUDE_DOMAINS,
    CONF_EXCLUDE_ENTITIES,
    CONF_FAILED_FLUSH_THRESHOLD,
    CONF_FLUSH_INTERVAL,
    CONF_QUEUE_MAX_SIZE,
    DB_TYPE_MYSQL,
    DB_TYPE_POSTGRESQL,
    DB_TYPE_SQLITE,
    DEFAULT_FAILED_FLUSH_THRESHOLD,
    DEFAULT_FLUSH_INTERVAL,
    DEFAULT_QUEUE_MAX_SIZE,
    DOMAIN,
    ISSUE_RECORDING_FAILING,
    RENAME_MAX_ATTEMPTS,
    SERVICE_IMPORT_FROM_EXTERNAL_DB,
    SERVICE_IMPORT_FROM_RECORDER,
)
from .history_service import async_register_history_services
from .storage.base import ObservationRecord, RenameResult, StorageBackend
from .storage.factory import create_backend
from .storage.serialization import serialize, values_equal
from .storage.uuid7 import uuid7

PLATFORMS: list[str] = ["binary_sensor"]

_SERVICE_IMPORT_SCHEMA = vol.Schema(
    {
        vol.Optional("start_date"): cv.string,
        vol.Optional("end_date"): cv.string,
        vol.Optional("entity_ids"): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional("exclude_entities"): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional("exclude_attributes"): vol.All(cv.ensure_list, [cv.string]),
    }
)

_SERVICE_IMPORT_EXTERNAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DB_TYPE): vol.In(
            [DB_TYPE_SQLITE, DB_TYPE_MYSQL, DB_TYPE_POSTGRESQL]
        ),
        vol.Optional(CONF_DB_PATH): cv.string,
        vol.Optional(CONF_DB_HOST): cv.string,
        vol.Optional(CONF_DB_PORT): cv.port,
        vol.Optional(CONF_DB_NAME): cv.string,
        vol.Optional(CONF_DB_USERNAME): cv.string,
        vol.Optional(CONF_DB_PASSWORD): cv.string,
        vol.Optional("start_date"): cv.string,
        vol.Optional("end_date"): cv.string,
        vol.Optional("entity_ids"): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional("exclude_entities"): vol.All(cv.ensure_list, [cv.entity_id]),
        vol.Optional("exclude_attributes"): vol.All(cv.ensure_list, [cv.string]),
    }
)

_EXTERNAL_SERVER_REQUIRED_FIELDS = (
    CONF_DB_HOST,
    CONF_DB_PORT,
    CONF_DB_NAME,
    CONF_DB_USERNAME,
    CONF_DB_PASSWORD,
)

_LOGGER = logging.getLogger(__name__)

_IMPORT_CANCELLED = (
    "%s cancelled before completion; run it again to import what is missing"
)


@dataclass
class _StateSnapshot:
    entity_id: str
    state: str
    attributes: dict[str, Any]
    ts: datetime


@dataclass
class _Rename:
    """A changed entity_id, queued in order with the snapshots around it."""

    entity_id: str
    new_entity_id: str
    attempts: int = 0


def _parse_service_date(raw: str) -> datetime:
    """Parse a date or datetime given to an import action and return it in UTC.

    An explicit offset is converted. A value without one is read in the time
    zone configured in Home Assistant.
    """
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as err:
        raise ServiceValidationError(
            f"Invalid date {raw!r}: expected an ISO 8601 date or datetime"
        ) from err
    return dt_util.as_utc(value)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    backend = create_backend(entry.data, hass.config.config_dir)
    try:
        await backend.initialize()
    except Exception as err:
        raise ConfigEntryNotReady(
            f"Failed to initialize storage backend: {err}"
        ) from err

    coordinator = RecorderCoordinator(hass, backend, entry.data, entry.options)
    await coordinator.start()
    entry.runtime_data = coordinator

    async def _handle_import(call: ServiceCall) -> None:
        from .importer import RecorderImporter

        if coordinator.is_importing:
            raise ServiceValidationError(
                "An import is already in progress; wait for it to finish "
                "(see the Import in progress sensor) before starting another."
            )

        now = datetime.now(UTC)
        raw_start: str | None = call.data.get("start_date")
        raw_end: str | None = call.data.get("end_date")
        entity_ids: list[str] | None = call.data.get("entity_ids")
        exclude_entities: list[str] | None = call.data.get("exclude_entities")
        exclude_attributes: list[str] | None = call.data.get("exclude_attributes")

        start_time: datetime | None = (
            _parse_service_date(raw_start) if raw_start else None
        )
        end_time = _parse_service_date(raw_end) if raw_end else now

        importer = RecorderImporter(
            hass,
            coordinator.backend,
            coordinator.exclude_domains,
            coordinator.exclude_entities,
            coordinator.exclude_attributes,
        )

        # Set synchronously (no `await` between the is_importing check above and
        # this call) so two rapid, back-to-back service calls can't both pass
        # the check before either one claims the lock.
        coordinator.async_set_importing(True)

        async def _run() -> None:
            try:
                # The importer skips what is stored, so store what is queued
                await coordinator.async_flush()
                count = await importer.run(
                    start_time,
                    end_time,
                    entity_ids or None,
                    exclude_entities,
                    exclude_attributes,
                )
                coordinator.async_set_importing(False, count)
            except asyncio.CancelledError:
                _LOGGER.warning(_IMPORT_CANCELLED, SERVICE_IMPORT_FROM_RECORDER)
                coordinator.async_set_importing(False)
                raise
            except Exception:
                _LOGGER.exception("import_from_recorder task failed")
                coordinator.async_set_importing(False)

        coordinator.async_start_import(entry, _run())

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_IMPORT_FROM_RECORDER,
        _handle_import,
        schema=_SERVICE_IMPORT_SCHEMA,
    )
    entry.async_on_unload(
        lambda: hass.services.async_remove(DOMAIN, SERVICE_IMPORT_FROM_RECORDER)
    )

    async def _handle_import_external(call: ServiceCall) -> None:
        from .external_recorder_reader import create_external_recorder_reader
        from .importer import ExternalRecorderImporter

        if coordinator.is_importing:
            raise ServiceValidationError(
                "An import is already in progress; wait for it to finish "
                "(see the Import in progress sensor) before starting another."
            )

        db_type = call.data[CONF_DB_TYPE]
        if db_type == DB_TYPE_SQLITE and not call.data.get(CONF_DB_PATH):
            raise ServiceValidationError("db_path is required when db_type is 'sqlite'")
        if db_type in (DB_TYPE_MYSQL, DB_TYPE_POSTGRESQL):
            missing = [
                field
                for field in _EXTERNAL_SERVER_REQUIRED_FIELDS
                if not call.data.get(field)
            ]
            if missing:
                raise ServiceValidationError(
                    f"Missing required field(s) for db_type={db_type!r}: "
                    f"{', '.join(missing)}"
                )

        now = datetime.now(UTC)
        raw_start: str | None = call.data.get("start_date")
        raw_end: str | None = call.data.get("end_date")
        entity_ids: list[str] | None = call.data.get("entity_ids")
        exclude_entities: list[str] | None = call.data.get("exclude_entities")
        exclude_attributes: list[str] | None = call.data.get("exclude_attributes")

        start_time: datetime | None = (
            _parse_service_date(raw_start) if raw_start else None
        )
        end_time = _parse_service_date(raw_end) if raw_end else now

        reader = create_external_recorder_reader(db_type, dict(call.data))
        importer = ExternalRecorderImporter(
            hass,
            coordinator.backend,
            reader,
            coordinator.exclude_domains,
            coordinator.exclude_entities,
            coordinator.exclude_attributes,
        )

        # Set synchronously (no `await` between the is_importing check above and
        # this call) so two rapid, back-to-back service calls can't both pass
        # the check before either one claims the lock.
        coordinator.async_set_importing(True)

        async def _run() -> None:
            try:
                await reader.connect()
                try:
                    # The importer skips what is stored, so store what is queued
                    await coordinator.async_flush()
                    count = await importer.run(
                        start_time,
                        end_time,
                        entity_ids or None,
                        exclude_entities,
                        exclude_attributes,
                    )
                    coordinator.async_set_importing(False, count)
                finally:
                    await reader.close()
            except asyncio.CancelledError:
                _LOGGER.warning(_IMPORT_CANCELLED, SERVICE_IMPORT_FROM_EXTERNAL_DB)
                coordinator.async_set_importing(False)
                raise
            except Exception:
                _LOGGER.exception("import_from_external_db task failed")
                coordinator.async_set_importing(False)

        coordinator.async_start_import(entry, _run())

    # Admin-only: this service takes an arbitrary file path or database
    # host/credentials from the caller, so it must not be callable by regular users.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_IMPORT_FROM_EXTERNAL_DB,
        _handle_import_external,
        schema=_SERVICE_IMPORT_EXTERNAL_SCHEMA,
    )
    entry.async_on_unload(
        lambda: hass.services.async_remove(DOMAIN, SERVICE_IMPORT_FROM_EXTERNAL_DB)
    )

    for remove_history_service in async_register_history_services(hass, backend):
        entry.async_on_unload(remove_history_service)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator: RecorderCoordinator = entry.runtime_data
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await coordinator.stop()
    return unloaded


class RecorderCoordinator:
    def __init__(
        self,
        hass: HomeAssistant,
        backend: StorageBackend,
        data: Mapping[str, Any],
        options: Mapping[str, Any] | None = None,
    ) -> None:
        self._hass = hass
        self._backend = backend
        self._stopped = False

        opts = options or {}
        self._flush_interval: int = opts.get(
            CONF_FLUSH_INTERVAL, DEFAULT_FLUSH_INTERVAL
        )
        queue_max: int = opts.get(CONF_QUEUE_MAX_SIZE, DEFAULT_QUEUE_MAX_SIZE)
        self._failed_flush_threshold: int = opts.get(
            CONF_FAILED_FLUSH_THRESHOLD, DEFAULT_FAILED_FLUSH_THRESHOLD
        )

        self._queue: asyncio.Queue[_StateSnapshot | _Rename] = asyncio.Queue(
            maxsize=queue_max
        )
        self._flush_task: asyncio.Task[None] | None = None
        # Held for a whole flush, so that stop() never interrupts one
        self._flush_lock = asyncio.Lock()
        self._import_task: asyncio.Task[None] | None = None
        self._unsub_states: Callable[[], None] | None = None
        self._unsub_stop: Callable[[], None] | None = None
        self._unsub_registry: Callable[[], None] | None = None
        self._last_flush: datetime | None = None
        self._last_successful_write: datetime | None = None
        self._consecutive_failed_flushes: int = 0
        self._failed_snapshots_total: int = 0
        self._dropped_snapshots_total: int = 0
        self._last_error_type: str | None = None
        self._last_error_at: datetime | None = None
        self._issue_error_type: str | None = None
        self._is_importing: bool = False
        self._last_import_count: int | None = None
        self._listeners: set[Callable[[], None]] = set()
        self._own_entity_ids: set[str] = set()

        # Options take precedence over data so filters can be updated via
        # the options flow without re-adding the integration.
        self._exclude_domains: frozenset[str] = frozenset(
            opts.get(CONF_EXCLUDE_DOMAINS, data.get(CONF_EXCLUDE_DOMAINS, []))
        )
        self._exclude_entities: frozenset[str] = frozenset(
            opts.get(CONF_EXCLUDE_ENTITIES, data.get(CONF_EXCLUDE_ENTITIES, []))
        )
        self._exclude_attributes: frozenset[str] = frozenset(
            opts.get(CONF_EXCLUDE_ATTRIBUTES, data.get(CONF_EXCLUDE_ATTRIBUTES, []))
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @property
    def backend(self) -> StorageBackend:
        return self._backend

    @property
    def is_importing(self) -> bool:
        return self._is_importing

    @property
    def last_import_count(self) -> int | None:
        return self._last_import_count

    def async_add_listener(
        self, update_callback: Callable[[], None]
    ) -> Callable[[], None]:
        """Register a listener for coordinator state changes. Returns unsubscribe callable."""
        self._listeners.add(update_callback)

        @callback
        def _remove() -> None:
            self._listeners.discard(update_callback)

        return _remove

    @callback
    def _async_notify_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def async_set_importing(self, importing: bool, count: int | None = None) -> None:
        self._is_importing = importing
        if count is not None:
            self._last_import_count = count
        self._async_notify_listeners()

    @callback
    def async_start_import(
        self, entry: ConfigEntry, import_coro: Coroutine[Any, Any, None]
    ) -> None:
        """Run an import in the background; stop() cancels it."""
        self._import_task = entry.async_create_background_task(
            self._hass, import_coro, f"{DOMAIN} import"
        )

    async def async_flush(self) -> None:
        """Write what is queued, without waiting for the next interval."""
        await self._flush()

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def is_running(self) -> bool:
        return not self._stopped

    @property
    def last_flush(self) -> datetime | None:
        return self._last_flush

    @property
    def last_successful_write(self) -> datetime | None:
        """Time of the last flush that committed at least one observation."""
        return self._last_successful_write

    @property
    def consecutive_failed_flushes(self) -> int:
        return self._consecutive_failed_flushes

    @property
    def failed_snapshots_total(self) -> int:
        """Snapshots that could not be stored since startup (their data is lost)."""
        return self._failed_snapshots_total

    @property
    def dropped_snapshots_total(self) -> int:
        """Snapshots discarded since startup because the queue was full."""
        return self._dropped_snapshots_total

    @property
    def last_error_type(self) -> str | None:
        """Exception class name of the last write error (never the message)."""
        return self._last_error_type

    @property
    def last_error_at(self) -> datetime | None:
        return self._last_error_at

    @property
    def failed_flush_threshold(self) -> int:
        return self._failed_flush_threshold

    @property
    def has_write_problem(self) -> bool:
        return self._consecutive_failed_flushes >= self._failed_flush_threshold

    @property
    def flush_interval(self) -> int:
        return self._flush_interval

    @property
    def exclude_domains(self) -> frozenset[str]:
        return self._exclude_domains

    @property
    def exclude_entities(self) -> frozenset[str]:
        return self._exclude_entities

    @property
    def exclude_attributes(self) -> frozenset[str]:
        return self._exclude_attributes

    def register_own_entity(self, entity_id: str) -> None:
        """Exclude an entity owned by this integration from being logged."""
        self._own_entity_ids.add(entity_id)

    def _should_track_entity(self, entity_id: str) -> bool:
        domain = entity_id.split(".")[0]
        return (
            domain not in self._exclude_domains
            and entity_id not in self._exclude_entities
            and entity_id not in self._own_entity_ids
        )

    def _should_track_attribute(self, attr_name: str) -> bool:
        return attr_name not in self._exclude_attributes

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        for state in self._hass.states.async_all():
            if not self._should_track_entity(state.entity_id):
                continue
            snap = _StateSnapshot(
                entity_id=state.entity_id,
                state=state.state,
                attributes=dict(state.attributes),
                ts=state.last_updated,
            )
            try:
                self._queue.put_nowait(snap)
            except asyncio.QueueFull:
                self._dropped_snapshots_total += 1
                _LOGGER.warning(
                    "Queue full during initial snapshot, skipping %s", state.entity_id
                )

        self._unsub_states = self._hass.bus.async_listen(
            EVENT_STATE_CHANGED, self._on_state_changed
        )
        self._unsub_registry = self._hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, self._on_entity_registry_updated
        )
        self._unsub_stop = self._hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._on_ha_stop
        )
        self._flush_task = asyncio.create_task(self._flush_loop())

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._async_notify_listeners()

        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None
        if self._unsub_registry is not None:
            self._unsub_registry()
            self._unsub_registry = None
        if self._unsub_stop is not None:
            self._unsub_stop()
            self._unsub_stop = None
        # Cancel between two flushes: a flush interrupted inside its
        # transaction would never release the backend, and the final flush
        # below would wait for it forever. The import also writes to the
        # backend, so it has to end before close().
        async with self._flush_lock:
            for task in (self._import_task, self._flush_task):
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            self._import_task = self._flush_task = None

        await self._flush()
        self._clear_write_issue()
        await self._backend.close()

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    @callback
    def _on_state_changed(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        if new_state is None:
            return
        if not self._should_track_entity(new_state.entity_id):
            return
        snap = _StateSnapshot(
            entity_id=new_state.entity_id,
            state=new_state.state,
            attributes=dict(new_state.attributes),
            ts=new_state.last_updated,
        )
        try:
            self._queue.put_nowait(snap)
        except asyncio.QueueFull:
            self._dropped_snapshots_total += 1
            _LOGGER.warning(
                "Observation queue full, dropping state change for %s",
                new_state.entity_id,
            )

    @callback
    def _on_entity_registry_updated(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Queue a changed entity_id, so that the history follows it."""
        data = event.data
        if data["action"] != "update" or "old_entity_id" not in data:
            return
        entity_id = data["old_entity_id"]
        new_entity_id = data["entity_id"]
        if entity_id in self._own_entity_ids:
            self._own_entity_ids.add(new_entity_id)
            return
        self._queue_rename(_Rename(entity_id, new_entity_id), event.time_fired)

    @callback
    def _queue_rename(self, rename: _Rename, renamed_at: datetime) -> None:
        """Queue a rename ahead of what was reported under the new entity_id.

        Some versions of Home Assistant report the state under the new
        entity_id before they tell this listener about the rename.
        """
        if self._queue.full():
            _LOGGER.warning(
                "Observation queue full, the history of %s will not follow "
                "its rename to %s",
                rename.entity_id,
                rename.new_entity_id,
            )
            return
        queued: list[_StateSnapshot | _Rename] = []
        while not self._queue.empty():
            queued.append(self._queue.get_nowait())
        position = next(
            (
                index
                for index, item in enumerate(queued)
                if isinstance(item, _StateSnapshot)
                and item.entity_id == rename.new_entity_id
                and item.ts >= renamed_at
            ),
            len(queued),
        )
        queued.insert(position, rename)
        for item in queued:
            self._queue.put_nowait(item)

    @callback
    def _on_ha_stop(self, event: Event) -> None:
        # The one-time listener has already removed itself; clear our reference
        # so stop() does not try to cancel it again.
        self._unsub_stop = None
        self._hass.async_create_task(self._flush())

    # ------------------------------------------------------------------
    # Flush loop
    # ------------------------------------------------------------------

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(self._flush_interval)
            try:
                await self._flush()
            except Exception:
                # Never let a flush failure kill this loop: it runs unattended
                # in the background, so an uncaught exception here would
                # silently stop all future flushes (and live recording with
                # them) until the next HA restart, with nothing beyond a
                # generic "Task exception was never retrieved" asyncio warning
                # to explain why.
                _LOGGER.exception(
                    "Flush loop iteration failed; will retry on the next interval"
                )

    async def _flush(self) -> None:
        async with self._flush_lock:
            await self._write_queued()

    async def _write_queued(self) -> None:
        if self._queue.empty():
            return

        items: list[_StateSnapshot | _Rename] = []
        while not self._queue.empty():
            try:
                items.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if not items:
            return

        try:
            await self._backend.begin()
        except Exception as err:
            _LOGGER.exception(
                "Flush begin() failed; re-queueing %d item(s) for the next cycle",
                len(items),
            )
            self._requeue(items)
            self._record_flush_failure(err)
            return

        failed = 0
        last_error: Exception | None = None
        # What this flush handles, and what it leaves for the next one
        handled = items
        retry: list[_StateSnapshot | _Rename] = []
        for index, item in enumerate(items):
            try:
                async with self._backend.savepoint():
                    if isinstance(item, _Rename):
                        await self._apply_rename(item)
                    else:
                        await self._process_snapshot(item)
            except Exception as err:
                last_error = err
                if not isinstance(item, _Rename):
                    failed += 1
                    _LOGGER.exception(
                        "Failed to process snapshot for %s", item.entity_id
                    )
                    continue
                item.attempts += 1
                if item.attempts < RENAME_MAX_ATTEMPTS:
                    # Writing what follows would record the new entity_id
                    # before the old history had moved to it
                    _LOGGER.warning(
                        "Could not rename %s to %s, retrying at the next flush",
                        item.entity_id,
                        item.new_entity_id,
                        exc_info=True,
                    )
                    handled, retry = items[:index], items[index:]
                    break
                failed += 1
                _LOGGER.exception(
                    "Giving up renaming %s to %s: its history stays under the "
                    "old entity_id",
                    item.entity_id,
                    item.new_entity_id,
                )

        committed = False
        try:
            await self._backend.commit()
            committed = True
            self._last_flush = datetime.now(UTC)
        except Exception as err:
            last_error = err
            _LOGGER.exception("Flush commit failed, attempting rollback")
            try:
                await self._backend.rollback()
            except Exception:
                _LOGGER.exception("Flush rollback also failed")

        if failed:
            _LOGGER.warning(
                "Flush completed with %d failed item(s) out of %d",
                failed,
                len(handled),
            )

        # A rolled-back batch is lost in full, not just its failed snapshots,
        # except for the renames: losing one would split a history for good.
        if committed:
            self._failed_snapshots_total += failed
        else:
            renames = [item for item in handled if isinstance(item, _Rename)]
            self._failed_snapshots_total += len(handled) - len(renames)
            retry = [*renames, *retry]
        if retry:
            self._requeue(retry)

        # A flush counts as failed only when nothing was stored. A few bad
        # snapshots (e.g. one entity whose value the database rejects) must
        # not keep the problem sensor on forever; they show up in
        # failed_snapshots_total instead.
        if not committed or failed == len(handled):
            self._record_flush_failure(last_error)
        else:
            self._record_flush_success()

    def _record_flush_failure(self, err: Exception | None) -> None:
        self._consecutive_failed_flushes += 1
        self._last_error_type = type(err).__name__ if err is not None else "unknown"
        self._last_error_at = datetime.now(UTC)
        self._async_update_health()

    def _record_flush_success(self) -> None:
        self._consecutive_failed_flushes = 0
        self._last_successful_write = datetime.now(UTC)
        self._async_update_health()

    @callback
    def _async_update_health(self) -> None:
        """Sync the Repairs issue with the write health, then refresh entities."""
        if self.has_write_problem:
            # Re-create only on transition or when the error type changes, so
            # the issue text keeps pointing at the current failure.
            if self._issue_error_type != self._last_error_type:
                ir.async_create_issue(
                    self._hass,
                    DOMAIN,
                    ISSUE_RECORDING_FAILING,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key=ISSUE_RECORDING_FAILING,
                    translation_placeholders={
                        "error_type": self._last_error_type or "unknown"
                    },
                )
                self._issue_error_type = self._last_error_type
        else:
            self._clear_write_issue()
        self._async_notify_listeners()

    def _clear_write_issue(self) -> None:
        if self._issue_error_type is not None:
            ir.async_delete_issue(self._hass, DOMAIN, ISSUE_RECORDING_FAILING)
            self._issue_error_type = None

    def _requeue(self, items: list[_StateSnapshot | _Rename]) -> None:
        """Put items back ahead of what was queued since they were taken.

        The order matters to a rename. What does not fit, the newest first, is
        dropped.
        """
        newer: list[_StateSnapshot | _Rename] = []
        while not self._queue.empty():
            newer.append(self._queue.get_nowait())
        dropped = 0
        for item in (*items, *newer):
            try:
                self._queue.put_nowait(item)
            except asyncio.QueueFull:
                dropped += 1
        if dropped:
            self._dropped_snapshots_total += dropped
            _LOGGER.warning(
                "Observation queue full while re-queueing after a failed flush, "
                "dropped %d item(s)",
                dropped,
            )

    async def _apply_rename(self, rename: _Rename) -> None:
        result = await self._backend.rename_entity(
            rename.entity_id, rename.new_entity_id
        )
        if result is RenameResult.RENAMED:
            _LOGGER.info(
                "History of %s moved to %s", rename.entity_id, rename.new_entity_id
            )
        elif result is RenameResult.TARGET_EXISTS:
            _LOGGER.warning(
                "Cannot move the history of %s to %s because the new entity_id "
                "is already recorded",
                rename.entity_id,
                rename.new_entity_id,
            )

    async def _process_snapshot(self, snap: _StateSnapshot) -> None:
        domain = snap.entity_id.split(".")[0]
        entity_pk = await self._backend.get_or_create_entity(
            snap.entity_id, domain, snap.ts
        )
        await self._record_field(entity_pk, "state", snap.state, snap.ts)
        for attr_name, attr_value in snap.attributes.items():
            if self._should_track_attribute(attr_name):
                await self._record_field(entity_pk, attr_name, attr_value, snap.ts)

    async def _record_field(
        self,
        entity_pk: Any,
        field_name: str,
        raw_value: Any,
        ts: datetime,
    ) -> None:
        serialized = serialize(raw_value)
        latest = await self._backend.get_latest_observation(entity_pk, field_name)

        if latest is not None:
            latest_dict: dict[str, Any] = {
                "value_type": latest.value_type,
                "value_str": latest.value_str,
                "value_int": latest.value_int,
                "value_float": latest.value_float,
                "value_bool": latest.value_bool,
                "value_datetime": latest.value_datetime,
                "value_date": latest.value_date,
                "value_time": latest.value_time,
                "value_json": latest.value_json,
            }
            if values_equal(latest_dict, serialized):
                await self._backend.update_last_seen(latest.id, ts)
                return

        obs = ObservationRecord(
            id=uuid7(),
            entity_pk=entity_pk,
            field_name=field_name,
            value_type=serialized["value_type"],
            value_str=serialized.get("value_str"),
            value_int=serialized.get("value_int"),
            value_float=serialized.get("value_float"),
            value_bool=serialized.get("value_bool"),
            value_datetime=serialized.get("value_datetime"),
            value_date=serialized.get("value_date"),
            value_time=serialized.get("value_time"),
            value_json=serialized.get("value_json"),
            first_seen=ts,
            last_seen=ts,
        )
        await self._backend.insert_observation(obs)
