"""Event entities for ThinMoo FirstKeeper ring and Face ID events."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import FirstKeeperLogCoordinator, FirstKeeperRingCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    log_coord: FirstKeeperLogCoordinator = data["log_coordinator"]
    ring_coord: FirstKeeperRingCoordinator = data["ring_coordinator"]

    entities: list[EventEntity] = []
    for door in log_coord.doors:
        entities.append(FirstKeeperDoorbellEvent(ring_coord, log_coord, door))
        entities.append(FirstKeeperFaceEvent(log_coord, door))
    async_add_entities(entities)


class FirstKeeperDoorbellEvent(EventEntity):
    """Fires when the intercom rings."""

    _attr_has_entity_name = True
    _attr_name = "Doorbell"
    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = ["ring"]

    def __init__(
        self,
        ring_coord: FirstKeeperRingCoordinator,
        log_coord: FirstKeeperLogCoordinator,
        door: dict[str, Any],
    ) -> None:
        self._ring_coord = ring_coord
        self._log_coord = log_coord
        self._dev_sn = str(door["devSn"])
        self._attr_unique_id = f"{self._dev_sn}_doorbell_event"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._ring_coord.add_ring_callback(self._on_ring))

    @callback
    def _on_ring(self, ring_info: dict[str, Any]) -> None:
        ring_sn = ring_info.get("dev_sn") or ""
        if ring_sn == self._dev_sn or (not ring_sn and len(self._log_coord.doors) == 1):
            self._trigger_event("ring", ring_info)
            self.async_write_ha_state()


class FirstKeeperFaceEvent(EventEntity):
    """Fires when a face is identified on the panel."""

    _attr_has_entity_name = True
    _attr_name = "Face identified"
    _attr_event_types = ["face_identified"]

    def __init__(
        self,
        log_coord: FirstKeeperLogCoordinator,
        door: dict[str, Any],
    ) -> None:
        self._log_coord = log_coord
        self._dev_sn = str(door["devSn"])
        self._attr_unique_id = f"{self._dev_sn}_face_event"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._log_coord.add_face_callback(self._on_face))

    @callback
    def _on_face(self, entry: dict[str, Any]) -> None:
        if entry.get("dev_sn") == self._dev_sn:
            self._trigger_event(
                "face_identified",
                {
                    "emp_id": entry.get("emp_id"),
                    "emp_name": entry.get("emp_name"),
                    "event_time": entry.get("event_time"),
                    "event_id": entry.get("id"),
                },
            )
            self.async_write_ha_state()
