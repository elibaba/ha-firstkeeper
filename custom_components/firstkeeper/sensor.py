"""Sensor platform for ThinMoo FirstKeeper."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import FirstKeeperLogCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coord: FirstKeeperLogCoordinator = hass.data[DOMAIN][entry.entry_id][
        "log_coordinator"
    ]
    entities: list[SensorEntity] = []
    for door in coord.doors:
        entities.append(FirstKeeperLastFaceSensor(coord, door))
        entities.append(FirstKeeperConnectionSensor(coord, door))
    async_add_entities(entities)


class FirstKeeperLastFaceSensor(CoordinatorEntity[FirstKeeperLogCoordinator], SensorEntity):
    """Latest identified face name and metadata (3-day count kept lean for recorder)."""

    _attr_has_entity_name = True
    _attr_name = "Last face"

    def __init__(self, coordinator: FirstKeeperLogCoordinator, door: dict[str, Any]) -> None:
        super().__init__(coordinator)
        self._dev_sn = str(door["devSn"])
        self._attr_unique_id = f"{self._dev_sn}_last_face"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )

    @property
    def native_value(self) -> str | None:
        latest = self.coordinator.get_latest_face(self._dev_sn)
        return latest.get("emp_name") if latest else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        latest = self.coordinator.get_latest_face(self._dev_sn)
        history = self.coordinator.get_face_history_for_dev(self._dev_sn)
        attrs: dict[str, Any] = {
            "history_count": len(history),
            "history_days": self.coordinator.history_days,
            "dev_sn": self._dev_sn,
        }
        if latest:
            attrs.update(
                {
                    "event_id": latest.get("id"),
                    "emp_id": latest.get("emp_id"),
                    "event_time": latest.get("event_time"),
                    "event_type_name": latest.get("event_type_name"),
                }
            )
        return attrs


class FirstKeeperConnectionSensor(
    CoordinatorEntity[FirstKeeperLogCoordinator], SensorEntity
):
    """Diagnostic connectivity sensor from FirstKeeper door metadata."""

    _attr_has_entity_name = True
    _attr_name = "Connection status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: FirstKeeperLogCoordinator, door: dict[str, Any]) -> None:
        super().__init__(coordinator)
        self._dev_sn = str(door["devSn"])
        self._attr_unique_id = f"{self._dev_sn}_connection_status"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )

    def _current_door(self) -> dict[str, Any] | None:
        for d in self.coordinator.doors:
            if str(d.get("devSn")) == self._dev_sn:
                return d
        return None

    @property
    def native_value(self) -> str:
        door = self._current_door()
        if not door:
            return "unknown"
        return "online" if door.get("connectionStatus") == 1 else "offline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        door = self._current_door() or {}
        return {
            "dev_sn": self._dev_sn,
            "model_name": door.get("modelName"),
            "sip_mode": door.get("sipMode"),
            "full_name": door.get("fullName"),
        }
