"""Image entity exposing the latest cached Face ID snapshot."""

from __future__ import annotations

from typing import Any

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import FirstKeeperApiClient
from .const import DOMAIN
from .coordinator import FirstKeeperLogCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    api: FirstKeeperApiClient = data["api"]
    coord: FirstKeeperLogCoordinator = data["log_coordinator"]

    async_add_entities(
        FirstKeeperLastFaceImage(hass, api, coord, door) for door in coord.doors
    )


class FirstKeeperLastFaceImage(
    CoordinatorEntity[FirstKeeperLogCoordinator], ImageEntity
):
    """Displays the most recent face-recognition snapshot for a panel."""

    _attr_has_entity_name = True
    _attr_name = "Last face snapshot"
    _attr_content_type = "image/jpeg"

    def __init__(
        self,
        hass: HomeAssistant,
        api: FirstKeeperApiClient,
        coordinator: FirstKeeperLogCoordinator,
        door: dict[str, Any],
    ) -> None:
        CoordinatorEntity.__init__(self, coordinator)
        ImageEntity.__init__(self, hass)
        self._api = api
        self._dev_sn = str(door["devSn"])
        self._attr_unique_id = f"{self._dev_sn}_last_face_image"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._dev_sn)},
            name=door.get("doorName") or door.get("devName") or self._dev_sn,
            manufacturer="ThinMoo",
            model=door.get("modelName") or "FirstKeeper",
        )
        self._last_id: str | None = None
        self._snapshot_file: str | None = None
        self._capture_url: str | None = None
        self._sync_latest_face()

    def _sync_latest_face(self) -> None:
        latest = self.coordinator.get_latest_face(self._dev_sn)
        if not latest:
            return
        if latest.get("id") != self._last_id:
            self._last_id = latest.get("id")
            self._snapshot_file = latest.get("snapshot_file")
            self._capture_url = latest.get("capture_url")
            self._attr_image_last_updated = (
                dt_util.parse_datetime(latest.get("event_time", "")) or dt_util.utcnow()
            )

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sync_latest_face()
        super()._handle_coordinator_update()

    async def async_image(self) -> bytes | None:
        if self._snapshot_file:
            cached = await self.coordinator.async_read_snapshot(self._snapshot_file)
            if cached:
                return cached
        if self._capture_url:
            return await self._api.async_download_bytes(self._capture_url)
        return None
