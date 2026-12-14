"""Plataforma de sensores de Storage Manager."""

from __future__ import annotations

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import StorageManagerCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: StorageManagerCoordinator = entry.runtime_data
    async_add_entities(
        [
            StorageBoxesSensor(coordinator, entry),
            StorageItemsSensor(coordinator, entry),
            StorageMovementsTodaySensor(coordinator, entry),
            StorageLastMovementSensor(coordinator, entry),
            StorageBoxesWithoutTagSensor(coordinator, entry),
        ]
    )


class StorageManagerSensor(CoordinatorEntity[StorageManagerCoordinator], SensorEntity):
    """Base con el dispositivo común."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, coordinator: StorageManagerCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": "Storage Manager",
            "manufacturer": "Tronopen",
            "model": "Inventario doméstico",
            "sw_version": "0.2.0",
            "configuration_url": coordinator._url,  # noqa: SLF001
        }


class StorageBoxesSensor(StorageManagerSensor):
    _attr_translation_key = "storage_boxes"
    _attr_icon = "mdi:package-variant-closed"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_boxes"

    @property
    def native_value(self) -> int:
        return self.coordinator.data["active_boxes_count"]

    @property
    def extra_state_attributes(self) -> dict:
        boxes = self.coordinator.data["boxes"]
        return {
            "boxes": {box["code"]: box["description"] for box in boxes},
            # nfc_tag -> código de caja, para resolver tag_scanned en automatizaciones
            "tags": {
                box["nfc_tag"]: box["code"]
                for box in boxes
                if box.get("nfc_tag")
            },
            # contenido por caja, para el panel
            "contents": self.coordinator.data.get("contents", {}),
        }


class StorageItemsSensor(StorageManagerSensor):
    _attr_translation_key = "storage_items"
    _attr_icon = "mdi:format-list-bulleted"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_items"

    @property
    def native_value(self) -> int:
        return self.coordinator.data["active_items_count"]


class StorageMovementsTodaySensor(StorageManagerSensor):
    _attr_translation_key = "storage_movements_today"
    _attr_icon = "mdi:swap-horizontal"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_movements_today"

    @property
    def native_value(self) -> int:
        return self.coordinator.data["movements_today_count"]


class StorageLastMovementSensor(StorageManagerSensor):
    _attr_translation_key = "storage_last_movement"
    _attr_icon = "mdi:history"
    _attr_state_class = None
    _attr_device_class = "timestamp"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_last_movement"

    @property
    def native_value(self):
        movement = self.coordinator.data["last_movement"]
        if not movement:
            return None
        return dt_util.parse_datetime(movement.get("created_at") or "")

    @property
    def extra_state_attributes(self) -> dict:
        movement = self.coordinator.data["last_movement"]
        if not movement:
            return {}
        return {
            "movement_type": movement.get("movement_type"),
            "item_id": movement.get("item_id"),
            "quantity": movement.get("quantity"),
            "source_box_id": movement.get("source_box_id"),
            "destination_box_id": movement.get("destination_box_id"),
            "source": movement.get("source"),
            "notes": movement.get("notes"),
        }


class StorageBoxesWithoutTagSensor(StorageManagerSensor):
    _attr_translation_key = "storage_boxes_without_tag"
    _attr_icon = "mdi:tag-off"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_boxes_without_tag"

    @property
    def native_value(self) -> int:
        return self.coordinator.data["boxes_without_tag_count"]
