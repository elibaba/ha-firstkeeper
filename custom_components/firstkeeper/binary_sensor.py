"""Binary sensor platform for ThinMoo FirstKeeper ring events."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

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

    async_add_entities(
        FirstKeeperRingingSensor(ring_coord, door) for door in log_coord.doors
    )


class FirstKeeperRingingSensor(
    CoordinatorEntity[FirstKeeperRingCoordinator], BinarySensorEntity
):
    """Indicates an active incoming call from the intercom panel."""

    _attr_has_entity_name = True
    _attr_name = "Ringing"
    _attr_device_class = BinarySensorDeviceClass.SOUND

    def __init__(
        self,
        coordinator: FirstKeeperRingCoordinator,
        door: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._dev_sn = str(door["devSn"])
        self._attr_unique_id = f"{self._dev_sn}_ringing"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )

    @property
    def is_on(self) -> bool:
        return self.coordinator.is_ringing_for(self._dev_sn)
