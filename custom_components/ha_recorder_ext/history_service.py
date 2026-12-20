"""The actions that read the recorded history of one entity.

They are response-only and, unlike the import actions, open to every user who
may read the entity: they take no path, host or credential, only an entity,
a time range and what to read from it.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any, cast

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    DEFAULT_HISTORY_LIMIT,
    DOMAIN,
    MAX_HISTORY_LIMIT,
    SERVICE_GET_ATTRIBUTE_HISTORY,
    SERVICE_GET_HISTORY,
    STATE_FIELD,
)
from .history import HistoryItem, read_history
from .storage.base import StorageBackend

ATTR_ENTITY_ID = "entity_id"
ATTR_ATTRIBUTE = "attribute"
ATTR_START_TIME = "start_time"
ATTR_END_TIME = "end_time"
ATTR_LIMIT = "limit"

_RANGE_FIELDS: dict[Any, Any] = {
    vol.Required(ATTR_ENTITY_ID): cv.entity_id,
    vol.Required(ATTR_START_TIME): cv.datetime,
    vol.Optional(ATTR_END_TIME): cv.datetime,
    vol.Optional(ATTR_LIMIT, default=DEFAULT_HISTORY_LIMIT): vol.All(
        vol.Coerce(int), vol.Range(min=1, max=MAX_HISTORY_LIMIT)
    ),
}

GET_HISTORY_SCHEMA = vol.Schema(_RANGE_FIELDS)
GET_ATTRIBUTE_HISTORY_SCHEMA = vol.Schema(
    {vol.Required(ATTR_ATTRIBUTE): cv.string, **_RANGE_FIELDS}
)

_ServiceHandler = Callable[[ServiceCall], Coroutine[Any, Any, ServiceResponse]]


def async_register_history_services(
    hass: HomeAssistant, backend: StorageBackend
) -> list[Callable[[], None]]:
    """Register the history actions and return what removes them again."""
    registrations: tuple[tuple[str, vol.Schema, _ServiceHandler], ...] = (
        (
            SERVICE_GET_HISTORY,
            GET_HISTORY_SCHEMA,
            _make_handler(backend, state_item),
        ),
        (
            SERVICE_GET_ATTRIBUTE_HISTORY,
            GET_ATTRIBUTE_HISTORY_SCHEMA,
            _make_handler(backend, attribute_item),
        ),
    )
    for name, schema, handler in registrations:
        hass.services.async_register(
            DOMAIN,
            name,
            handler,
            schema=schema,
            supports_response=SupportsResponse.ONLY,
        )
    return [_remover(hass, name) for name, _, _ in registrations]


def _remover(hass: HomeAssistant, name: str) -> Callable[[], None]:
    def _remove() -> None:
        hass.services.async_remove(DOMAIN, name)

    return _remove


def state_item(item: HistoryItem) -> dict[str, Any]:
    return {
        "start": item.start.isoformat(),
        "end": item.end.isoformat(),
        "state": item.value,
    }


def attribute_item(item: HistoryItem) -> dict[str, Any]:
    return {
        "start": item.start.isoformat(),
        "end": item.end.isoformat(),
        "value": item.value,
    }


def _make_handler(
    backend: StorageBackend,
    format_item: Callable[[HistoryItem], dict[str, Any]],
) -> _ServiceHandler:
    async def _handle(call: ServiceCall) -> ServiceResponse:
        entity_id: str = call.data[ATTR_ENTITY_ID]
        await _async_check_can_read(call, entity_id)
        start, end = _resolve_range(call.data)

        entity_pk = await backend.find_entity(entity_id)
        if entity_pk is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="entity_not_recorded",
                translation_placeholders={"entity_id": entity_id},
            )

        field_name: str = call.data.get(ATTR_ATTRIBUTE, STATE_FIELD)
        result = await read_history(
            backend, entity_pk, field_name, start, end, call.data[ATTR_LIMIT]
        )

        response: dict[str, Any] = {
            "items": [format_item(item) for item in result.items],
            "total": result.total,
            "summary": result.summary,
        }
        if result.next_start is not None:
            response["next_start"] = result.next_start.isoformat()
        # Everything in it is already JSON-serializable
        return cast(ServiceResponse, response)

    return _handle


async def _async_check_can_read(call: ServiceCall, entity_id: str) -> None:
    """Raise unless the user behind the call may read the entity.

    A call that no user made, such as one from an automation, is not checked.
    """
    user_id = call.context.user_id
    if user_id is None:
        return
    user = await call.hass.auth.async_get_user(user_id)
    if user is None:
        raise UnknownUser(context=call.context, permission=POLICY_READ, user_id=user_id)
    if not user.permissions.check_entity(entity_id, POLICY_READ):
        raise Unauthorized(
            context=call.context, entity_id=entity_id, permission=POLICY_READ
        )


def _resolve_range(data: dict[str, Any] | Any) -> tuple[datetime, datetime]:
    """Return the validated range as UTC datetimes.

    A time without an offset is read in the Home Assistant time zone. The end
    defaults to now and is never later than now: there is no history yet.
    """
    now = dt_util.utcnow()
    start = dt_util.as_utc(data[ATTR_START_TIME])
    if start >= now:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="start_time_in_future"
        )
    if ATTR_END_TIME not in data:
        return start, now
    end = dt_util.as_utc(data[ATTR_END_TIME])
    if end <= start:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="end_time_not_after_start_time"
        )
    return start, min(end, now)
