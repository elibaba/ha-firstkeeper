"""Momentary cloud unlock lock entity for ThinMoo FirstKeeper."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.components.lock import LockEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import FirstKeeperApiClient, FirstKeeperAuthError
from .const import DOMAIN
from .coordinator import FirstKeeperLogCoordinator, _set_auth_issue


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    api: FirstKeeperApiClient = data["api"]
    coord: FirstKeeperLogCoordinator = data["log_coordinator"]

    async_add_entities(FirstKeeperLock(api, coord, door) for door in coord.doors)


class FirstKeeperLock(CoordinatorEntity[FirstKeeperLogCoordinator], LockEntity):
    """Cloud-only momentary unlock entity."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(
        self,
        api: FirstKeeperApiClient,
        coordinator: FirstKeeperLogCoordinator,
        door: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._api = api
        self._dev_sn = str(door["devSn"])
        self._relay_index = int(door.get("relayIndex") or 1)
        self._relock_delay = int(door.get("accLockDriverDelay") or 5)
        self._attr_unique_id = f"{self._dev_sn}_{self._relay_index}_lock"
        self._attr_is_locked = True
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )
        self._relock_unsub: Callable[[], None] | None = None

    @callback
    def _reset_locked(self, _now: Any) -> None:
        self._relock_unsub = None
        self._attr_is_locked = True
        self.async_write_ha_state()

    async def async_unlock(self, **kwargs: Any) -> None:
        try:
            await self._api.async_open_door(self._dev_sn, self._relay_index)
            _set_auth_issue(self.hass, self.coordinator.entry_id, False)
        except FirstKeeperAuthError:
            _set_auth_issue(self.hass, self.coordinator.entry_id, True)
            raise

        self._attr_is_locked = False
        self.async_write_ha_state()

        if self._relock_unsub:
            self._relock_unsub()
        self._relock_unsub = async_call_later(
            self.hass, self._relock_delay, self._reset_locked
        )

    async def async_lock(self, **kwargs: Any) -> None:
        if self._relock_unsub:
            self._relock_unsub()
            self._relock_unsub = None
        self._attr_is_locked = True
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._relock_unsub:
            self._relock_unsub()
            self._relock_unsub = None
        await super().async_will_remove_from_hass()
