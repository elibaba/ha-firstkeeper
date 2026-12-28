"""Data update coordinators for ThinMoo FirstKeeper."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import FirstKeeperApiClient, FirstKeeperAuthError, FirstKeeperError
from .const import (
    DOMAIN,
    DOOR_REFRESH_SECONDS,
    EVENT_FACE_IDENTIFIED,
    EVENT_RING,
    EVENT_TYPE_MAP,
    FACE_EVENT_TYPES,
    ISSUE_AUTH_EXPIRED,
    MAX_LOG_PAGES,
    RING_HOLD_SECONDS,
    SNAPSHOT_SUBDIR,
    STORE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

MAX_SNAPSHOT_ATTEMPTS = 3


def _parse_utc_event_time(value: str | None) -> datetime | None:
    """Parse ThinMoo eventTime string ('YYYY-MM-DD HH:MM:SS') as UTC."""
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        parsed = dt_util.parse_datetime(value)
        if parsed is not None and parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed


def _parse_event_type(value: Any) -> int:
    """Coerce ThinMoo eventType to int, tolerating null or malformed values."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _record_id(dev_sn: str, emp_id: str, iso_time: str, event_type: int) -> str:
    raw = f"{dev_sn}:{emp_id}:{iso_time}:{event_type}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _parse_ring_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract sanitized ring fields from getLateCallingPushMsg data."""
    aps = payload.get("aps")
    alert = aps.get("alert") if isinstance(aps, dict) else payload.get("alert")
    if isinstance(alert, str):
        try:
            alert = json.loads(alert)
        except ValueError:
            alert = {}
    if not isinstance(alert, dict):
        alert = payload

    relay_raw = alert.get("relayIndex")
    try:
        relay_index = int(relay_raw) if relay_raw is not None else 1
    except (TypeError, ValueError):
        relay_index = 1

    return {
        "call_id": str(alert.get("callId") or ""),
        "dev_sn": str(alert.get("devSn") or alert.get("dev_sn") or ""),
        "dev_name": str(alert.get("devName") or alert.get("dev_name") or ""),
        "community_id": alert.get("communityId"),
        "relay_index": relay_index,
        "sip_mode": alert.get("sipMode"),
        "caller_pic": str(alert.get("callerpic") or alert.get("callerPic") or ""),
        "target_id": str(alert.get("targetId") or ""),
    }


def _set_auth_issue(hass: HomeAssistant, entry_id: str, active: bool) -> None:
    issue_id = f"{ISSUE_AUTH_EXPIRED}_{entry_id}"
    if active:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_AUTH_EXPIRED,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


class FirstKeeperLogCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for door list, open-door logs, 3-day Face ID history, and snapshots."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: FirstKeeperApiClient,
        entry_id: str,
        update_interval: timedelta,
        history_days: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_logs",
            update_interval=update_interval,
        )
        self.api = api
        self.entry_id = entry_id
        self.history_days = history_days
        self.snapshot_dir = Path(hass.config.path(".storage", DOMAIN, SNAPSHOT_SUBDIR))
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}_{entry_id}_history"
        )

        self.doors: list[dict[str, Any]] = []
        self._last_door_refresh: datetime | None = None
        self.face_history: list[dict[str, Any]] = []
        self._seen_log_ids: dict[str, str] = {}
        self._backfill_done = False
        self._snapshot_failures: dict[str, int] = {}
        self._face_callbacks: list[Callable[[dict[str, Any]], None]] = []

    def add_face_callback(
        self, cb: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        self._face_callbacks.append(cb)

        def _remove() -> None:
            if cb in self._face_callbacks:
                self._face_callbacks.remove(cb)

        return _remove

    async def async_initialize(self) -> None:
        await self.hass.async_add_executor_job(
            lambda: self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        )
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self.face_history = stored.get("face_history") or []
            self._seen_log_ids = stored.get("seen_log_ids") or {
                e["id"]: e["event_time"] for e in self.face_history if "id" in e
            }
            self._backfill_done = bool(self.face_history)
        await self._async_prune_history()

    async def async_read_snapshot(self, filename: str) -> bytes | None:
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return None
        path = self.snapshot_dir / filename

        def _read() -> bytes | None:
            return path.read_bytes() if path.is_file() else None

        return await self.hass.async_add_executor_job(_read)

    def _list_snapshot_files(self) -> set[str]:
        """Return cached snapshot filenames. Blocking; run in the executor."""
        if not self.snapshot_dir.exists():
            return set()
        return {p.name for p in self.snapshot_dir.iterdir() if p.is_file()}

    async def _async_save_snapshot(self, filename: str, content: bytes) -> None:
        path = self.snapshot_dir / filename

        def _write() -> None:
            self.snapshot_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

        await self.hass.async_add_executor_job(_write)

    async def _async_prune_history(self) -> bool:
        cutoff = dt_util.utcnow() - timedelta(days=self.history_days)
        before_len = len(self.face_history)

        kept_faces: list[dict[str, Any]] = []
        for item in self.face_history:
            ts = dt_util.parse_datetime(item.get("event_time", ""))
            if ts and ts >= cutoff:
                kept_faces.append(item)
        kept_faces.sort(key=lambda x: x.get("event_time", ""), reverse=True)
        self.face_history = kept_faces

        seen_cutoff = cutoff - timedelta(hours=6)
        self._seen_log_ids = {
            lid: ts_str
            for lid, ts_str in self._seen_log_ids.items()
            if (dt := dt_util.parse_datetime(ts_str)) is not None and dt >= seen_cutoff
        }

        keep_files = {
            item["snapshot_file"]
            for item in self.face_history
            if item.get("snapshot_file")
        }

        def _cleanup_files() -> None:
            if not self.snapshot_dir.exists():
                return
            for file_path in self.snapshot_dir.glob("*.jpg"):
                if file_path.name not in keep_files:
                    try:
                        file_path.unlink()
                    except OSError:
                        pass

        await self.hass.async_add_executor_job(_cleanup_files)
        return len(self.face_history) != before_len

    def get_latest_face(self, dev_sn: str) -> dict[str, Any] | None:
        for item in self.face_history:
            if item.get("dev_sn") == dev_sn:
                return item
        return None

    def get_face_history_for_dev(self, dev_sn: str | None = None) -> list[dict[str, Any]]:
        if not dev_sn:
            return list(self.face_history)
        return [item for item in self.face_history if item.get("dev_sn") == dev_sn]

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            now = dt_util.utcnow()
            if (
                not self.doors
                or self._last_door_refresh is None
                or (now - self._last_door_refresh).total_seconds() >= DOOR_REFRESH_SECONDS
            ):
                self.doors = await self.api.async_get_doors()
                self._last_door_refresh = now

            cutoff = now - timedelta(days=self.history_days)
            new_faces: list[dict[str, Any]] = []
            changed = False

            for page in range(1, MAX_LOG_PAGES + 1):
                rows = await self.api.async_get_open_door_log(curr_page=page)
                if not rows:
                    break

                hit_known = False
                hit_cutoff = False

                for raw in rows:
                    event_dt = _parse_utc_event_time(raw.get("eventTime"))
                    if event_dt is None:
                        continue
                    if event_dt < cutoff:
                        hit_cutoff = True
                        continue

                    dev_sn = str(raw.get("devSn", ""))
                    emp_id = str(raw.get("empId", ""))
                    event_type = _parse_event_type(raw.get("eventType"))
                    iso_time = event_dt.isoformat()
                    rid = _record_id(dev_sn, emp_id, iso_time, event_type)

                    if rid in self._seen_log_ids:
                        hit_known = True
                        continue

                    self._seen_log_ids[rid] = iso_time
                    changed = True

                    if event_type in FACE_EVENT_TYPES:
                        capture_url = raw.get("captureImage") or ""
                        snapshot_file = f"{rid}.jpg" if capture_url else ""
                        entry = {
                            "id": rid,
                            "dev_sn": dev_sn,
                            "dev_name": raw.get("devName") or "",
                            "emp_id": emp_id,
                            "emp_name": raw.get("empName") or "Unknown",
                            "event_type": event_type,
                            "event_type_name": EVENT_TYPE_MAP.get(
                                event_type, f"type_{event_type}"
                            ),
                            "event_time": iso_time,
                            "position": raw.get("positionFullName") or "",
                            "capture_url": capture_url,
                            "snapshot_file": snapshot_file,
                        }
                        self.face_history.append(entry)
                        new_faces.append(entry)

                if hit_cutoff or (self._backfill_done and hit_known):
                    break

            cached_files = await self.hass.async_add_executor_job(
                self._list_snapshot_files
            )
            for item in self.face_history:
                sf = item.get("snapshot_file")
                url = item.get("capture_url")
                if not sf or not url or sf in cached_files:
                    continue
                # Signed OSS URLs expire; stop retrying a snapshot that keeps failing.
                if self._snapshot_failures.get(sf, 0) >= MAX_SNAPSHOT_ATTEMPTS:
                    continue
                img_bytes = await self.api.async_download_bytes(url)
                if img_bytes:
                    await self._async_save_snapshot(sf, img_bytes)
                    self._snapshot_failures.pop(sf, None)
                else:
                    self._snapshot_failures[sf] = self._snapshot_failures.get(sf, 0) + 1

            pruned = await self._async_prune_history()
            if changed or pruned:
                await self._store.async_save(
                    {
                        "face_history": self.face_history,
                        "seen_log_ids": self._seen_log_ids,
                    }
                )

            if self._backfill_done and new_faces:
                for face_event in sorted(new_faces, key=lambda x: x["event_time"]):
                    self.hass.bus.async_fire(EVENT_FACE_IDENTIFIED, face_event)
                    for cb in list(self._face_callbacks):
                        cb(face_event)

            self._backfill_done = True
            _set_auth_issue(self.hass, self.entry_id, False)
            return {
                "doors": self.doors,
                "face_history": self.face_history,
            }
        except FirstKeeperAuthError as err:
            _set_auth_issue(self.hass, self.entry_id, True)
            raise UpdateFailed(str(err)) from err
        except FirstKeeperError as err:
            raise UpdateFailed(str(err)) from err


class FirstKeeperRingCoordinator(DataUpdateCoordinator[dict[str, Any] | None]):
    """Lightweight coordinator polling incoming intercom ring push messages."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: FirstKeeperApiClient,
        log_coordinator: FirstKeeperLogCoordinator,
        update_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_ring",
            update_interval=update_interval,
        )
        self.api = api
        self._log_coordinator = log_coordinator
        self._last_fp: str | None = None
        self._primed = False
        self._last_ring_at: datetime | None = None
        self._last_ring: dict[str, Any] | None = None
        self._ring_callbacks: list[Callable[[dict[str, Any]], None]] = []

    def add_ring_callback(
        self, cb: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        self._ring_callbacks.append(cb)

        def _remove() -> None:
            if cb in self._ring_callbacks:
                self._ring_callbacks.remove(cb)

        return _remove

    def is_ringing_for(self, dev_sn: str) -> bool:
        if not self._last_ring_at or not self._last_ring:
            return False
        elapsed = (dt_util.utcnow() - self._last_ring_at).total_seconds()
        if elapsed > RING_HOLD_SECONDS:
            return False
        ring_sn = self._last_ring.get("dev_sn") or ""
        if ring_sn:
            return ring_sn == dev_sn
        return len(self._log_coordinator.doors) == 1

    async def _async_update_data(self) -> dict[str, Any] | None:
        try:
            payload = await self.api.async_get_late_calling_push_msg()
            _set_auth_issue(self.hass, self._log_coordinator.entry_id, False)
        except FirstKeeperAuthError as err:
            _set_auth_issue(self.hass, self._log_coordinator.entry_id, True)
            raise UpdateFailed(str(err)) from err
        except FirstKeeperError as err:
            raise UpdateFailed(str(err)) from err

        first_poll = not self._primed
        self._primed = True

        if not payload:
            return None

        ring_info = _parse_ring_payload(payload)
        fp = (
            f"call:{ring_info['call_id']}"
            if ring_info["call_id"]
            else hashlib.sha256(
                json.dumps(ring_info, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()[:16]
        )

        if first_poll:
            # The API returns the latest call, which may be long over. Remember it
            # on startup without announcing a ring.
            self._last_fp = fp
            return ring_info

        if fp != self._last_fp:
            self._last_fp = fp
            self._last_ring_at = dt_util.utcnow()
            self._last_ring = ring_info
            _LOGGER.info("FirstKeeper ring event: %s", ring_info)
            self.hass.bus.async_fire(EVENT_RING, ring_info)
            for cb in list(self._ring_callbacks):
                cb(ring_info)

        return ring_info
