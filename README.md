# ThinMoo FirstKeeper for Home Assistant

An unofficial Home Assistant custom integration and bundled Lovelace card for **ThinMoo FirstKeeper** building intercom panels (`fk-app-api.thinmoo.com`).

> **Disclaimer:** This project is an unofficial, community-maintained integration built from reverse-engineering the FirstKeeper API. It is not affiliated with, endorsed by, or supported by ThinMoo. Use it at your own risk.

## Features

* **Momentary Cloud Door Unlock:** Exposes a `lock` entity per door/relay that unlocks via the ThinMoo cloud API and automatically resets to locked after the configured lock delay.
* **Incoming Call / Ring Detection:** Polls incoming intercom call pushes and exposes a `binary_sensor` (`Ringing`), a `Doorbell` `event` entity, and a `firstkeeper_ring` Home Assistant bus event.
* **Face ID History & Cached Snapshots:** Tracks recent Face ID entries (configurable 1 to 14 days retention), downloads snapshots locally behind Home Assistant authentication, exposes `Last face` (`sensor`), `Last face snapshot` (`image`), `Face identified` (`event`), and fires `firstkeeper_face_identified` on the event bus.
* **Bundled Intercom Lovelace Card (`custom:firstkeeper-intercom-card`):**
  * Live on-demand intercom video and two-way audio using Tencent Cloud TRTC (`trtc-js-sdk` v4).
  * Visual `RINGING` badge and highlight border when someone calls your panel.
  * One-tap **Unlock Door** button.
  * Scrollable Face ID history thumbnail strip with click-to-enlarge modal preview.
* **Token Expiry Alerts:** Creates a Home Assistant Repairs issue when the `access_token` expires so you can update it via the UI without restarting.

---

## Requirements

* **Home Assistant:** `2026.1.0` or newer (as specified in `hacs.json`).
* **ThinMoo FirstKeeper Account & Access Token:** An active `accessToken` captured from the FirstKeeper mobile app (see [Obtaining Your Access Token](#obtaining-your-access-token)).
* **For Live Video & Audio in the Card:**
  * Tencent **`trtc-js-sdk` v4** (`trtc.js`), hosted locally at `/config/www/vendor/trtc.js` (or via a custom `trtc_sdk_url`). Note that **v4 is required**; `trtc-sdk-v5` uses a different API and is not compatible with the card.
  * **HTTPS** on Home Assistant if you want to use the two-way audio **Talk** button (browsers require a secure context for `navigator.mediaDevices.getUserMedia`).

---

## 1. Installing the Integration

### Option A: HACS (Recommended)

1. Open **HACS** in Home Assistant.
2. Click the three-dot menu in the top-right corner and select **Custom repositories**.
3. Enter `https://github.com/elibaba/ha-firstkeeper` as the **Repository**, select **Integration** as the **Category**, and click **Add**.
4. Find **ThinMoo FirstKeeper** in HACS and click **Download**.
5. **Restart Home Assistant** so the new custom component and static frontend paths are loaded.

### Option B: Manual Installation

1. Download or clone this repository.
2. Copy the `custom_components/firstkeeper` directory into your Home Assistant configuration directory at `/config/custom_components/firstkeeper`.
3. Verify that `/config/custom_components/firstkeeper/manifest.json` and `/config/custom_components/firstkeeper/frontend/firstkeeper-intercom-card.js` exist.
4. **Restart Home Assistant**.

---

## 2. Obtaining Your Access Token

ThinMoo enforces a **single active session** per account. If Home Assistant logs in directly with your email and password, ThinMoo invalidates the mobile app session and signs you out on your phone.

To avoid signing out the FirstKeeper mobile app, this integration authenticates using your existing `access_token` (`allow_auto_login` is disabled by default):

1. Install an HTTPS inspection proxy on your phone or computer (such as **Proxyman**, **Charles Proxy**, or **mitmproxy**) and trust its root certificate on your phone.
2. Open the **FirstKeeper** mobile app while capturing traffic.
3. Inspect any authenticated API request to `https://fk-app-api.thinmoo.com` (for example `/appUser/app/getCommunityList` or `/sqDoor/app/getDoorRole`).
4. Copy the `accessToken` query/form parameter value.

When the token eventually expires, Home Assistant will raise a **Repair** warning under **Settings → System → Repairs**. Capture a fresh `accessToken` and update it via **Settings → Devices & Services → ThinMoo FirstKeeper → ⋮ → Reconfigure**.

---

## 3. Configuring the Integration

1. In Home Assistant, go to **Settings → Devices & Services**.
2. Click **Add Integration** and search for **ThinMoo FirstKeeper**.
3. Fill in the setup form and click **Submit**:

| Field | Required | Default | Range / Notes |
| --- | --- | --- | --- |
| **Access token** | Yes | (none) | Your ThinMoo `accessToken` string. |
| **Email (optional)** | No | `""` | Optional label used as fallback entry title if the community name is empty. |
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

The integration automatically registers the bundled custom card at `/firstkeeper_frontend/firstkeeper-intercom-card.js` using Home Assistant's frontend loader, so **you do not need to add a Dashboard Resource manually**.

> **Note:** After installing and configuring the integration for the first time, **hard-refresh your browser** (`Ctrl+Shift+R` / `Cmd+Shift+R`) or clear the frontend cache in the Home Assistant Companion App so the `custom:firstkeeper-intercom-card` element is loaded.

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
trtc_sdk_url: /local/vendor/trtc.js
```

#### Card Configuration Options

| Option | Required | Default | Description |
| --- | --- | --- | --- |
| `type` | Yes | (none) | Must be `custom:firstkeeper-intercom-card`. |
| `dev_sn` | Yes | (none) | Device serial number (`devSn`) of the intercom panel. |
| `title` | No | `"Intercom"` | Card header title. |
| `lock_entity` | No | `null` | Entity ID of the `lock` entity; when set, displays the **Unlock Door** button. |
| `ring_entity` | No | `null` | Entity ID of the `binary_sensor` (`Ringing`); shows the `RINGING` badge and red border when `on`. |
| `face_sensor` | No | `null` | Entity ID of `sensor.<door>_last_face`; triggers automatic refresh of the Face ID strip when a new face arrives. |
| `trtc_sdk_url` | No | `"/local/vendor/trtc.js"` | URL to Tencent `trtc-js-sdk` v4 script (`window.TRTC`). |

---

## Troubleshooting & Limitations

* **Repairs shows "FirstKeeper token expired":** Your `access_token` is no longer valid (usually because it expired or you signed in elsewhere). Capture a fresh `accessToken` from the mobile app and update it via **Settings → Devices & Services → ThinMoo FirstKeeper → ⋮ → Reconfigure**.
* **Video shows `Could not load /local/vendor/trtc.js` or fails to join:**
  * Verify `/config/www/vendor/trtc.js` exists and is reachable at `/local/vendor/trtc.js` in your browser.
  * Ensure you downloaded **`trtc-js-sdk` v4** (not `trtc-sdk-v5`).
* **Talk (microphone) button fails:** Modern browsers block microphone access (`getUserMedia`) on non-HTTPS origins (except `localhost`). Access Home Assistant over **HTTPS** to use two-way audio.
* **Custom element doesn't exist (`firstkeeper-intercom-card`):** Confirm the integration config entry is loaded without errors, then hard-refresh your browser or clear the HA Companion App frontend cache.
* **Live video with token only setups:** The integration never logs in, so it reads the TRTC user id from the signature that ThinMoo returns for the call. If ThinMoo changes that signature format, **Watch Video** reports that the TRTC user id could not be determined.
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
