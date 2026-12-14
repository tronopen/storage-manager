"""Servicios de Storage Manager."""

from __future__ import annotations

import logging

import aiohttp
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .coordinator import StorageManagerCoordinator

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=15)

SERVICE_ADD_ITEM = "add_item"
SERVICE_REMOVE_ITEM = "remove_item"
SERVICE_TRANSFER = "transfer"
SERVICE_ASSIGN_TAG = "assign_tag"

BASE_SCHEMA = {
    vol.Required("item_name"): cv.string,
    vol.Required("box_code"): cv.string,
    vol.Optional("quantity", default=1): vol.All(vol.Coerce(int), vol.Range(min=1)),
}

ADD_REMOVE_SCHEMA = vol.Schema(BASE_SCHEMA)
TRANSFER_SCHEMA = vol.Schema({**BASE_SCHEMA, vol.Required("to_box_code"): cv.string})
ASSIGN_TAG_SCHEMA = vol.Schema(
    {
        vol.Required("box_code"): cv.string,
        vol.Optional("tag_id"): cv.string,
    }
)


def _coordinator(hass: HomeAssistant) -> StorageManagerCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None:
            return coordinator
    raise HomeAssistantError("Storage Manager no está configurado")


async def _resolve_item(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
) -> int:
    """Busca el artículo por nombre y exige una coincidencia exacta normalizada."""
    query = name.lower().strip()
    async with session.get(
        f"{coordinator._url}/api/items?q={query}&include_inactive=false",  # noqa: SLF001
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(f"Error buscando '{name}': HTTP {response.status}")
        items = await response.json()

    exact = [item for item in items if item["normalized"] == query]
    if len(exact) == 1:
        return exact[0]["id"]
    if len(items) == 1:
        return items[0]["id"]
    if not items:
        raise HomeAssistantError(
            f"No existe ningún artículo que coincida con '{name}'. Créalo primero en Storage Manager."
        )
    candidatos = ", ".join(item["name"] for item in items[:5])
    raise HomeAssistantError(
        f"'{name}' es ambiguo. Candidatos: {candidatos}. Usa el nombre exacto."
    )


def _resolve_box(coordinator: StorageManagerCoordinator, code: str) -> int:
    target = code.upper().strip()
    for box in coordinator.data["boxes"]:
        if box["code"].upper() == target:
            return box["id"]
    raise HomeAssistantError(f"No hay ninguna caja con código '{code}'")


async def _post_movement(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    payload: dict,
) -> dict:
    async with session.post(
        f"{coordinator._url}/api/movements",  # noqa: SLF001
        json=payload,
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        body = await response.json()
        if response.status == 409:
            detail = body.get("detail")
            if isinstance(detail, dict):
                if detail.get("message") == "Insufficient stock in source box.":
                    raise HomeAssistantError(
                        "No hay suficientes unidades en esa caja "
                        f"(disponibles: {detail.get('available_quantity', '?')})"
                    )
                raise HomeAssistantError(
                    f"{detail.get('message', 'Conflicto')} "
                    f"(disponible: {detail.get('available_quantity', '?')})"
                )
            raise HomeAssistantError(str(detail))
        if response.status not in (200, 201):
            raise HomeAssistantError(
                f"Movimiento rechazado: HTTP {response.status} {body}"
            )
        return body


async def async_setup_services(hass: HomeAssistant) -> None:
    """Registra los servicios una sola vez por instancia."""

    async def handle_add_item(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(session, coordinator, call.data["item_name"])
        box_id = _resolve_box(coordinator, call.data["box_code"])
        await _post_movement(
            session,
            coordinator,
            {
                "item_id": item_id,
                "movement_type": "ADD",
                "quantity": call.data["quantity"],
                "destination_box_id": box_id,
                "source": "HA",
            },
        )
        await coordinator.async_request_refresh()

    async def handle_remove_item(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(session, coordinator, call.data["item_name"])
        box_id = _resolve_box(coordinator, call.data["box_code"])
        await _post_movement(
            session,
            coordinator,
            {
                "item_id": item_id,
                "movement_type": "REMOVE",
                "quantity": call.data["quantity"],
                "source_box_id": box_id,
                "source": "HA",
            },
        )
        await coordinator.async_request_refresh()

    async def handle_transfer(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(session, coordinator, call.data["item_name"])
        from_box = _resolve_box(coordinator, call.data["box_code"])
        to_box = _resolve_box(coordinator, call.data["to_box_code"])
        await _post_movement(
            session,
            coordinator,
            {
                "item_id": item_id,
                "movement_type": "TRANSFER",
                "quantity": call.data["quantity"],
                "source_box_id": from_box,
                "destination_box_id": to_box,
                "source": "HA",
            },
        )
        await coordinator.async_request_refresh()

    async def handle_assign_tag(call: ServiceCall) -> None:
        """Asigna (o borra) el tag NFC de una caja ya existente."""
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_id = _resolve_box(coordinator, call.data["box_code"])
        tag = call.data.get("tag_id") or None

        async with session.patch(
            f"{coordinator._url}/api/boxes/{box_id}",  # noqa: SLF001
            json={"nfc_tag": tag},
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            if response.status == 409:
                raise HomeAssistantError(
                    "Ese tag ya está asignado a otra caja"
                )
            if response.status != 200:
                raise HomeAssistantError(
                    f"No se pudo asignar el tag: HTTP {response.status}"
                )
        await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN, SERVICE_ADD_ITEM, handle_add_item, schema=ADD_REMOVE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REMOVE_ITEM, handle_remove_item, schema=ADD_REMOVE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_TRANSFER, handle_transfer, schema=TRANSFER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ASSIGN_TAG, handle_assign_tag, schema=ASSIGN_TAG_SCHEMA
    )


async def async_unload_services(hass: HomeAssistant) -> None:
    for service in (
        SERVICE_ADD_ITEM,
        SERVICE_REMOVE_ITEM,
        SERVICE_TRANSFER,
        SERVICE_ASSIGN_TAG,
    ):
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)
