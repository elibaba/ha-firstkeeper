"""Async API client for ThinMoo FirstKeeper."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from datetime import datetime
import json
import logging
from typing import Any
import zlib

import aiohttp
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from .const import (
    APP_ID,
    APP_VERSION,
    AUTH_EXPIRED_CODES,
    BASE_URL,
    ENCRYPTED_KEY,
    OPEN_DOOR_SUCCESS_CODES,
    VERSION_CODE,
    WX_MINI_APP_ID,
)

_LOGGER = logging.getLogger(__name__)


class FirstKeeperError(Exception):
    """Base API error."""


class FirstKeeperAuthError(FirstKeeperError):
    """Authentication or token error."""


def _tz_offset_str() -> str:
    """Return local UTC offset formatted as +HH:MM / -HH:MM."""
    raw = datetime.now().astimezone().strftime("%z") or "+0000"
    return f"{raw[:3]}:{raw[3:]}"


def encrypt_aes_ecb(plaintext: str) -> str:
    """Encrypt a string using AES-256-ECB + PKCS7 padding, Base64-encoded."""
    cipher = AES.new(ENCRYPTED_KEY, AES.MODE_ECB)
    padded = pad(plaintext.encode("utf-8"), AES.block_size)
    return base64.b64encode(cipher.encrypt(padded)).decode("utf-8")


def user_id_from_user_sig(user_sig: str | None) -> str | None:
    """Extract the TRTC user id (TLS.identifier) embedded in a Tencent UserSig.

    A TLSSigAPIv2 UserSig is zlib-compressed JSON, Base64 encoded with
    '+', '/', '=' replaced by '*', '-', '_'. The identifier inside it is the
    only userId the signature is valid for, so it lets token-only setups
    (no login, so no cached user id) join the TRTC room.
    """
    if not user_sig or not isinstance(user_sig, str):
        return None
    try:
        raw = base64.b64decode(
            user_sig.replace("*", "+").replace("-", "/").replace("_", "=")
        )
        payload = json.loads(zlib.decompress(raw))
    except (ValueError, TypeError, zlib.error):
        return None
    if not isinstance(payload, dict):
        return None
    identifier = payload.get("TLS.identifier")
    return str(identifier) if identifier not in (None, "") else None


class FirstKeeperApiClient:
    """Async client communicating with fk-app-api.thinmoo.com."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str = "",
        password: str = "",
        access_token: str | None = None,
        allow_auto_login: bool = False,
        user_id: int | str | None = None,
        token_callback: Callable[[str, Any], None] | None = None,
        force_login: bool = True,
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._allow_auto_login = allow_auto_login
        self._token_callback = token_callback
        self._force_login = force_login
        self._login_lock = asyncio.Lock()

        self.access_token: str | None = access_token or None
        self.user_id: int | str | None = user_id or None
        self.phone: str | None = email or None
        self.community_id: int | None = None
        self.company_id: int | None = None

    def _headers(self) -> dict[str, str]:
        headers = {
            "content-type": "application/x-www-form-urlencoded",
            "language": "en_US",
            "versionCode": VERSION_CODE,
            "terminalAppVersion": APP_VERSION,
            "terminalOsType": "1",
            "terminalApplyType": "1",
            "deviceMac": "00:e0:81:e5:d0:b9",
            "timeZone": _tz_offset_str(),
        }
        if self.community_id is not None:
            headers["communityId"] = str(self.community_id)
        if self.company_id is not None:
            headers["companyId"] = str(self.company_id)
        return headers

    async def _request(
        self,
        path: str,
        data: dict[str, Any] | None = None,
        method: str = "GET",
        auth: bool = True,
        retry_on_auth: bool = True,
        timeout: int = 15,
    ) -> dict[str, Any]:
        if auth and not self.access_token:
            if self._allow_auto_login and self._password:
                await self.async_login()
            else:
                raise FirstKeeperAuthError(
                    "No FirstKeeper access token; reconfigure the integration to log in again"
                )

        used_token = self.access_token
        payload: dict[str, Any] = dict(data or {})
        payload["appId"] = APP_ID
        if auth and used_token:
            payload["accessToken"] = used_token

        url = f"{BASE_URL}{path}"
        req_timeout = aiohttp.ClientTimeout(total=timeout)

        try:
            clean_params = {
                k: (str(v).lower() if isinstance(v, bool) else str(v))
                for k, v in payload.items()
                if v is not None
            }
            if method.upper() == "GET":
                async with self._session.get(
                    url, params=clean_params, headers=self._headers(), timeout=req_timeout
                ) as resp:
                    resp.raise_for_status()
                    body = await resp.json(content_type=None)
            else:
                async with self._session.post(
                    url, data=clean_params, headers=self._headers(), timeout=req_timeout
                ) as resp:
                    resp.raise_for_status()
                    body = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise FirstKeeperError(f"Request {method} {path} failed: {err}") from err

        if not isinstance(body, dict):
            raise FirstKeeperError(f"Unexpected response from {path}: {body!r}")

        code = body.get("code")
        if auth and code in AUTH_EXPIRED_CODES:
            self.access_token = None
            if retry_on_auth and self._allow_auto_login and self._password:
                _LOGGER.debug("Session token expired (code=%s), re-logging in", code)
                await self.async_login(failed_token=used_token)
                return await self._request(
                    path,
                    data=data,
                    method=method,
                    auth=auth,
                    retry_on_auth=False,
                    timeout=timeout,
                )
            raise FirstKeeperAuthError(f"Auth expired ({code}): {body.get('msg')}")

        return body

    async def async_login(self, failed_token: str | None = None) -> dict[str, Any]:
        """Authenticate using AES-256-ECB encrypted credentials."""
        async with self._login_lock:
            if failed_token and self.access_token and self.access_token != failed_token:
                return {"accessToken": self.access_token, "id": self.user_id}

            res = await self._request(
                "/appUser/app/login",
                data={
                    "phone": encrypt_aes_ecb(self._email),
                    "password": encrypt_aes_ecb(self._password),
                    "deviceId": "ha-firstkeeper-client",
                    "deviceBrand": "HomeAssistant",
                    "deviceVersion": "Linux",
                    "appVersion": "1.1.0",
                    "isForceLogin": "true" if self._force_login else "false",
                    "wxMiniAppId": WX_MINI_APP_ID,
                    "verifyCode": "",
                    "jsCode": "",
                    "clientId": "",
                },
                method="GET",
                auth=False,
                retry_on_auth=False,
            )

            if res.get("code") != 0 or not isinstance(res.get("data"), dict):
                _LOGGER.warning(
                    "FirstKeeper login refused (isForceLogin=%s, code=%s): %s",
                    self._force_login,
                    res.get("code"),
                    res.get("msg"),
                )
                raise FirstKeeperAuthError(
                    f"Login failed (code={res.get('code')}): {res.get('msg')}"
                )

            user_data = res["data"]
            self.access_token = user_data.get("accessToken")
            self.user_id = user_data.get("id")
            self.phone = user_data.get("phone")
            if not self.access_token:
                raise FirstKeeperAuthError("Login response missing accessToken")
            if self._token_callback is not None:
                self._token_callback(self.access_token, self.user_id)
            return user_data

    async def async_get_communities(self) -> list[dict[str, Any]]:
        """Fetch communities for the logged-in user and cache the first one."""
        res = await self._request("/appUser/app/getCommunityList", method="GET")
        if res.get("code") != 0:
            raise FirstKeeperError(f"getCommunityList failed: {res.get('msg')}")
        communities = res.get("data") or []
        if communities:
            self.community_id = communities[0].get("id")
            self.company_id = communities[0].get("companyId")
        return communities

    async def async_get_doors(self) -> list[dict[str, Any]]:
        """Fetch authorized doors/intercom panels for the active community."""
        if self.community_id is None:
            await self.async_get_communities()
        if self.community_id is None:
            return []
        res = await self._request(
            "/sqDoor/app/getDoorRole",
            data={"communityId": self.community_id},
            method="GET",
        )
        if res.get("code") != 0:
            raise FirstKeeperError(f"getDoorRole failed: {res.get('msg')}")
        return res.get("data") or []

    async def async_open_door(self, dev_sn: str, relay_index: int = 1) -> dict[str, Any]:
        """Unlock a door via cloud API."""
        res = await self._request(
            "/sqDoor/app/openDoor",
            data={"devSn": dev_sn, "relayIndex": relay_index},
            method="GET",
            timeout=10,
        )
        if res.get("code") not in OPEN_DOOR_SUCCESS_CODES:
            raise FirstKeeperError(
                f"openDoor failed (code={res.get('code')}): {res.get('msg')}"
            )
        return res

    async def async_get_open_door_log(self, curr_page: int = 1) -> list[dict[str, Any]]:
        """Fetch a page of open-door / face-identification logs."""
        res = await self._request(
            "/accEventlog/app/getOpenDoorLog",
            data={"currPage": curr_page},
            method="GET",
            timeout=30,
        )
        if res.get("code") != 0:
            raise FirstKeeperError(f"getOpenDoorLog failed: {res.get('msg')}")
        data = res.get("data") or {}
        return data.get("list") or []

    async def async_get_late_calling_push_msg(self) -> dict[str, Any] | None:
        """Poll the latest incoming intercom call push message."""
        res = await self._request(
            "/appUserSdk/getLateCallingPushMsg",
            data={},
            method="GET",
            timeout=10,
        )
        if res.get("code") != 0:
            raise FirstKeeperError(f"getLateCallingPushMsg failed: {res.get('msg')}")
        data = res.get("data")
        return data if data else None

    async def async_enter_trtc_room(self, dev_sn: str) -> dict[str, Any]:
        """Request on-demand Tencent TRTC credentials for a live intercom call."""
        res = await self._request(
            "/devDevice/app/enterTrtcRoom",
            data={"devSn": dev_sn, "isShowLoading": False},
            method="POST",
            timeout=20,
        )
        if res.get("code") != 0:
            raise FirstKeeperError(
                f"enterTrtcRoom failed (code={res.get('code')}): {res.get('msg')}"
            )
        data = res.get("data")
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, dict):
            raise FirstKeeperError("enterTrtcRoom returned empty data")

        user_sig = data["trtcSign"]
        # Token-only setups never log in, so self.user_id is unknown. The
        # identifier signed into the UserSig is authoritative; fall back to
        # the cached login id only if the signature cannot be decoded.
        user_id = user_id_from_user_sig(user_sig) or (
            str(self.user_id) if self.user_id else ""
        )
        if not user_id:
            raise FirstKeeperError(
                "enterTrtcRoom: could not determine the TRTC user id from trtcSign"
            )

        return {
            "sdkAppId": int(data["trtcAppId"]),
            "roomId": int(data["trtcRoomId"]),
            "userId": user_id,
            "userSig": user_sig,
            "callId": data.get("callId", ""),
            "devSn": dev_sn,
        }

    async def async_download_bytes(self, url: str) -> bytes | None:
        """Download a snapshot image directly from ThinMoo OSS."""
        try:
            async with self._session.get(
                url, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status == 200:
                    return await resp.read()
                _LOGGER.warning("Snapshot download HTTP %s for %s", resp.status, url)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning("Snapshot download failed for %s: %s", url, err)
        return None
