"""ThinMoo FirstKeeper custom integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url, remove_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import FirstKeeperApiClient, FirstKeeperAuthError, FirstKeeperError
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_ALLOW_AUTO_LOGIN,
    CONF_EMAIL,
    CONF_FORCE_LOGIN,
    CONF_HISTORY_DAYS,
    CONF_LOG_INTERVAL,
    CONF_PASSWORD,
    CONF_RING_INTERVAL,
    CONF_USER_ID,
    DEFAULT_ALLOW_AUTO_LOGIN,
    DEFAULT_FORCE_LOGIN,
    DEFAULT_HISTORY_DAYS,
    DEFAULT_LOG_INTERVAL,
    DEFAULT_RING_INTERVAL,
    DOMAIN,
    INTEGRATION_VERSION,
    PLATFORMS,
    SNAPSHOT_SIGN_MINUTES,
)
from .coordinator import (
    FirstKeeperLogCoordinator,
    FirstKeeperRingCoordinator,
    _set_auth_issue,
)

_LOGGER = logging.getLogger(__name__)

FRONTEND_URL_BASE = "/firstkeeper_frontend"
CARD_URL = f"{FRONTEND_URL_BASE}/firstkeeper-intercom-card.js?v={INTEGRATION_VERSION}"
CONFIG_SCHEMA = vol.Schema({DOMAIN: vol.Schema({})}, extra=vol.ALLOW_EXTRA)


class FirstKeeperSnapshotView(HomeAssistantView):
    """Serve cached Face ID snapshots behind HA authentication."""

    url = "/api/firstkeeper/snapshot/{filename}"
    name = "api:firstkeeper:snapshot"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def get(self, request: web.Request, filename: str) -> web.Response:
        if (
            "/" in filename
            or "\\" in filename
            or ".." in filename
            or not filename.lower().endswith((".jpg", ".jpeg", ".png"))
        ):
            return web.Response(status=400, text="Invalid filename")

        domain_data = self._hass.data.get(DOMAIN, {})
        for key, item in domain_data.items():
            if key.startswith("_"):
                continue
            log_coord: FirstKeeperLogCoordinator = item["log_coordinator"]
            data = await log_coord.async_read_snapshot(filename)
            if data is not None:
                return web.Response(body=data, content_type="image/jpeg")

        return web.Response(status=404, text="Snapshot not found")


def _find_entry_for_dev(hass: HomeAssistant, dev_sn: str | None) -> dict[str, Any] | None:
    domain_data = hass.data.get(DOMAIN, {})
    entries = [v for k, v in domain_data.items() if not k.startswith("_")]
    if not entries:
        return None
    if not dev_sn:
        return entries[0]
    for item in entries:
        for door in item["log_coordinator"].doors:
            if str(door.get("devSn")) == dev_sn:
                return item
    return entries[0]


@websocket_api.websocket_command(
    {
        vol.Required("type"): "firstkeeper/get_face_history",
        vol.Optional("dev_sn"): str,
        vol.Optional("limit", default=50): vol.All(vol.Coerce(int), vol.Range(min=1, max=200)),
    }
)
@websocket_api.async_response
async def ws_get_face_history(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return 3-day Face ID history with signed snapshot URLs."""
    dev_sn = msg.get("dev_sn")
    entry_data = _find_entry_for_dev(hass, dev_sn)
    if not entry_data:
        connection.send_error(msg["id"], "not_found", "FirstKeeper integration not loaded")
        return

    log_coord: FirstKeeperLogCoordinator = entry_data["log_coordinator"]
    records = log_coord.get_face_history_for_dev(dev_sn)[: msg["limit"]]

    output: list[dict[str, Any]] = []
    for item in records:
        row = dict(item)
        sf = item.get("snapshot_file")
        if sf:
            row["snapshot_url"] = async_sign_path(
                hass,
                f"/api/firstkeeper/snapshot/{sf}",
                timedelta(minutes=SNAPSHOT_SIGN_MINUTES),
            )
        else:
            row["snapshot_url"] = None
        output.append(row)

    connection.send_result(
        msg["id"], {"items": output, "history_days": log_coord.history_days}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "firstkeeper/enter_trtc_room",
        vol.Required("dev_sn"): str,
    }
)
@websocket_api.async_response
async def ws_enter_trtc_room(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Request fresh on-demand Tencent TRTC credentials for live intercom video."""
    dev_sn = msg["dev_sn"]
    entry_data = _find_entry_for_dev(hass, dev_sn)
    if not entry_data:
        connection.send_error(msg["id"], "not_found", "FirstKeeper device not found")
        return

    api: FirstKeeperApiClient = entry_data["api"]
    try:
        creds = await api.async_enter_trtc_room(dev_sn)
        _set_auth_issue(hass, entry_data["entry_id"], False)
    except FirstKeeperAuthError as err:
        _set_auth_issue(hass, entry_data["entry_id"], True)
        connection.send_error(msg["id"], "auth_expired", str(err))
        return
    except FirstKeeperError as err:
        connection.send_error(msg["id"], "trtc_failed", str(err))
        return

    connection.send_result(msg["id"], creds)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register static path for the bundled Lovelace card."""
    frontend_dir = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(FRONTEND_URL_BASE, str(frontend_dir), cache_headers=False)]
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up ThinMoo FirstKeeper from a config entry."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if not domain_data.get("_registered"):
        hass.http.register_view(FirstKeeperSnapshotView(hass))
        websocket_api.async_register_command(hass, ws_get_face_history)
        websocket_api.async_register_command(hass, ws_enter_trtc_room)
        domain_data["_registered"] = True

    session = async_get_clientsession(hass)

    @callback
    def _save_token(token: str, user_id: Any) -> None:
        """Persist a renewed token so it survives a restart."""
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_ACCESS_TOKEN: token, CONF_USER_ID: user_id},
        )

    api = FirstKeeperApiClient(
        session=session,
        email=entry.data.get(CONF_EMAIL, ""),
        password=entry.data.get(CONF_PASSWORD, ""),
        access_token=entry.data.get(CONF_ACCESS_TOKEN),
        allow_auto_login=entry.data.get(
            CONF_ALLOW_AUTO_LOGIN, DEFAULT_ALLOW_AUTO_LOGIN
        ),
        user_id=entry.data.get(CONF_USER_ID),
        token_callback=_save_token,
        force_login=entry.data.get(CONF_FORCE_LOGIN, DEFAULT_FORCE_LOGIN),
    )

    log_coord = FirstKeeperLogCoordinator(
        hass=hass,
        api=api,
        entry_id=entry.entry_id,
        update_interval=timedelta(
            seconds=entry.data.get(CONF_LOG_INTERVAL, DEFAULT_LOG_INTERVAL)
        ),
        history_days=entry.data.get(CONF_HISTORY_DAYS, DEFAULT_HISTORY_DAYS),
    )
    await log_coord.async_initialize()

    try:
        await api.async_get_communities()
        _set_auth_issue(hass, entry.entry_id, False)
    except FirstKeeperAuthError:
        _set_auth_issue(hass, entry.entry_id, True)
    except FirstKeeperError as err:
        _LOGGER.warning("Initial community lookup failed: %s", err)

    await log_coord.async_config_entry_first_refresh()

    ring_coord = FirstKeeperRingCoordinator(
        hass=hass,
        api=api,
        log_coordinator=log_coord,
        update_interval=timedelta(
            seconds=entry.data.get(CONF_RING_INTERVAL, DEFAULT_RING_INTERVAL)
        ),
    )
    await ring_coord.async_config_entry_first_refresh()

    domain_data[entry.entry_id] = {
        "entry_id": entry.entry_id,
        "api": api,
        "log_coordinator": log_coord,
        "ring_coordinator": ring_coord,
    }

    add_extra_js_url(hass, CARD_URL)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        remaining = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id and e.state == ConfigEntryState.LOADED
        ]
        if not remaining:
            remove_extra_js_url(hass, CARD_URL)
    return unload_ok
