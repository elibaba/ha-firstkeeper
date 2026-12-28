"""Constants for the ThinMoo FirstKeeper integration."""

DOMAIN = "firstkeeper"
# Keep in sync with manifest.json; used to bust the browser cache for the card.
INTEGRATION_VERSION = "0.5.0"

# Channel "2" uses ThinMoo's secondary/mini-app session slot so HA does not kick
# the native mobile app ("1") off the account.
TERMINAL_OS_TYPE = "1"
TERMINAL_APPLY_TYPE = "2"

BASE_URL = "https://fk-app-api.thinmoo.com"
APP_ID = "5daad888078046c5ac2b99594264e0ea"
WX_MINI_APP_ID = "wxa2633054510b77c4"
ENCRYPTED_KEY = b"1f537a5e52f0%@#c08d5051#!3060169"
APP_VERSION = "5.2.190"
VERSION_CODE = "44005"

CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_ACCESS_TOKEN = "access_token"
CONF_USER_ID = "user_id"
CONF_ALLOW_AUTO_LOGIN = "allow_auto_login"
CONF_LOG_INTERVAL = "log_interval"
CONF_RING_INTERVAL = "ring_interval"
CONF_HISTORY_DAYS = "history_days"

DEFAULT_ALLOW_AUTO_LOGIN = False
DEFAULT_LOG_INTERVAL = 15
DEFAULT_RING_INTERVAL = 5
DEFAULT_HISTORY_DAYS = 3
DOOR_REFRESH_SECONDS = 600
MAX_LOG_PAGES = 20
RING_HOLD_SECONDS = 30
SNAPSHOT_SIGN_MINUTES = 60

ISSUE_AUTH_EXPIRED = "auth_expired"

AUTH_EXPIRED_CODES = {1028, 99999}
OPEN_DOOR_SUCCESS_CODES = {0, 11001}
FACE_EVENT_TYPES = {21}

EVENT_TYPE_MAP: dict[int, str] = {
    0: "card",
    8: "remote",
    19: "bluetooth",
    20: "temp_password",
    21: "face_recognition",
    22: "id_card",
    23: "qr_code",
}

EVENT_RING = f"{DOMAIN}_ring"
EVENT_FACE_IDENTIFIED = f"{DOMAIN}_face_identified"

SNAPSHOT_SUBDIR = "snapshots"
STORE_VERSION = 1

PLATFORMS = ["lock", "binary_sensor", "sensor", "image", "event"]
