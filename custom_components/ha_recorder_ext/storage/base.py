from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
import uuid


@dataclass
class ObservationRecord:
    id: uuid.UUID
    entity_pk: uuid.UUID
    field_name: str
    value_type: str
    first_seen: datetime
    last_seen: datetime
    value_str: str | None = None
    value_int: int | None = None
    value_float: float | None = None
    value_bool: int | None = None  # 0 or 1; None when not applicable
    value_datetime: str | None = None  # ISO 8601 UTC
    value_date: str | None = None  # YYYY-MM-DD
    value_time: str | None = None  # HH:MM:SS[.ffffff]
    value_json: str | None = None  # JSON-encoded string


class RenameResult(Enum):
    """What rename_entity did."""

    RENAMED = auto()
    # The old entity_id has no history: nothing to move
    NOT_RECORDED = auto()
    # The new entity_id already has history: both are left as they are
    TARGET_EXISTS = auto()


class StorageBackend(ABC):
    @abstractmethod
    async def initialize(self) -> None: ...

    @abstractmethod
    async def get_or_create_entity(
        self, entity_id: str, domain: str, ts: datetime
    ) -> uuid.UUID: ...

    @abstractmethod
    async def get_latest_observation(
        self, entity_pk: uuid.UUID, field_name: str
    ) -> ObservationRecord | None: ...

    @abstractmethod
    async def insert_observation(self, obs: ObservationRecord) -> None: ...

    @abstractmethod
    async def update_last_seen(self, obs_id: uuid.UUID, ts: datetime) -> None: ...

    @abstractmethod
    async def has_observations_in_range(
        self,
        entity_pk: uuid.UUID,
        field_name: str,
        start: datetime,
        end: datetime,
    ) -> bool: ...

    @abstractmethod
    async def rename_entity(self, entity_id: str, new_entity_id: str) -> RenameResult:
        """Give a recorded entity a new entity_id, keeping its history.

        Histories are never merged: when new_entity_id is already recorded
        nothing changes. The domain of an entity cannot change.
        """

    @abstractmethod
    async def find_entity(self, entity_id: str) -> uuid.UUID | None:
        """Return the key of a recorded entity, or None when it was never recorded.

        Unlike get_or_create_entity this is read-only.
        """

    @abstractmethod
    async def get_observation_at(
        self, entity_pk: uuid.UUID, field_name: str, ts: datetime
    ) -> ObservationRecord | None:
        """Return the observation in effect at ts: the latest first seen at or before it."""

    @abstractmethod
    async def list_observations(
        self,
        entity_pk: uuid.UUID,
        field_name: str,
        after: datetime,
        before: datetime,
        limit: int,
    ) -> list[ObservationRecord]:
        """Return up to limit observations first seen after `after` and before `before`.

        Oldest first, so a caller can page through a range by passing the
        first_seen of the last row it received as the next `after`.
        """

    @abstractmethod
    async def close(self) -> None: ...

    # --- Transaction control ---
    # Concrete backends may override these to batch multiple operations into a
    # single DB transaction. Default implementations are no-ops so that callers
    # that skip begin()/commit() still work correctly (each write auto-commits).

    async def begin(self) -> None:  # noqa: B027 - optional hook
        """Start an explicit transaction."""

    async def commit(self) -> None:  # noqa: B027 - optional hook
        """Commit the current transaction."""

    async def rollback(self) -> None:  # noqa: B027 - optional hook
        """Roll back the current transaction."""

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Contain the failure of a group of writes inside a transaction.

        Needed by engines where one failed statement aborts the whole
        transaction. Elsewhere only that statement fails, so this does nothing.
        """
        yield
