(() => {
const FK_CARD_TYPE = "firstkeeper-intercom-card";
const FK_DEFAULT_POSTER = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">` +
    `<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">` +
    `<stop offset="0%" stop-color="#1e242d"/><stop offset="100%" stop-color="#11151b"/>` +
    `</linearGradient></defs>` +
    `<rect width="640" height="360" fill="url(#bg)"/>` +
    `<rect x="288" y="102" width="64" height="86" rx="12" fill="none" stroke="#6c7a89" stroke-width="4"/>` +
    `<circle cx="320" cy="134" r="14" fill="none" stroke="#6c7a89" stroke-width="4"/>` +
    `<circle cx="320" cy="166" r="6" fill="#6c7a89"/>` +
    `<text x="320" y="232" text-anchor="middle" fill="#d0d7de" font-family="system-ui,-apple-system,sans-serif" font-size="32" font-weight="600" letter-spacing="1">Intercom</text>` +
    `</svg>`
)}`;

const fkEscapeHtml = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])
  );

class FirstKeeperIntercomCard extends HTMLElement {
  static getStubConfig() {
    return {
      title: "Intercom",
      dev_sn: "YOUR_DEVICE_SN",
    };
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._client = null;
    this._localStream = null;
    this._inCall = false;
    this._micOn = false;
    this._history = [];
    this._lastFaceId = null;
    this._status = "";
    this._previewUrl = null;
    this._previewLabel = "";
  }

  setConfig(config) {
    if (!config.dev_sn) {
      throw new Error("firstkeeper-intercom-card requires 'dev_sn'");
    }
    this._config = {
      title: config.title || "Intercom",
      dev_sn: String(config.dev_sn),
      lock_entity: config.lock_entity || null,
      ring_entity: config.ring_entity || null,
      face_sensor: config.face_sensor || null,
      trtc_sdk_url: config.trtc_sdk_url || "/local/vendor/trtc.js",
    };
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;

    if (first) {
      this._loadHistory();
      this._render();
      return;
    }

    if (this._config.face_sensor) {
      const stateObj = hass.states[this._config.face_sensor];
      const eventId = stateObj?.attributes?.event_id || null;
      if (eventId && eventId !== this._lastFaceId) {
        this._lastFaceId = eventId;
        this._loadHistory();
      }
    }

    this._updateBadges();
    this._updateLockButton();
  }

  disconnectedCallback() {
    this._stopVideo();
  }

  async _ensureTrtcSdk() {
    if (window.TRTC) return window.TRTC;
    await new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = this._config.trtc_sdk_url;
      script.onload = resolve;
      script.onerror = () =>
        reject(
          new Error(
            `Could not load ${this._config.trtc_sdk_url}. Place Tencent trtc-js-sdk (v4) at /config/www/vendor/trtc.js.`
          )
        );
      document.head.appendChild(script);
    });
    if (!window.TRTC) {
      throw new Error("TRTC global not found after loading SDK script.");
    }
    return window.TRTC;
  }

  async _loadHistory() {
    if (!this._hass) return;
    try {
      const res = await this._hass.callWS({
        type: "firstkeeper/get_face_history",
        dev_sn: this._config.dev_sn,
        limit: 60,
      });
      this._history = res?.items || [];
      this._historyDays = Number(res?.history_days) || null;
      if (this._history.length > 0) {
        this._lastFaceId = this._history[0].id;
      }
      this._renderHistory();
    } catch (err) {
      this._setStatus(`History error: ${err.message || err}`);
    }
  }

  async _startVideo() {
    if (this._inCall) return;
    // Warm up WebAudio synchronously inside the tap handler for mobile WebViews.
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        this._audioCtx = this._audioCtx || new AudioCtx();
        if (this._audioCtx.state === "suspended") {
          this._audioCtx.resume?.().catch?.(() => {});
        }
      }
    } catch (e) {
      // Ignore if WebAudio is unavailable.
    }
    this._setStatus("Requesting intercom stream...");
    try {
      const TRTC = await this._ensureTrtcSdk();
      const creds = await this._hass.callWS({
        type: "firstkeeper/enter_trtc_room",
        dev_sn: this._config.dev_sn,
      });

      const client = TRTC.createClient({
        mode: "rtc",
        sdkAppId: creds.sdkAppId,
        userId: String(creds.userId),
        userSig: creds.userSig,
        enableAutoPlayDialog: false,
      });
      this._client = client;
      this._userId = String(creds.userId);

      client.on("stream-added", (evt) => {
        client.subscribe(evt.stream).catch((e) =>
          this._setStatus(`Subscribe error: ${e.message || e}`)
        );
      });

      client.on("stream-subscribed", (evt) => {
        const container = this.shadowRoot.getElementById("remote-video");
        if (container) {
          container.innerHTML = "";
          this._remoteStream = evt.stream;
          evt.stream.on?.("error", (err) => {
            const code = err?.getCode?.() ?? err?.code;
            if (
              code === 0x4043 ||
              code === "PLAY_NOT_ALLOWED" ||
              err?.name === "NotAllowedError"
            ) {
              this._showPlayPrompt();
            }
          });
          // Mobile WebViews may block autoplay after async signaling; surface an inline tap prompt.
          Promise.resolve(evt.stream.play(container, { objectFit: "contain", muted: false }))
            .then(() => {
              this._hidePlayPrompt();
              this._applyVolume();
              this._setStatus("Connected");
            })
            .catch(() => {
              this._showPlayPrompt();
            });
        }
      });

      client.on("stream-removed", () => {
        this._setStatus("Remote stream ended");
      });

      await client.join({ roomId: Number(creds.roomId) });
      this._inCall = true;
      this._setStatus("Waiting for panel video...");
      this._updateControls();
    } catch (err) {
      this._setStatus(`Video error: ${err.message || err}`);
      await this._stopVideo();
    }
  }

  async _toggleMic() {
    if (!this._inCall || !this._client) return;
    try {
      if (!this._micOn) {
        const TRTC = await this._ensureTrtcSdk();
        const stream = TRTC.createStream({
          userId: this._userId || "ha-local",
          audio: true,
          video: false,
        });
        await stream.initialize();
        await this._client.publish(stream);
        this._localStream = stream;
        this._micOn = true;
        this._setStatus("Mic live");
      } else {
        await this._client.unpublish(this._localStream);
        this._localStream.close();
        this._localStream = null;
        this._micOn = false;
        this._setStatus("Mic muted");
      }
      this._updateControls();
    } catch (err) {
      this._setStatus(`Mic error: ${err.message || err}`);
    }
  }

  async _stopVideo() {
    try {
      if (this._localStream) {
        if (this._client) {
          await this._client.unpublish(this._localStream).catch(() => {});
        }
        this._localStream.close();
        this._localStream = null;
      }
      if (this._client) {
        await this._client.leave().catch(() => {});
        this._client = null;
      }
    } finally {
      this._inCall = false;
      this._micOn = false;
      this._remoteStream = null;
      this._hidePlayPrompt();
      this._setExpanded(false);
      const container = this.shadowRoot?.getElementById("remote-video");
      if (container) container.innerHTML = "";
      this._updateControls();
    }
  }

  _formatTime(value) {
    return value
      ? new Date(value).toLocaleString([], {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        })
      : "";
  }

  // While no call is active, show the latest recognized face or a static Intercom poster.
  _updatePoster() {
    const poster = this.shadowRoot?.getElementById("video-poster");
    const caption = this.shadowRoot?.getElementById("poster-caption");
    if (!poster || !caption) return;
    if (this._inCall) {
      poster.style.display = "none";
      caption.style.display = "none";
      return;
    }
    const latest = this._history.find((item) => item.snapshot_url);
    if (!latest) {
      poster.onerror = null;
      if (this._posterUrl !== FK_DEFAULT_POSTER) {
        this._posterUrl = FK_DEFAULT_POSTER;
        poster.alt = "Intercom";
        poster.src = FK_DEFAULT_POSTER;
      }
      poster.style.display = "block";
      caption.style.display = "none";
      return;
    }
    if (this._posterUrl !== latest.snapshot_url) {
      this._posterUrl = latest.snapshot_url;
      poster.alt = latest.emp_name || "Last recognized face";
      poster.onerror = () => {
        // Signed snapshot links expire; show the static poster and refresh links at most once a minute.
        poster.onerror = null;
        this._posterUrl = FK_DEFAULT_POSTER;
        poster.alt = "Intercom";
        poster.src = FK_DEFAULT_POSTER;
        poster.style.display = "block";
        caption.style.display = "none";
        const now = Date.now();
        if (!this._posterRetryAt || now - this._posterRetryAt > 60000) {
          this._posterRetryAt = now;
          this._loadHistory();
        }
      };
      poster.src = latest.snapshot_url;
    }
    poster.style.display = "block";
    const when = this._formatTime(latest.event_time);
    caption.textContent = when ? `${latest.emp_name} \u00b7 ${when}` : `${latest.emp_name}`;
    caption.style.display = "block";
  }

  _setExpanded(expanded) {
    const wrap = this.shadowRoot?.getElementById("video-wrap");
    if (!wrap) return;
    this._expanded = Boolean(expanded) && this._inCall;
    wrap.classList.toggle("expanded", this._expanded);
    const closeBtn = this.shadowRoot.getElementById("video-close");
    if (closeBtn) closeBtn.style.display = this._expanded ? "inline-flex" : "none";
  }

  _showPlayPrompt() {
    this._playBlocked = true;
    const prompt = this.shadowRoot?.getElementById("play-prompt");
    if (prompt) prompt.style.display = "flex";
    this._setStatus("Tap the video to play with sound");
  }

  _hidePlayPrompt() {
    this._playBlocked = false;
    const prompt = this.shadowRoot?.getElementById("play-prompt");
    if (prompt) prompt.style.display = "none";
  }

  _resumePlayback() {
    if (!this._remoteStream) return;
    const volume = typeof this._volume === "number" ? this._volume : 1;
    const container = this.shadowRoot?.getElementById("remote-video");
    const media = container?.querySelectorAll?.("audio, video") || [];
    for (const el of media) {
      el.muted = false;
      el.volume = volume;
      Promise.resolve(el.play?.()).catch(() => {});
    }
    Promise.resolve(this._remoteStream.resume?.())
      .then(() => {
        this._hidePlayPrompt();
        this._applyVolume();
        this._setStatus("Connected");
      })
      .catch((err) => {
        this._setStatus(`Playback failed: ${err?.message || err}`);
      });
  }

  _changeVolume(delta) {
    const current = typeof this._volume === "number" ? this._volume : 1;
    this._volume = Math.min(1, Math.max(0, Math.round((current + delta) * 10) / 10));
    this._applyVolume();
  }

  _applyVolume() {
    const volume = typeof this._volume === "number" ? this._volume : 1;
    const label = this.shadowRoot?.getElementById("vol-level");
    if (label) label.textContent = `${Math.round(volume * 100)}%`;
    try {
      this._remoteStream?.setAudioVolume?.(volume);
    } catch (err) {
      // Fall through to setting the media elements directly.
    }
    const container = this.shadowRoot?.getElementById("remote-video");
    const media = container?.querySelectorAll?.("audio, video") || [];
    for (const el of media) {
      el.muted = false;
      el.volume = volume;
    }
  }

  async _unlockDoor() {
    if (!this._config.lock_entity || !this._hass) return;
    if (!this._hass.states?.[this._config.lock_entity]) {
      this._setStatus(`Lock entity not found: ${this._config.lock_entity}`);
      return;
    }
    this._setStatus("Unlocking...");
    try {
      await this._hass.callService("lock", "unlock", {
        entity_id: this._config.lock_entity,
      });
      this._setStatus("Door unlocked");
    } catch (err) {
      this._setStatus(`Unlock failed: ${err.message || err}`);
    }
  }

  _setStatus(text) {
    this._status = text;
    const el = this.shadowRoot?.getElementById("status");
    if (el) el.textContent = text;
  }

  _updateBadges() {
    const card = this.shadowRoot?.querySelector("ha-card");
    const badge = this.shadowRoot?.getElementById("ring-badge");
    if (!card || !badge || !this._hass) return;

    const ringing =
      this._config.ring_entity &&
      this._hass.states[this._config.ring_entity]?.state === "on";
    card.classList.toggle("ringing", Boolean(ringing));
    badge.style.display = ringing ? "inline-block" : "none";
  }

  _updateLockButton() {
    const unlockBtn = this.shadowRoot?.getElementById("btn-unlock");
    if (!unlockBtn) return;
    const state =
      this._config.lock_entity && this._hass
        ? this._hass.states?.[this._config.lock_entity]?.state
        : null;
    const isOpen = state === "unlocked" || state === "open";
    unlockBtn.textContent = isOpen ? "Door Open" : "Unlock Door";
    unlockBtn.classList.toggle("door-open", isOpen);
  }

  _updateControls() {
    const startBtn = this.shadowRoot?.getElementById("btn-start");
    const stopBtn = this.shadowRoot?.getElementById("btn-stop");
    const micBtn = this.shadowRoot?.getElementById("btn-mic");
    if (!startBtn || !stopBtn || !micBtn) return;

    startBtn.style.display = this._inCall ? "none" : "inline-flex";
    stopBtn.style.display = this._inCall ? "inline-flex" : "none";
    micBtn.style.display = this._inCall ? "inline-flex" : "none";
    micBtn.textContent = this._micOn ? "Mute Mic" : "Talk";
    const overlay = this.shadowRoot.getElementById("video-overlay");
    if (overlay) overlay.style.display = this._inCall ? "flex" : "none";
    this._updatePoster();
    this.shadowRoot.getElementById("video-wrap")?.classList.toggle("in-call", this._inCall);
  }

  _renderHistory() {
    const strip = this.shadowRoot?.getElementById("history-strip");
    const count = this.shadowRoot?.getElementById("history-count");
    if (!strip || !count) return;

    const total = this._history.length;
    const days = this._historyDays ? ` (${this._historyDays}d)` : "";
    count.textContent = `${total} ${total === 1 ? "face" : "faces"}${days}`;
    strip.innerHTML = "";
    this._updatePoster();

    for (const item of this._history) {
      const card = document.createElement("div");
      card.className = "thumb";
      const timeLabel = item.event_time
        ? new Date(item.event_time).toLocaleString([], {
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          })
        : "";

      if (item.snapshot_url) {
        const img = document.createElement("img");
        img.src = item.snapshot_url;
        img.alt = item.emp_name;
        img.loading = "lazy";
        card.appendChild(img);
      }

      const nameEl = document.createElement("div");
      nameEl.className = "thumb-name";
      nameEl.textContent = item.emp_name;

      const timeEl = document.createElement("div");
      timeEl.className = "thumb-time";
      timeEl.textContent = timeLabel;

      card.appendChild(nameEl);
      card.appendChild(timeEl);
      card.addEventListener("click", () => {
        if (!item.snapshot_url) return;
        this._previewUrl = item.snapshot_url;
        this._previewLabel = `${item.emp_name} - ${timeLabel}`;
        this._renderModal();
      });
      strip.appendChild(card);
    }
  }

  _renderModal() {
    const modal = this.shadowRoot?.getElementById("modal");
    if (!modal) return;
    if (!this._previewUrl) {
      modal.style.display = "none";
      return;
    }
    modal.style.display = "flex";
    this.shadowRoot.getElementById("modal-img").src = this._previewUrl;
    this.shadowRoot.getElementById("modal-caption").textContent = this._previewLabel;
  }

  _render() {
    this._posterUrl = null;
    this.shadowRoot.innerHTML = `
      <style>
        ha-card {
          padding: 14px;
          transition: box-shadow 0.2s ease, border 0.2s ease;
        }
        ha-card.ringing {
          border: 2px solid #e53935;
          box-shadow: 0 0 12px rgba(229, 57, 53, 0.5);
        }
        .header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          margin-bottom: 10px;
        }
        .title {
          font-size: 1.05rem;
          font-weight: 600;
        }
        .badge {
          display: none;
          background: #e53935;
          color: #fff;
          font-size: 0.75rem;
          font-weight: 700;
          padding: 2px 8px;
          border-radius: 999px;
        }
        #video-wrap {
          position: relative;
          margin-bottom: 10px;
        }
        #video-wrap.in-call {
          cursor: zoom-in;
        }
        #video-wrap.expanded {
          position: fixed;
          inset: 0;
          z-index: 1000;
          margin: 0;
          display: flex;
          align-items: center;
          justify-content: center;
          background: rgba(0, 0, 0, 0.9);
          cursor: zoom-out;
        }
        #video-wrap.expanded #remote-video {
          width: min(96vw, calc(92vh * 16 / 9));
        }
        #video-poster {
          display: none;
          position: absolute;
          inset: 0;
          width: 100%;
          height: 100%;
          object-fit: contain;
          background: #111;
          border-radius: 8px;
        }
        #poster-caption {
          display: none;
          position: absolute;
          left: 8px;
          bottom: 8px;
          max-width: calc(100% - 16px);
          padding: 2px 8px;
          border-radius: 999px;
          background: rgba(0, 0, 0, 0.45);
          color: #fff;
          font-size: 0.75rem;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        #play-prompt {
          display: none;
          position: absolute;
          inset: 0;
          z-index: 3;
          align-items: center;
          justify-content: center;
          background: rgba(0, 0, 0, 0.4);
          border-radius: 8px;
          cursor: pointer;
        }
        .play-prompt-pill {
          padding: 10px 18px;
          border-radius: 999px;
          background: var(--primary-color, #03a9f4);
          color: var(--text-primary-color, #fff);
          font-weight: 600;
          font-size: 0.95rem;
          box-shadow: 0 2px 10px rgba(0, 0, 0, 0.4);
        }
        #video-overlay {
          display: none;
          position: absolute;
          top: 8px;
          right: 8px;
          z-index: 4;
          align-items: center;
          gap: 6px;
          padding: 4px 6px;
          border-radius: 999px;
          background: rgba(0, 0, 0, 0.35);
          color: #fff;
          font-size: 0.8rem;
          cursor: default;
        }
        #video-overlay button {
          padding: 2px 10px;
          border-radius: 999px;
          background: rgba(255, 255, 255, 0.18);
          color: #fff;
          font-size: 1rem;
          line-height: 1.4;
        }
        #vol-level {
          min-width: 3em;
          text-align: center;
        }
        #remote-video {
          width: 100%;
          aspect-ratio: 16 / 9;
          background: #111;
          border-radius: 8px;
          overflow: hidden;
        }
        .controls {
          display: flex;
          gap: 8px;
          flex-wrap: wrap;
          margin-bottom: 8px;
        }
        button {
          padding: 8px 14px;
          border: none;
          border-radius: 6px;
          cursor: pointer;
          font-weight: 600;
          background: var(--primary-color, #03a9f4);
          color: var(--text-primary-color, #fff);
        }
        button.danger {
          background: #d32f2f;
        }
        button.door-open {
          background: var(--success-color, #2e7d32);
          color: #fff;
        }
        button.secondary {
          background: var(--secondary-background-color, #444);
          color: var(--primary-text-color, #fff);
        }
        #status {
          font-size: 0.8rem;
          color: var(--secondary-text-color, #999);
          min-height: 1.1em;
          margin-bottom: 10px;
        }
        .history-header {
          display: flex;
          justify-content: space-between;
          align-items: center;
          font-size: 0.85rem;
          font-weight: 600;
          margin-bottom: 6px;
        }
        #history-strip {
          display: flex;
          gap: 8px;
          overflow-x: auto;
          padding-bottom: 6px;
        }
        .thumb {
          min-width: 96px;
          width: 96px;
          background: var(--secondary-background-color, rgba(127,127,127,0.12));
          border-radius: 6px;
          overflow: hidden;
          cursor: pointer;
          flex-shrink: 0;
        }
        .thumb img {
          width: 96px;
          height: 96px;
          object-fit: cover;
          display: block;
        }
        .thumb-name {
          font-size: 0.72rem;
          font-weight: 600;
          padding: 3px 5px 0;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .thumb-time {
          font-size: 0.65rem;
          padding: 0 5px 4px;
          color: var(--secondary-text-color, #888);
        }
        #modal {
          display: none;
          position: fixed;
          inset: 0;
          background: rgba(0, 0, 0, 0.85);
          z-index: 999;
          align-items: center;
          justify-content: center;
          flex-direction: column;
          padding: 16px;
        }
        #modal img {
          max-width: 95vw;
          max-height: 80vh;
          border-radius: 8px;
        }
        #modal-caption {
          color: #fff;
          margin-top: 8px;
          font-size: 0.9rem;
        }
      </style>
      <ha-card>
        <div class="header">
          <div class="title">${fkEscapeHtml(this._config.title)}</div>
          <span id="ring-badge" class="badge">RINGING</span>
        </div>
        <div id="video-wrap">
          <div id="remote-video"></div>
          <img id="video-poster" alt="Last recognized face" />
          <div id="poster-caption"></div>
          <div id="play-prompt" role="button" tabindex="0">
            <span class="play-prompt-pill">Tap to Play with Sound</span>
          </div>
          <div id="video-overlay">
            <button id="vol-down" title="Volume down" aria-label="Volume down">&minus;</button>
            <span id="vol-level">100%</span>
            <button id="vol-up" title="Volume up" aria-label="Volume up">+</button>
            <button id="video-close" title="Close" aria-label="Close" style="display:none;">&times;</button>
          </div>
        </div>
        <div class="controls">
          <button id="btn-start">Watch Video</button>
          <button id="btn-mic" style="display:none;">Talk</button>
          <button id="btn-stop" class="danger" style="display:none;">Hang Up</button>
          ${this._config.lock_entity ? '<button id="btn-unlock">Unlock Door</button>' : ""}
        </div>
        <div id="status">${fkEscapeHtml(this._status)}</div>
        <div class="history-header">
          <span>Face ID History</span>
          <span id="history-count">0 faces</span>
        </div>
        <div id="history-strip"></div>
      </ha-card>
      <div id="modal">
        <img id="modal-img" alt="Face snapshot" />
        <div id="modal-caption"></div>
      </div>
    `;

    this.shadowRoot.getElementById("btn-start").addEventListener("click", () => this._startVideo());
    this.shadowRoot.getElementById("btn-stop").addEventListener("click", () => this._stopVideo());
    this.shadowRoot.getElementById("btn-mic").addEventListener("click", () => this._toggleMic());
    this.shadowRoot.getElementById("video-wrap").addEventListener("click", () => {
      if (this._inCall) this._setExpanded(!this._expanded);
    });
    this.shadowRoot.getElementById("play-prompt").addEventListener("click", (e) => {
      e?.stopPropagation?.();
      this._resumePlayback();
    });
    this.shadowRoot.getElementById("video-overlay").addEventListener("click", (e) => {
      e?.stopPropagation?.();
    });
    this.shadowRoot.getElementById("vol-down").addEventListener("click", () => this._changeVolume(-0.1));
    this.shadowRoot.getElementById("vol-up").addEventListener("click", () => this._changeVolume(0.1));
    this.shadowRoot.getElementById("video-close").addEventListener("click", () => this._setExpanded(false));
    const unlockBtn = this.shadowRoot.getElementById("btn-unlock");
    if (unlockBtn) {
      unlockBtn.addEventListener("click", () => this._unlockDoor());
    }
    this.shadowRoot.getElementById("modal").addEventListener("click", () => {
      this._previewUrl = null;
      this._renderModal();
    });

    this._renderHistory();
    this._updateBadges();
    this._updateLockButton();
    this._updateControls();
  }

  getCardSize() {
    return 6;
  }
}

if (!customElements.get(FK_CARD_TYPE)) {
  customElements.define(FK_CARD_TYPE, FirstKeeperIntercomCard);
}

// Register with the dashboard card picker (listed under custom cards).
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === FK_CARD_TYPE)) {
  window.customCards.push({
    type: FK_CARD_TYPE,
    name: "FirstKeeper Intercom",
    description:
      "Live video, talk, door unlock and Face ID history for a ThinMoo FirstKeeper panel.",
    preview: false,
  });
}
})();
