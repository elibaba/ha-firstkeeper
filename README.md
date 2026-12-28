# ThinMoo FirstKeeper for Home Assistant

An unofficial Home Assistant custom integration and bundled Lovelace card for **ThinMoo FirstKeeper** building intercom panels (`fk-app-api.thinmoo.com`).

> **Disclaimer:** This project is an unofficial, community-maintained integration built from reverse-engineering the FirstKeeper API. It is not affiliated with, endorsed by, or supported by ThinMoo. Use it at your own risk.

## Features

* **Momentary Cloud Door Unlock:** Exposes a `lock` entity per door/relay that unlocks via the ThinMoo cloud API and automatically resets to locked after the configured lock delay.
* **Incoming Call / Ring Detection:** Polls incoming intercom call pushes and exposes a `binary_sensor` (`Ringing`), a `Doorbell` `event` entity, and a `firstkeeper_ring` Home Assistant bus event.
* **Face ID History & Cached Snapshots:** Tracks recent Face ID entries (configurable 1 to 14 days retention), downloads snapshots locally behind Home Assistant authentication, exposes `Last face` (`sensor`), `Last face snapshot` (`image`), `Face identified` (`event`), and fires `firstkeeper_face_identified` on the event bus.
* **Bundled Intercom Lovelace Card (`custom:firstkeeper-intercom-card`):**
  * Live on-demand intercom video and two-way audio using Tencent Cloud TRTC (`trtc-js-sdk` v4), played unmuted with tap-to-resume fallback if browser autoplay is blocked.
  * Click the video during a call to enlarge it into a full-window modal overlay, with transparent volume (`−` / `+`) and close controls overlaid on top of the picture.
  * Shows the last recognized face (with name and timestamp) in the video frame while idle, or a static `"Intercom"` poster image when no recognized face snapshot is available.
  * Theme-matched **Talk** button (using your Home Assistant primary theme color), visual `RINGING` badge and highlight border when someone calls your panel, one-tap **Unlock Door** button (which switches to **"Door Open"** while the lock entity is unlocked and returns to **"Unlock Door"** once it relocks), and scrollable Face ID thumbnail strip with click-to-enlarge modal preview.
* **Token Expiry Alerts:** Creates a Home Assistant Repairs issue when the access token expires so you can log in again from the UI without restarting.

---

## Requirements

* **Home Assistant:** `2026.1.0` or newer (as specified in `hacs.json`).
* **ThinMoo FirstKeeper Account:** Your FirstKeeper email and password. Home Assistant logs in using ThinMoo's secondary client channel (`terminalApplyType=2`) so your mobile app can stay signed in (see [Logging In and the Mobile App](#2-logging-in-and-the-mobile-app)).
* **For Live Video & Audio in the Card:**
  * Tencent **`trtc-js-sdk` v4** (`trtc.js`), hosted locally at `/config/www/vendor/trtc.js` (or via a custom `trtc_sdk_url`). Note that **v4 is required**; `trtc-sdk-v5` uses a different API and is not compatible with the card.
  * **HTTPS** on Home Assistant if you want to use the two-way audio **Talk** button (browsers require a secure context for `navigator.mediaDevices.getUserMedia`).

---

## 1. Installing the Integration

### Option A: HACS / Marketplace (Recommended)

> **Note:** On some Home Assistant installations, HACS is labeled **Marketplace** in the sidebar.

1. Open **HACS** (or **Marketplace**) in Home Assistant.
2. Click the three-dot menu in the top-right corner and select **Custom repositories**.
3. Enter `https://github.com/elibaba/ha-firstkeeper` as the **Repository**, select **Integration** as the **Category**, and click **Add**.
4. Find **ThinMoo FirstKeeper** in HACS / Marketplace and click **Download**.
5. **Restart Home Assistant** so the new custom component and static frontend paths are loaded.

### Option B: Manual Installation

1. Download or clone this repository.
2. Copy the `custom_components/firstkeeper` directory into your Home Assistant configuration directory at `/config/custom_components/firstkeeper`.
3. Verify that `/config/custom_components/firstkeeper/manifest.json` and `/config/custom_components/firstkeeper/frontend/firstkeeper-intercom-card.js` exist.
4. **Restart Home Assistant**.

---

## 2. Logging In and the Mobile App

The integration logs in with your FirstKeeper **email and password** during setup, captures the access token that ThinMoo returns, and uses that token for all later requests.

