"""Comprehensive test suite for ThinMoo FirstKeeper integration."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import importlib
import json
from pathlib import Path
import sys
import types
from unittest.mock import AsyncMock, MagicMock

import aiohttp
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
import pytest
import voluptuous as vol

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# ---------------------------------------------------------------------------
# Minimal Home Assistant stubs for running outside full HA core
# ---------------------------------------------------------------------------

def _install_ha_stubs(tmp_storage_root: Path):
    """Install lightweight homeassistant.* stubs into sys.modules."""
    for mod_name in list(sys.modules):
        if mod_name == "homeassistant" or mod_name.startswith("homeassistant."):
            del sys.modules[mod_name]
        if mod_name == "custom_components" or mod_name.startswith("custom_components."):
            del sys.modules[mod_name]

    ha = types.ModuleType("homeassistant")
    ha.__path__ = []

    # homeassistant.const
    const_mod = types.ModuleType("homeassistant.const")
    class EntityCategory:
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"
    const_mod.EntityCategory = EntityCategory

    # homeassistant.util.dt
    util_mod = types.ModuleType("homeassistant.util")
    dt_mod = types.ModuleType("homeassistant.util.dt")
    _now_override = [None]

    def utcnow() -> datetime:
        return _now_override[0] or datetime.now(timezone.utc)

    def parse_datetime(val: str) -> datetime | None:
        if not val:
            return None
        try:
            dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            return dt
        except ValueError:
            return None

    dt_mod.utcnow = utcnow
    dt_mod.parse_datetime = parse_datetime
    dt_mod._set_now = lambda dt: _now_override.__setitem__(0, dt)
    util_mod.dt = dt_mod

    # homeassistant.core
    core_mod = types.ModuleType("homeassistant.core")
    def callback(func):
        return func

    class EventBus:
        def __init__(self):
            self.events = []
        def async_fire(self, event_type, event_data=None):
            self.events.append((event_type, event_data))

    class Config:
        def __init__(self, root: Path):
            self._root = root
        def path(self, *parts: str) -> str:
            return str(self._root.joinpath(*parts))

    class HomeAssistant:
        def __init__(self, root: Path):
            self.data = {}
            self.bus = EventBus()
            self.config = Config(root)
            self.http = MagicMock()
            self.http.async_register_static_paths = AsyncMock()
            self.http.register_view = MagicMock()
            self.config_entries = MagicMock()
            self.config_entries.async_forward_entry_setups = AsyncMock()
            self.config_entries.async_unload_platforms = AsyncMock(return_value=True)
            self.config_entries.async_entries = MagicMock(return_value=[])

        async def async_add_executor_job(self, target, *args):
            return target(*args)

    core_mod.HomeAssistant = HomeAssistant
    core_mod.callback = callback

    # homeassistant.config_entries
    ce_mod = types.ModuleType("homeassistant.config_entries")
    class ConfigEntryState:
        LOADED = "loaded"
        NOT_LOADED = "not_loaded"
    class ConfigEntry:
        def __init__(self, entry_id="entry1", data=None, state=ConfigEntryState.LOADED):
            self.entry_id = entry_id
            self.data = data or {}
            self.state = state
    class ConfigFlow:
        def __init_subclass__(cls, domain=None, **kwargs):
            cls.domain = domain
        def async_show_form(self, step_id, data_schema=None, errors=None):
            return {"type": "form", "step_id": step_id, "errors": errors or {}}
        def async_create_entry(self, title, data):
            return {"type": "create_entry", "title": title, "data": data}
        def async_update_reload_and_abort(self, entry, data):
            entry.data = data
            return {"type": "abort", "reason": "reconfigure_successful", "data": data}
    ce_mod.ConfigEntry = ConfigEntry
    ce_mod.ConfigEntryState = ConfigEntryState
    ce_mod.ConfigFlow = ConfigFlow
    ce_mod.ConfigFlowResult = dict

    # homeassistant.exceptions
    exc_mod = types.ModuleType("homeassistant.exceptions")
    class HomeAssistantError(Exception):
        pass
    exc_mod.HomeAssistantError = HomeAssistantError

    # homeassistant.helpers.*
    helpers_mod = types.ModuleType("homeassistant.helpers")
    helpers_mod.__path__ = []

    aiohttp_client_mod = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client_mod.async_get_clientsession = MagicMock()

    selector_mod = types.ModuleType("homeassistant.helpers.selector")
    class TextSelectorType:
        TEXT = "text"
        PASSWORD = "password"
    class TextSelectorConfig(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
    class TextSelector:
        def __init__(self, config=None):
            self.config = config or {}
        def __call__(self, value):
            return str(value)
    selector_mod.TextSelectorType = TextSelectorType
    selector_mod.TextSelectorConfig = TextSelectorConfig
    selector_mod.TextSelector = TextSelector

    typing_mod = types.ModuleType("homeassistant.helpers.typing")
    typing_mod.ConfigType = dict

    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    class DeviceInfo(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
    dr_mod.DeviceInfo = DeviceInfo

    ep_mod = types.ModuleType("homeassistant.helpers.entity_platform")
    ep_mod.AddEntitiesCallback = object

    event_helper_mod = types.ModuleType("homeassistant.helpers.event")
    scheduled_calls = []
    def async_call_later(hass, delay, action):
        entry = {"delay": delay, "action": action, "cancelled": False}
        scheduled_calls.append(entry)
        def cancel():
            entry["cancelled"] = True
        return cancel
    event_helper_mod.async_call_later = async_call_later
    event_helper_mod._scheduled = scheduled_calls

    ir_mod = types.ModuleType("homeassistant.helpers.issue_registry")
    issues = {}
    class IssueSeverity:
        WARNING = "warning"
        ERROR = "error"
    def async_create_issue(hass, domain, issue_id, **kwargs):
        issues[(domain, issue_id)] = kwargs
    def async_delete_issue(hass, domain, issue_id):
        issues.pop((domain, issue_id), None)
    ir_mod.IssueSeverity = IssueSeverity
    ir_mod.async_create_issue = async_create_issue
    ir_mod.async_delete_issue = async_delete_issue
    ir_mod._issues = issues

    storage_mod = types.ModuleType("homeassistant.helpers.storage")
    class Store:
        _backing = {}
        def __init__(self, hass, version, key):
            self.key = key
        async def async_load(self):
            return self._backing.get(self.key)
        async def async_save(self, data):
            self._backing[self.key] = data
    storage_mod.Store = Store

    uc_mod = types.ModuleType("homeassistant.helpers.update_coordinator")
    class UpdateFailed(Exception):
        pass
    class DataUpdateCoordinator:
        def __init__(self, hass, logger, name, update_interval=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None
        def __class_getitem__(cls, item):
            return cls
        async def async_config_entry_first_refresh(self):
            self.data = await self._async_update_data()
            return self.data

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator
            self._unsubs = []
        def __class_getitem__(cls, item):
            return cls
        def async_on_remove(self, func):
            self._unsubs.append(func)
        def async_write_ha_state(self):
            pass
        def _handle_coordinator_update(self):
            pass
        async def async_will_remove_from_hass(self):
            for u in self._unsubs:
                u()

    uc_mod.DataUpdateCoordinator = DataUpdateCoordinator
    uc_mod.UpdateFailed = UpdateFailed
    uc_mod.CoordinatorEntity = CoordinatorEntity

    # homeassistant.components.*
    comp_mod = types.ModuleType("homeassistant.components")
    comp_mod.__path__ = []

    ws_mod = types.ModuleType("homeassistant.components.websocket_api")
    registered_ws = {}
    def websocket_command(schema):
        def deco(fn):
            fn._ws_schema = vol.Schema(schema)
            return fn
        return deco
    def async_response(fn):
        return fn
    def async_register_command(hass, fn):
        cmd_type = None
        for k, v in fn._ws_schema.schema.items():
            if getattr(k, "schema", k) == "type":
                cmd_type = v
        registered_ws[cmd_type] = fn
    ws_mod.websocket_command = websocket_command
    ws_mod.async_response = async_response
    ws_mod.async_register_command = async_register_command
    ws_mod.ActiveConnection = object
    ws_mod._registered = registered_ws

    fe_mod = types.ModuleType("homeassistant.components.frontend")
    extra_js = []
    fe_mod.add_extra_js_url = lambda hass, url: extra_js.append(url)
    fe_mod.remove_extra_js_url = lambda hass, url: extra_js.remove(url) if url in extra_js else None
    fe_mod._urls = extra_js

    http_mod = types.ModuleType("homeassistant.components.http")
    http_mod.__path__ = []
    class HomeAssistantView:
        pass
    class StaticPathConfig:
        def __init__(self, url_path, path, cache_headers=True):
            self.url_path = url_path
            self.path = path
            self.cache_headers = cache_headers
    http_mod.HomeAssistantView = HomeAssistantView
    http_mod.StaticPathConfig = StaticPathConfig

    http_auth_mod = types.ModuleType("homeassistant.components.http.auth")
    http_auth_mod.async_sign_path = lambda hass, path, expiry: f"{path}?authSig=test_sig"

    lock_mod = types.ModuleType("homeassistant.components.lock")
    class LockEntity:
        def async_write_ha_state(self):
            pass
        async def async_will_remove_from_hass(self):
            pass
    lock_mod.LockEntity = LockEntity

    bs_mod = types.ModuleType("homeassistant.components.binary_sensor")
    class BinarySensorDeviceClass:
        SOUND = "sound"
    class BinarySensorEntity:
        pass
    bs_mod.BinarySensorDeviceClass = BinarySensorDeviceClass
    bs_mod.BinarySensorEntity = BinarySensorEntity

    sensor_mod = types.ModuleType("homeassistant.components.sensor")
    class SensorEntity:
        pass
    sensor_mod.SensorEntity = SensorEntity

    event_mod = types.ModuleType("homeassistant.components.event")
    class EventDeviceClass:
        DOORBELL = "doorbell"
    class EventEntity:
        def async_on_remove(self, fn):
            if not hasattr(self, "_unsubs"):
                self._unsubs = []
            self._unsubs.append(fn)
        def _trigger_event(self, event_type, event_attributes=None):
            if not hasattr(self, "triggered_events"):
                self.triggered_events = []
            self.triggered_events.append((event_type, event_attributes))
        def async_write_ha_state(self):
            pass
        async def async_will_remove_from_hass(self):
            for u in getattr(self, "_unsubs", []):
                u()
    event_mod.EventDeviceClass = EventDeviceClass
    event_mod.EventEntity = EventEntity

    image_mod = types.ModuleType("homeassistant.components.image")
    class ImageEntity:
        def __init__(self, hass):
            self.hass = hass
        def async_write_ha_state(self):
            pass
    image_mod.ImageEntity = ImageEntity

    modules = {
        "homeassistant": ha,
        "homeassistant.const": const_mod,
        "homeassistant.util": util_mod,
        "homeassistant.util.dt": dt_mod,
        "homeassistant.core": core_mod,
        "homeassistant.config_entries": ce_mod,
        "homeassistant.exceptions": exc_mod,
        "homeassistant.helpers": helpers_mod,
        "homeassistant.helpers.aiohttp_client": aiohttp_client_mod,
        "homeassistant.helpers.selector": selector_mod,
        "homeassistant.helpers.typing": typing_mod,
        "homeassistant.helpers.device_registry": dr_mod,
        "homeassistant.helpers.entity_platform": ep_mod,
        "homeassistant.helpers.event": event_helper_mod,
        "homeassistant.helpers.issue_registry": ir_mod,
        "homeassistant.helpers.storage": storage_mod,
        "homeassistant.helpers.update_coordinator": uc_mod,
        "homeassistant.components": comp_mod,
        "homeassistant.components.websocket_api": ws_mod,
        "homeassistant.components.frontend": fe_mod,
        "homeassistant.components.http": http_mod,
        "homeassistant.components.http.auth": http_auth_mod,
        "homeassistant.components.lock": lock_mod,
        "homeassistant.components.binary_sensor": bs_mod,
        "homeassistant.components.sensor": sensor_mod,
        "homeassistant.components.event": event_mod,
        "homeassistant.components.image": image_mod,
    }
    sys.modules.update(modules)
    return HomeAssistant(tmp_storage_root)


class FakeResponse:
    def __init__(self, payload, status=200, raw_bytes: bytes | None = None):
        self._payload = payload
        self.status = status
        self._raw_bytes = raw_bytes

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                request_info=MagicMock(),
                history=(),
                status=self.status,
                message=f"HTTP {self.status}",
            )

    async def json(self, content_type=None):
        return self._payload

    async def read(self):
        return self._raw_bytes if self._raw_bytes is not None else b""


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return self.handler("GET", url, kwargs)

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        return self.handler("POST", url, kwargs)


@pytest.fixture
def ha_env(tmp_path):
    hass = _install_ha_stubs(tmp_path)
    return hass


# ---------------------------------------------------------------------------
# const.py tests
# ---------------------------------------------------------------------------

def test_constants(ha_env):
    const = importlib.import_module("custom_components.firstkeeper.const")
    assert const.DOMAIN == "firstkeeper"
    manifest = json.loads((REPO_ROOT / "custom_components/firstkeeper/manifest.json").read_text())
    assert const.INTEGRATION_VERSION == manifest["version"]
    assert len(const.ENCRYPTED_KEY) == 32  # AES-256
    assert const.PLATFORMS == ["lock", "binary_sensor", "sensor", "image", "event"]
    assert 21 in const.FACE_EVENT_TYPES
    assert const.EVENT_TYPE_MAP[21] == "face_recognition"
    assert const.AUTH_EXPIRED_CODES == {1028, 99999}
    assert const.OPEN_DOOR_SUCCESS_CODES == {0, 11001}


# ---------------------------------------------------------------------------
# api.py tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["", "user@example.com", "1234567890123456", "a" * 32, "שלום"])
def test_aes_ecb_roundtrip(ha_env, text):
    api_mod = importlib.import_module("custom_components.firstkeeper.api")
    const = importlib.import_module("custom_components.firstkeeper.const")
    import base64

    encrypted = api_mod.encrypt_aes_ecb(text)
    cipher = AES.new(const.ENCRYPTED_KEY, AES.MODE_ECB)
    decrypted = unpad(cipher.decrypt(base64.b64decode(encrypted)), AES.block_size).decode("utf-8")
    assert decrypted == text


@pytest.mark.asyncio
async def test_api_login_and_endpoints(ha_env):
    api_mod = importlib.import_module("custom_components.firstkeeper.api")

    def handler(method, url, kwargs):
        if url.endswith("/appUser/app/login"):
            return FakeResponse({
                "code": 0,
                "data": {"accessToken": "tok_new", "id": 4242, "phone": "user@example.com"},
            })
        if url.endswith("/appUser/app/getCommunityList"):
            return FakeResponse({
                "code": 0,
                "data": [{"id": 1001, "companyId": 2002, "name": "Test Building"}],
            })
        if url.endswith("/sqDoor/app/getDoorRole"):
            assert kwargs["params"]["communityId"] == "1001"
            return FakeResponse({
                "code": 0,
                "data": [{"devSn": "SN123", "doorName": "Main Gate", "relayIndex": 1, "connectionStatus": 1}],
            })
        if url.endswith("/sqDoor/app/openDoor"):
            return FakeResponse({"code": 11001, "msg": "ok"})
        if url.endswith("/accEventlog/app/getOpenDoorLog"):
            return FakeResponse({"code": 0, "data": {"list": [{"empName": "Alice"}]}})
        if url.endswith("/appUserSdk/getLateCallingPushMsg"):
            return FakeResponse({"code": 0, "data": None})
        if url.endswith("/devDevice/app/enterTrtcRoom"):
            return FakeResponse({
                "code": 0,
                "data": json.dumps({
                    "trtcAppId": "1400000001",
                    "trtcRoomId": "998877",
                    "trtcSign": "sig_xyz",
                    "callId": "call_1",
                }),
            })
        if url.startswith("https://oss.example/img.jpg"):
            return FakeResponse(None, status=200, raw_bytes=b"\xff\xd8\xff\xe0test")
        return FakeResponse({"code": -1, "msg": "unknown"})

    session = FakeSession(handler)
    client = api_mod.FirstKeeperApiClient(
        session=session,
        email="user@example.com",
        password="secret",
        allow_auto_login=True,
    )

    user_data = await client.async_login()
    assert user_data["accessToken"] == "tok_new"
    assert client.user_id == 4242

    communities = await client.async_get_communities()
    assert len(communities) == 1
    assert client.community_id == 1001
    assert client.company_id == 2002
    headers = client._headers()
    assert headers["communityId"] == "1001"
    assert headers["companyId"] == "2002"
    assert headers["terminalOsType"] == "1"
    assert headers["terminalApplyType"] == "2"

    doors = await client.async_get_doors()
    assert len(doors) == 1

    res = await client.async_open_door("SN123", 1)
    assert res["code"] == 11001

    logs = await client.async_get_open_door_log(1)
    assert logs == [{"empName": "Alice"}]

    assert await client.async_get_late_calling_push_msg() is None

    trtc = await client.async_enter_trtc_room("SN123")
    assert trtc == {
        "sdkAppId": 1400000001,
        "roomId": 998877,
        "userId": "4242",
        "userSig": "sig_xyz",
        "callId": "call_1",
        "devSn": "SN123",
    }

    img = await client.async_download_bytes("https://oss.example/img.jpg")
    assert img == b"\xff\xd8\xff\xe0test"


def _make_user_sig(identifier: str) -> str:
    """Build a string shaped like a Tencent TLSSigAPIv2 UserSig."""
    import base64
    import zlib

    payload = json.dumps(
        {"TLS.ver": "2.0", "TLS.identifier": identifier, "TLS.sdkappid": 1400000001,
         "TLS.expire": 86400, "TLS.time": 1798000000, "TLS.sig": "c2ln"}
    ).encode()
    encoded = base64.b64encode(zlib.compress(payload)).decode()
    return encoded.replace("+", "*").replace("/", "-").replace("=", "_")


def test_user_id_from_user_sig(ha_env):
    api_mod = importlib.import_module("custom_components.firstkeeper.api")
    assert api_mod.user_id_from_user_sig(_make_user_sig("fk_user_778899")) == "fk_user_778899"
    assert api_mod.user_id_from_user_sig("sig_abc") is None
    assert api_mod.user_id_from_user_sig("") is None
    assert api_mod.user_id_from_user_sig(None) is None


@pytest.mark.asyncio
async def test_api_token_only_trtc_user_id_from_sig(ha_env):
    """Token-only auth (no login) takes the TRTC userId from the signed UserSig."""
    api_mod = importlib.import_module("custom_components.firstkeeper.api")
    sig = {"value": _make_user_sig("fk_user_778899")}

    def handler(method, url, kwargs):
        return FakeResponse({
            "code": 0,
            "data": {
                "trtcAppId": 1400000001,
                "trtcRoomId": 555,
                "trtcSign": sig["value"],
                "callId": "c1",
            },
        })

    client = api_mod.FirstKeeperApiClient(
        session=FakeSession(handler),
        access_token="existing_token",
        allow_auto_login=False,
    )
    trtc = await client.async_enter_trtc_room("SN123")
    assert trtc["userId"] == "fk_user_778899"
    assert trtc["userSig"] == sig["value"]

    # Undecodable signature and no cached login id: fail clearly, not with "".
    sig["value"] = "sig_abc"
    with pytest.raises(api_mod.FirstKeeperError):
        await client.async_enter_trtc_room("SN123")


@pytest.mark.asyncio
async def test_api_auth_expiry_no_auto_login(ha_env):
    api_mod = importlib.import_module("custom_components.firstkeeper.api")

    def handler(method, url, kwargs):
        return FakeResponse({"code": 1028, "msg": "token expired"})

    client = api_mod.FirstKeeperApiClient(
        session=FakeSession(handler),
        access_token="expired",
        allow_auto_login=False,
    )
    with pytest.raises(api_mod.FirstKeeperAuthError):
        await client.async_get_communities()
    assert client.access_token is None


@pytest.mark.asyncio
async def test_api_auth_expiry_retries_when_auto_login_enabled(ha_env):
    api_mod = importlib.import_module("custom_components.firstkeeper.api")
    calls = {"comm": 0}

    def handler(method, url, kwargs):
        if url.endswith("/appUser/app/login"):
            return FakeResponse({"code": 0, "data": {"accessToken": "fresh", "id": 99}})
        if url.endswith("/appUser/app/getCommunityList"):
            calls["comm"] += 1
            if calls["comm"] == 1:
                return FakeResponse({"code": 99999, "msg": "expired"})
            return FakeResponse({"code": 0, "data": [{"id": 7, "companyId": 8}]})
        return FakeResponse({"code": -1})

    client = api_mod.FirstKeeperApiClient(
        session=FakeSession(handler),
        email="u@example.com",
        password="pw",
        access_token="stale",
        allow_auto_login=True,
    )
    communities = await client.async_get_communities()
    assert communities[0]["id"] == 7
    assert client.access_token == "fresh"
    assert calls["comm"] == 2


# ---------------------------------------------------------------------------
# coordinator.py tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_coordinator_backfill_poll_prune_and_ring(ha_env):
    coord_mod = importlib.import_module("custom_components.firstkeeper.coordinator")
    const = importlib.import_module("custom_components.firstkeeper.const")
    dt_mod = sys.modules["homeassistant.util.dt"]

    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
    dt_mod._set_now(now)

    # Ring payload parsing checks
    parsed = coord_mod._parse_ring_payload({
        "aps": {
            "alert": json.dumps({
                "callId": "call-77",
                "devSn": "SN1",
                "devName": "Lobby",
                "relayIndex": "2",
                "callerpic": "https://oss.example/caller.jpg",
            })
        }
    })
    assert parsed["call_id"] == "call-77"
    assert parsed["dev_sn"] == "SN1"
    assert parsed["relay_index"] == 2

    api = MagicMock()
    api.async_get_doors = AsyncMock(return_value=[{"devSn": "SN1", "doorName": "Lobby", "connectionStatus": 1}])
    recent_time = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    old_time = (now - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
    new_time = (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")

    pages = [
        [
            {"devSn": "SN1", "devName": "Lobby", "empId": "E1", "empName": "Bob", "eventType": 21, "eventTime": recent_time, "captureImage": "https://oss.example/bob.jpg"},
            {"devSn": "SN1", "devName": "Lobby", "empId": "E0", "empName": "Old", "eventType": 21, "eventTime": old_time, "captureImage": "https://oss.example/old.jpg"},
        ],
        [],
    ]
    api.async_get_open_door_log = AsyncMock(side_effect=lambda curr_page: pages[curr_page - 1] if curr_page <= len(pages) else [])
    api.async_download_bytes = AsyncMock(return_value=b"jpegbytes")

    log_coord = coord_mod.FirstKeeperLogCoordinator(
        hass=ha_env,
        api=api,
        entry_id="e1",
        update_interval=timedelta(seconds=15),
        history_days=3,
    )
    await log_coord.async_initialize()
    await log_coord.async_config_entry_first_refresh()

    # Backfill should store Bob, skip Old, and NOT fire EVENT_FACE_IDENTIFIED
    assert len(log_coord.face_history) == 1
    assert log_coord.face_history[0]["emp_name"] == "Bob"
    assert [e for e in ha_env.bus.events if e[0] == const.EVENT_FACE_IDENTIFIED] == []

    # Path traversal safety
    assert await log_coord.async_read_snapshot("../etc/passwd") is None
    assert await log_coord.async_read_snapshot("sub/test.jpg") is None

    # Subsequent poll discovers Alice and fires EVENT_FACE_IDENTIFIED + callback
    cb_events = []
    unsub = log_coord.add_face_callback(cb_events.append)
    pages[0] = [
        {"devSn": "SN1", "devName": "Lobby", "empId": "E2", "empName": "Alice", "eventType": 21, "eventTime": new_time, "captureImage": "https://oss.example/alice.jpg"},
        pages[0][0],
    ]
    await log_coord._async_update_data()
    assert len(log_coord.face_history) == 2
    assert log_coord.face_history[0]["emp_name"] == "Alice"
    assert len(cb_events) == 1
    assert len([e for e in ha_env.bus.events if e[0] == const.EVENT_FACE_IDENTIFIED]) == 1
    unsub()

    # Ring coordinator tests
    api.async_get_late_calling_push_msg = AsyncMock(return_value={
        "callId": "call-999",
        "devSn": "SN1",
        "devName": "Lobby",
    })
    ring_coord = coord_mod.FirstKeeperRingCoordinator(
        hass=ha_env,
        api=api,
        log_coordinator=log_coord,
        update_interval=timedelta(seconds=5),
    )
    ring_cbs = []
    ring_coord.add_ring_callback(ring_cbs.append)
    await ring_coord.async_config_entry_first_refresh()
    # A call already on the server at startup is remembered, not announced.
    assert ring_coord.is_ringing_for("SN1") is False
    assert len(ring_cbs) == 0
    assert [e for e in ha_env.bus.events if e[0] == const.EVENT_RING] == []
    await ring_coord._async_update_data()
    assert len(ring_cbs) == 0

    # A new call fires once.
    api.async_get_late_calling_push_msg = AsyncMock(return_value={
        "callId": "call-1000",
        "devSn": "SN1",
        "devName": "Lobby",
    })
    await ring_coord._async_update_data()
    assert ring_coord.is_ringing_for("SN1") is True
    assert len(ring_cbs) == 1
    assert len([e for e in ha_env.bus.events if e[0] == const.EVENT_RING]) == 1
    # Duplicate poll should NOT re-fire
    await ring_coord._async_update_data()
    assert len(ring_cbs) == 1
    # Hold expiry
    dt_mod._set_now(now + timedelta(seconds=31))
    assert ring_coord.is_ringing_for("SN1") is False


# ---------------------------------------------------------------------------
# config_flow.py tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_login_sends_force_flag_and_logs_refusal(ha_env, caplog):
    api_mod = importlib.import_module("custom_components.firstkeeper.api")
    seen = []

    def handler(method, url, kwargs):
        seen.append(kwargs["params"]["isForceLogin"])
        if len(seen) == 1:
            return FakeResponse({"code": 0, "data": {"accessToken": "t", "id": 1}})
        return FakeResponse({"code": 1001, "msg": "bad credentials"})

    client = api_mod.FirstKeeperApiClient(
        session=FakeSession(handler), email="u@example.com", password="pw"
    )
    await client.async_login()
    assert seen[-1] == "true"

    with pytest.raises(api_mod.FirstKeeperAuthError):
        await client.async_login()
    assert "FirstKeeper login refused" in caplog.text


@pytest.mark.asyncio
async def test_config_flow_user_and_reconfigure(ha_env, monkeypatch):
    cf_mod = importlib.import_module("custom_components.firstkeeper.config_flow")
    api_mod = importlib.import_module("custom_components.firstkeeper.api")

    class FakeClient:
        mode = "ok"
        logins = []
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            FakeClient.last_kwargs = kwargs
            self.access_token = None
            self.user_id = None
        async def async_login(self):
            FakeClient.logins.append((self.kwargs["email"], self.kwargs["password"]))
            if self.mode == "auth":
                raise api_mod.FirstKeeperAuthError("bad credentials")
            if self.mode == "conn":
                raise api_mod.FirstKeeperError("down")
            self.access_token = f"tok_{len(FakeClient.logins)}"
            self.user_id = 4242
            return {"accessToken": self.access_token, "id": self.user_id}
        async def async_get_communities(self):
            return [{"id": 1, "name": "My Home"}]
        async def async_get_doors(self):
            if self.mode == "no_doors":
                return []
            return [{"devSn": "SN1"}]

    monkeypatch.setattr(cf_mod, "FirstKeeperApiClient", FakeClient)

    flow = cf_mod.FirstKeeperConfigFlow()
    flow.hass = ha_env
    base = {"email": " e@x.com ", "password": "pw", "history_days": 5, "log_interval": 20, "ring_interval": 6}

    form = await flow.async_step_user(None)
    assert form["type"] == "form"

    FakeClient.mode = "auth"
    res = await flow.async_step_user(dict(base))
    assert res["errors"]["base"] == "invalid_auth"

    FakeClient.mode = "conn"
    res = await flow.async_step_user(dict(base))
    assert res["errors"]["base"] == "cannot_connect"

    FakeClient.mode = "no_doors"
    res = await flow.async_step_user(dict(base))
    assert res["errors"]["base"] == "no_doors"

    # Happy path: logs in with email and password and stores the captured token
    FakeClient.mode = "ok"
    res = await flow.async_step_user(dict(base))
    assert res["type"] == "create_entry"
    assert res["title"] == "My Home"
    assert FakeClient.logins[-1] == ("e@x.com", "pw")
    assert res["data"]["email"] == "e@x.com"
    assert res["data"]["password"] == "pw"
    assert res["data"]["access_token"].startswith("tok_")
    assert res["data"]["user_id"] == 4242
    assert res["data"]["allow_auto_login"] is False
    assert "force_login" not in res["data"]

    # Reconfigure logs in again and replaces the token
    ce_mod = sys.modules["homeassistant.config_entries"]
    entry = ce_mod.ConfigEntry(entry_id="e1", data=res["data"])
    flow._get_reconfigure_entry = lambda: entry
    old_token = res["data"]["access_token"]

    FakeClient.mode = "auth"
    bad = await flow.async_step_reconfigure({"email": "e@x.com", "password": "wrong"})
    assert bad["errors"]["base"] == "invalid_auth"

    FakeClient.mode = "ok"
    reconf = await flow.async_step_reconfigure(
        {"email": "e@x.com", "password": "pw2", "allow_auto_login": True}
    )
    assert reconf["type"] == "abort"
    assert reconf["data"]["access_token"] != old_token
    assert reconf["data"]["password"] == "pw2"
    assert reconf["data"]["allow_auto_login"] is True
    assert reconf["data"]["history_days"] == 5


# ---------------------------------------------------------------------------
# Entity platforms & __init__.py tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_entities_and_init(ha_env, monkeypatch):
    init_mod = importlib.import_module("custom_components.firstkeeper")
    lock_mod = importlib.import_module("custom_components.firstkeeper.lock")
    bs_mod = importlib.import_module("custom_components.firstkeeper.binary_sensor")
    sensor_mod = importlib.import_module("custom_components.firstkeeper.sensor")
    event_mod = importlib.import_module("custom_components.firstkeeper.event")
    image_mod = importlib.import_module("custom_components.firstkeeper.image")
    api_mod = importlib.import_module("custom_components.firstkeeper.api")
    const = importlib.import_module("custom_components.firstkeeper.const")

    door = {
        "devSn": "SN99",
        "doorName": "Front Door",
        "modelName": "TM-X1",
        "relayIndex": 1,
        "accLockDriverDelay": 4,
        "connectionStatus": 1,
        "sipMode": 2,
        "fullName": "Building / Front Door",
    }

    fake_api = MagicMock()
    fake_api.async_open_door = AsyncMock(return_value={"code": 0})
    fake_api.async_download_bytes = AsyncMock(return_value=b"dl_bytes")
    fake_api.async_enter_trtc_room = AsyncMock(return_value={
        "sdkAppId": 1400, "roomId": 123, "userId": "77", "userSig": "sig", "callId": "c", "devSn": "SN99"
    })

    log_coord = MagicMock()
    log_coord.entry_id = "e1"
    log_coord.doors = [door]
    log_coord.history_days = 3
    log_coord.get_latest_face = MagicMock(return_value={
        "id": "rec1", "dev_sn": "SN99", "emp_id": "E1", "emp_name": "Jane",
        "event_time": "2026-12-28T11:00:00+00:00", "event_type_name": "face_recognition",
        "snapshot_file": "rec1.jpg", "capture_url": "https://oss.example/rec1.jpg",
    })
    log_coord.get_face_history_for_dev = MagicMock(return_value=[log_coord.get_latest_face("SN99")])
    log_coord.async_read_snapshot = AsyncMock(side_effect=lambda fn: b"cached_jpg" if fn == "rec1.jpg" else None)

    ring_coord = MagicMock()
    ring_coord.is_ringing_for = MagicMock(return_value=True)

    ha_env.data[const.DOMAIN] = {
        "e1": {
            "entry_id": "e1",
            "api": fake_api,
            "log_coordinator": log_coord,
            "ring_coordinator": ring_coord,
        }
    }

    # Lock entity
    lock = lock_mod.FirstKeeperLock(fake_api, log_coord, door)
    lock.hass = ha_env
    assert lock._attr_is_locked is True
    await lock.async_unlock()
    assert lock._attr_is_locked is False
    fake_api.async_open_door.assert_awaited_once_with("SN99", 1)
    # Trigger scheduled relock callback
    scheduled = sys.modules["homeassistant.helpers.event"]._scheduled[-1]
    assert scheduled["delay"] == 4
    scheduled["action"](None)
    assert lock._attr_is_locked is True

    # Binary sensor
    ring_bs = bs_mod.FirstKeeperRingingSensor(ring_coord, door)
    assert ring_bs.is_on is True

    # Sensors
    face_s = sensor_mod.FirstKeeperLastFaceSensor(log_coord, door)
    assert face_s.native_value == "Jane"
    assert face_s.extra_state_attributes["history_count"] == 1
    conn_s = sensor_mod.FirstKeeperConnectionSensor(log_coord, door)
    assert conn_s.native_value == "online"
    assert conn_s.extra_state_attributes["dev_sn"] == "SN99"

    # Event entities
    db_ev = event_mod.FirstKeeperDoorbellEvent(ring_coord, log_coord, door)
    db_ev._on_ring({"dev_sn": "SN99", "call_id": "c1"})
    assert db_ev.triggered_events[0][0] == "ring"

    f_ev = event_mod.FirstKeeperFaceEvent(log_coord, door)
    f_ev._on_face({"dev_sn": "SN99", "emp_id": "E1", "emp_name": "Jane", "event_time": "t", "id": "rec1"})
    assert f_ev.triggered_events[0][0] == "face_identified"

    # Image entity
    img_ent = image_mod.FirstKeeperLastFaceImage(ha_env, fake_api, log_coord, door)
    assert await img_ent.async_image() == b"cached_jpg"

    # Snapshot HTTP View
    view = init_mod.FirstKeeperSnapshotView(ha_env)
    assert (await view.get(MagicMock(), "../secret.jpg")).status == 400
    assert (await view.get(MagicMock(), "notes.txt")).status == 400
    assert (await view.get(MagicMock(), "missing.jpg")).status == 404
    ok_resp = await view.get(MagicMock(), "rec1.jpg")
    assert ok_resp.status == 200
    assert ok_resp.body == b"cached_jpg"

    # Websocket commands
    conn = MagicMock()
    await init_mod.ws_get_face_history(ha_env, conn, {"id": 1, "dev_sn": "SN99", "limit": 50})
    conn.send_result.assert_called_once()
    ws_items = conn.send_result.call_args[0][1]["items"]
    assert ws_items[0]["snapshot_url"] == "/api/firstkeeper/snapshot/rec1.jpg?authSig=test_sig"

    conn2 = MagicMock()
    await init_mod.ws_enter_trtc_room(ha_env, conn2, {"id": 2, "dev_sn": "SN99"})
    conn2.send_result.assert_called_once()

    fake_api.async_enter_trtc_room = AsyncMock(side_effect=api_mod.FirstKeeperAuthError("expired"))
    conn3 = MagicMock()
    await init_mod.ws_enter_trtc_room(ha_env, conn3, {"id": 3, "dev_sn": "SN99"})
    conn3.send_error.assert_called_once_with(3, "auth_expired", "expired")

    # Setup & unload
    assert await init_mod.async_setup(ha_env, {}) is True
    ha_env.http.async_register_static_paths.assert_awaited_once()

    # Check multi-relay unique_id collision observation
    door2 = {**door, "relayIndex": 2}
    bs1 = bs_mod.FirstKeeperRingingSensor(ring_coord, door)
    bs2 = bs_mod.FirstKeeperRingingSensor(ring_coord, door2)
    assert bs1._attr_unique_id == bs2._attr_unique_id  # Confirms documented collision


@pytest.mark.asyncio
async def test_setup_and_unload_entry(ha_env, monkeypatch):
    init_mod = importlib.import_module("custom_components.firstkeeper")
    const = importlib.import_module("custom_components.firstkeeper.const")
    ce_mod = sys.modules["homeassistant.config_entries"]
    fe_mod = sys.modules["homeassistant.components.frontend"]

    def handler(method, url, kwargs):
        if url.endswith("/appUser/app/getCommunityList"):
            return FakeResponse({"code": 0, "data": [{"id": 1, "companyId": 2, "name": "Home"}]})
        if url.endswith("/sqDoor/app/getDoorRole"):
            return FakeResponse({"code": 0, "data": [{"devSn": "SN1", "doorName": "Door"}]})
        if url.endswith("/accEventlog/app/getOpenDoorLog"):
            return FakeResponse({"code": 0, "data": {"list": []}})
        if url.endswith("/appUserSdk/getLateCallingPushMsg"):
            return FakeResponse({"code": 0, "data": None})
        return FakeResponse({"code": -1})

    monkeypatch.setattr(
        init_mod, "async_get_clientsession", lambda hass: FakeSession(handler)
    )

    entry = ce_mod.ConfigEntry(
        entry_id="ent_setup",
        data={
            const.CONF_ACCESS_TOKEN: "tok",
            const.CONF_EMAIL: "u@example.com",
            const.CONF_HISTORY_DAYS: 3,
            const.CONF_LOG_INTERVAL: 15,
            const.CONF_RING_INTERVAL: 5,
        },
    )
    assert await init_mod.async_setup_entry(ha_env, entry) is True
    assert init_mod.CARD_URL in fe_mod._urls
    ha_env.config_entries.async_forward_entry_setups.assert_awaited_once_with(
        entry, const.PLATFORMS
    )

    # A renewed token is written back to the config entry
    api = ha_env.data[const.DOMAIN]["ent_setup"]["api"]
    api._token_callback("tok_renewed", 4242)
    saved = ha_env.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[const.CONF_ACCESS_TOKEN] == "tok_renewed"
    assert saved[const.CONF_USER_ID] == 4242

    assert await init_mod.async_unload_entry(ha_env, entry) is True
    assert init_mod.CARD_URL not in fe_mod._urls


@pytest.mark.asyncio
async def test_coordinator_pruning_and_null_event_type(ha_env):
    coord_mod = importlib.import_module("custom_components.firstkeeper.coordinator")
    dt_mod = sys.modules["homeassistant.util.dt"]
    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
    dt_mod._set_now(now)

    api = MagicMock()
    api.async_get_doors = AsyncMock(return_value=[])
    api.async_get_open_door_log = AsyncMock(return_value=[])

    log_coord = coord_mod.FirstKeeperLogCoordinator(
        hass=ha_env,
        api=api,
        entry_id="e_prune",
        update_interval=timedelta(seconds=15),
        history_days=3,
    )
    await log_coord.async_initialize()

    # Seed an expired face entry + orphan jpg file
    stale_time = (now - timedelta(days=4)).isoformat()
    fresh_time = (now - timedelta(hours=2)).isoformat()
    (log_coord.snapshot_dir / "stale.jpg").write_bytes(b"old")
    (log_coord.snapshot_dir / "orphan.jpg").write_bytes(b"orphan")
    (log_coord.snapshot_dir / "fresh.jpg").write_bytes(b"fresh")

    log_coord.face_history = [
        {"id": "stale", "event_time": stale_time, "snapshot_file": "stale.jpg"},
        {"id": "fresh", "event_time": fresh_time, "snapshot_file": "fresh.jpg"},
    ]
    pruned = await log_coord._async_prune_history()
    assert pruned is True
    assert len(log_coord.face_history) == 1
    assert log_coord.face_history[0]["id"] == "fresh"
    assert not (log_coord.snapshot_dir / "stale.jpg").exists()
    assert not (log_coord.snapshot_dir / "orphan.jpg").exists()
    assert (log_coord.snapshot_dir / "fresh.jpg").exists()

    # eventType=None is tolerated and is not treated as a face event
    recent_time = (now - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    api.async_get_open_door_log = AsyncMock(return_value=[
        {"devSn": "SN1", "empId": "E1", "eventType": None, "eventTime": recent_time}
    ])
    api.async_download_bytes = AsyncMock(return_value=None)
    log_coord.face_history.append({
        "id": "nosnap", "dev_sn": "SN1", "event_time": fresh_time,
        "snapshot_file": "nosnap.jpg", "capture_url": "https://oss.example/expired.jpg",
    })
    result = await log_coord._async_update_data()
    assert {f["id"] for f in result["face_history"]} == {"fresh", "nosnap"}

    # A snapshot that keeps failing is retried a bounded number of times
    for _ in range(5):
        await log_coord._async_update_data()
    assert api.async_download_bytes.await_count == coord_mod.MAX_SNAPSHOT_ATTEMPTS

    # Timestamps without a UTC offset are treated as UTC, not left naive
    parsed = coord_mod._parse_utc_event_time("2026-12-28T10:00:00")
    assert parsed is not None and parsed.tzinfo is not None
    assert coord_mod._parse_event_type("21") == 21
    assert coord_mod._parse_event_type("abc") == -1


def test_brand_icons():
    import struct

    brand_dir = REPO_ROOT / "custom_components" / "firstkeeper" / "brand"
    expected_sizes = {
        "icon.png": (256, 256),
        "icon@2x.png": (512, 512),
        "dark_icon.png": (256, 256),
        "dark_icon@2x.png": (512, 512),
    }
    actual_files = {p.name for p in brand_dir.iterdir() if p.is_file()}
    assert actual_files == set(expected_sizes)

    for filename, expected_dims in expected_sizes.items():
        raw = (brand_dir / filename).read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        width, height, _bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
        assert (width, height) == expected_dims
        assert color_type == 6  # RGBA with transparency