Home Assistant sends `terminalApplyType: "2"` (ThinMoo's secondary client channel) rather than the native mobile app's `terminalApplyType: "1"`. That places Home Assistant in a separate session slot on ThinMoo's backend: in live testing, Home Assistant and the FirstKeeper mobile app stay signed in simultaneously on the same account without kicking each other out.

* If the access token eventually expires, Home Assistant raises a **Repair** under **Settings → System → Repairs**.
* To renew the token manually, go to **Settings → Devices & Services → ThinMoo FirstKeeper → ⋮ → Reconfigure** and log in again.
* Your email, password, and current access token are stored in the Home Assistant config entry (`/config/.storage/core.config_entries`), like other integrations that use credentials.

### Automatic login (optional)

The option **Log in again automatically when the access token expires** is off by default. When enabled, Home Assistant automatically logs in again on the secondary channel (`terminalApplyType: "2"`) if its token expires, keeping the integration running without manual intervention.

---

## 3. Configuring the Integration

1. In Home Assistant, go to **Settings → Devices & Services**.
2. Click **Add Integration** and search for **ThinMoo FirstKeeper**.
3. Fill in the setup form and click **Submit**:

| Field | Required | Default | Range / Notes |
| --- | --- | --- | --- |
| **Email** | Yes | (none) | Your FirstKeeper account email. |
| **Password** | Yes | (none) | Your FirstKeeper account password. |
| **Log in again automatically when the access token expires** | No | Off | See [Automatic login](#automatic-login-optional). |
| **Face ID history retention (days)** | No | `3` | `1` to `14` days of local Face ID logs and cached `.jpg` snapshots. |
| **Log poll interval (seconds)** | No | `15` | `5` to `120` seconds between `/accEventlog/app/getOpenDoorLog` polls. |
| **Ring poll interval (seconds)** | No | `5` | `4` to `60` seconds between `/appUserSdk/getLateCallingPushMsg` polls. |

---

## 4. Entities & Events Created

For each authorized door/intercom panel returned by ThinMoo, the integration creates a device with the following entities:

| Platform | Entity Name | Category | Description & Key Attributes |
| --- | --- | --- | --- |
| `lock` | *(Device name)* | Primary | Momentary cloud unlock. Unlocks via `/sqDoor/app/openDoor` and auto-relocks after `accLockDriverDelay` seconds (default `5`s). |
| `binary_sensor` | `Ringing` | Primary | `sound` device class. Turns `on` for `30` seconds when an incoming call push is detected. |
| `sensor` | `Last face` | Primary | State is the most recently identified person's name (`emp_name`). Attributes: `history_count`, `history_days`, `dev_sn`, `event_id`, `emp_id`, `event_time`, `event_type_name`. |
| `sensor` | `Connection status` | Diagnostic | Shows `online`, `offline`, or `unknown`. Attributes: `dev_sn`, `model_name`, `sip_mode`, `full_name`. |
| `image` | `Last face snapshot` | Primary | Serves the latest locally cached Face ID JPEG snapshot (falls back to ThinMoo OSS download if not yet cached). |
| `event` | `Doorbell` | Primary | `doorbell` device class. Fires event type `ring` with call payload metadata. |
| `event` | `Face identified` | Primary | Fires event type `face_identified` with `emp_id`, `emp_name`, `event_time`, and `event_id`. |

### Home Assistant Event Bus Events

In addition to entity state changes, the integration fires two events on the Home Assistant event bus (note that historical backfill during initial startup does not fire `firstkeeper_face_identified`):

* **`firstkeeper_ring`**: Fired when a new incoming call is detected (`call_id`, `dev_sn`, `dev_name`, `community_id`, `relay_index`, `sip_mode`, `caller_pic`, `target_id`).
* **`firstkeeper_face_identified`**: Fired when a new Face ID event is detected (`id`, `dev_sn`, `dev_name`, `emp_id`, `emp_name`, `event_type`, `event_type_name`, `event_time`, `position`, `capture_url`, `snapshot_file`).

#### Example Ring Notification Automation

```yaml
alias: Intercom Ring Notification
trigger:
  - platform: state
    entity_id: binary_sensor.main_entrance_ringing
    to: "on"
action:
  - service: notify.mobile_app_your_phone
    data:
      title: "Intercom Ringing"
      message: "Someone is at the front door."
```

---

## 5. Installing & Configuring the Lovelace Card

The integration automatically registers the bundled custom card using a versioned URL (`/firstkeeper_frontend/firstkeeper-intercom-card.js?v=<version>`) via Home Assistant's frontend loader, so **you do not need to add a Dashboard Resource manually** and updates automatically bust the browser cache after a restart.

> **Note:** After installing and configuring the integration for the first time, **hard-refresh your browser** (`Ctrl+Shift+R` / `Cmd+Shift+R`) or clear the frontend cache in the Home Assistant Companion App so the `custom:firstkeeper-intercom-card` element is loaded.

While no call is active, the video area displays the latest recognized face snapshot (with name and timestamp), or a static `"Intercom"` poster image if no snapshot is available. During a call, click the video to enlarge it into a full-window modal overlay with transparent volume (`−` / `+`) and close controls overlaid on top of the picture.

### Step 1: Install the Tencent TRTC Web SDK v4 (Required for Live Video & Talk)

The card dynamically loads Tencent's `trtc-js-sdk` **v4** (default path `/local/vendor/trtc.js`, which maps to `/config/www/vendor/trtc.js`).

#### Option A: Host Locally in `/config/www/vendor/trtc.js` (Recommended)

Run the following on your Home Assistant host (via SSH / Terminal add-on):

```bash
mkdir -p /config/www/vendor
curl -L -o /config/www/vendor/trtc.js https://cdn.jsdelivr.net/npm/trtc-js-sdk@4/trtc.js
```

> **Important:** If `/config/www` did not exist before you created it, **restart Home Assistant** once so the `/local/` static route is activated. You can verify the file is served by opening `https://<your-ha-url>/local/vendor/trtc.js` in a browser.

#### Option B: Load Directly from CDN

If you prefer not to host `trtc.js` locally, omit the download above and set `trtc_sdk_url` in your card configuration:

```yaml
trtc_sdk_url: https://cdn.jsdelivr.net/npm/trtc-js-sdk@4/trtc.js
```

### Step 2: Find Your Panel's `dev_sn`

1. Go to **Developer Tools → States** in Home Assistant.
2. Search for your FirstKeeper entity, such as `sensor.<door_name>_connection_status` or `sensor.<door_name>_last_face`.
3. Copy the `dev_sn` value from its **Attributes** column.

### Step 3: Add the Card to Your Dashboard

1. Open a dashboard and click **Edit Dashboard** (pencil icon) → **Add Card**.
2. Search for **FirstKeeper Intercom**. It is listed with the other custom cards at the bottom of the card picker. You can also choose **Manual**.
3. Switch to the YAML editor and adjust the following configuration with your `dev_sn` and entity IDs:

```yaml
type: custom:firstkeeper-intercom-card
title: Main Entrance Intercom
dev_sn: "YOUR_DEVICE_SN"
lock_entity: lock.main_entrance
ring_entity: binary_sensor.main_entrance_ringing
face_sensor: sensor.main_entrance_last_face
trtc_sdk_url: /local/vendor/trtc.js  # Or https://cdn.jsdelivr.net/npm/trtc-js-sdk@4/trtc.js
```

#### Card Configuration Options

| Option | Required | Default | Description |
| --- | --- | --- | --- |
| `type` | Yes | (none) | Must be `custom:firstkeeper-intercom-card`. |
| `dev_sn` | Yes | (none) | Device serial number (`devSn`) of the intercom panel. |
| `title` | No | `"Intercom"` | Card header title. |
| `lock_entity` | No | `null` | Entity ID of the `lock` entity; when set, displays the **Unlock Door** button (shows **"Door Open"** while unlocked and returns to **"Unlock Door"** when locked again). |
| `ring_entity` | No | `null` | Entity ID of the `binary_sensor` (`Ringing`); shows the `RINGING` badge and red border when `on`. |
| `face_sensor` | No | `null` | Entity ID of `sensor.<door>_last_face`; triggers automatic refresh of the Face ID strip when a new face arrives. |
| `trtc_sdk_url` | No | `"/local/vendor/trtc.js"` | URL to Tencent `trtc-js-sdk` v4 script (`window.TRTC`). |

---

## Troubleshooting & Limitations

* **Repairs shows "FirstKeeper access token expired":** The token is no longer valid. Log in again via **Settings → Devices & Services → ThinMoo FirstKeeper → ⋮ → Reconfigure** (or enable **Log in again automatically when the access token expires**).
* **Missing door entries in Face ID history:** ThinMoo's `/accEventlog/app/getOpenDoorLog` endpoint only returns access records visible to the logged-in account (not neighbors or other residents hidden by the server), and the integration only tracks Face ID entries (`eventType == 21`), ignoring card, PIN, Bluetooth, and remote unlocks.
* **Video shows `Could not load /local/vendor/trtc.js` or fails to join:**
  * Verify `/config/www/vendor/trtc.js` exists and is reachable at `/local/vendor/trtc.js` in your browser.
  * Ensure you downloaded **`trtc-js-sdk` v4** (not `trtc-sdk-v5`).
* **Talk (microphone) button fails:** Modern browsers block microphone access (`getUserMedia`) on non-HTTPS origins (except `localhost`). Access Home Assistant over **HTTPS** to use two-way audio.
* **No audio when watching video (or autoplay blocked in mobile app):** When a browser or mobile WebView blocks unmuted autoplay, the card displays a **Tap to Play with Sound** overlay on top of the video; tap it to resume video and audio cleanly. In the Home Assistant Android Companion App, you can also enable **Settings → Companion App → Autoplay Videos** so live video and sound start in one tap without the extra prompt.
* **Custom element doesn't exist (`firstkeeper-intercom-card`):** Confirm the integration config entry is loaded without errors, then hard-refresh your browser or clear the HA Companion App frontend cache.
* **Live video user id:** The TRTC user id is read from the signature that ThinMoo returns for the call, with the account id from login as a fallback. If neither is available, **Watch Video** reports that the TRTC user id could not be determined.
* **Panels with several relays:** Doors that share one panel serial number (`devSn`) with different relay numbers are not fully supported yet. Only the `lock` entities are unique per relay.
* **Single community scope:** Currently selects the first community returned by ThinMoo (`communities[0]`).
* **Cloud polling:** Doorbell rings and Face ID logs rely on cloud polling (`ring_interval` and `log_interval`), so notifications may lag by a few seconds depending on your configured intervals.

---

## Development

The tests run without a Home Assistant installation. They use lightweight stand-ins for the `homeassistant` modules and a mocked TRTC client, so they check the integration logic, not a live ThinMoo account.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
node tests/test_card.mjs
```

## License

Released under the [MIT License](LICENSE).
