import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const cardPath = path.join(
  path.dirname(new URL(import.meta.url).pathname),
  "../custom_components/firstkeeper/frontend/firstkeeper-intercom-card.js"
);
const code = fs.readFileSync(cardPath, "utf8");

// Minimal DOM & CustomElement environment for testing the card class
class MockElement {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase();
    this.id = "";
    this.className = "";
    this.style = {};
    this.children = [];
    this.listeners = {};
    this._textContent = "";
    this._innerHTML = "";
    this.classList = {
      _set: new Set(),
      toggle: (cls, force) => {
        if (force === undefined) {
          if (this.classList._set.has(cls)) this.classList._set.delete(cls);
          else this.classList._set.add(cls);
        } else if (force) {
          this.classList._set.add(cls);
        } else {
          this.classList._set.delete(cls);
        }
      },
      contains: (cls) => this.classList._set.has(cls),
    };
  }
  set textContent(v) {
    this._textContent = String(v);
  }
  get textContent() {
    return this._textContent;
  }
  set innerHTML(v) {
    this._innerHTML = String(v);
    if (v === "") this.children = [];
  }
  get innerHTML() {
    return this._innerHTML;
  }
  appendChild(el) {
    this.children.push(el);
    return el;
  }
  addEventListener(type, fn) {
    this.listeners[type] = this.listeners[type] || [];
    this.listeners[type].push(fn);
  }
  click(evt = { stopPropagation() {} }) {
    for (const fn of this.listeners.click || []) fn(evt);
  }
}

class MockShadowRoot {
  constructor() {
    this._html = "";
    this._byId = new Map();
    this._haCard = new MockElement("ha-card");
  }
  set innerHTML(html) {
    this._html = html;
    this._byId.clear();
    const ids = [
      "ring-badge",
      "remote-video",
      "btn-start",
      "btn-mic",
      "btn-stop",
      "btn-unlock",
      "status",
      "history-count",
      "history-strip",
      "modal",
      "modal-img",
      "modal-caption",
      "video-wrap",
      "video-overlay",
      "play-prompt",
      "vol-down",
      "vol-up",
      "vol-level",
      "video-close",
      "video-poster",
      "poster-caption",
    ];
    for (const id of ids) {
      if (html.includes(`id="${id}"`)) {
        const el = new MockElement();
        el.id = id;
        this._byId.set(id, el);
      }
    }
  }
  get innerHTML() {
    return this._html;
  }
  getElementById(id) {
    return this._byId.get(id) || null;
  }
  querySelector(sel) {
    if (sel === "ha-card") return this._haCard;
    return null;
  }
}

class MockHTMLElement {
  attachShadow() {
    this.shadowRoot = new MockShadowRoot();
    return this.shadowRoot;
  }
}

const definedElements = new Map();
const trtcCalls = [];
let playBehavior = () => Promise.resolve();
const mockStream = {
  handlers: {},
  on(evt, fn) {
    this.handlers[evt] = fn;
  },
  setAudioVolume: (v) => trtcCalls.push(["setAudioVolume", v]),
  initialize: async () => trtcCalls.push("stream.initialize"),
  play: (container) => {
    trtcCalls.push(["stream.play", Boolean(container)]);
    return playBehavior();
  },
  resume: async () => {
    trtcCalls.push("stream.resume");
  },
  close: () => trtcCalls.push("stream.close"),
};
const mockClient = {
  handlers: {},
  on(evt, fn) {
    this.handlers[evt] = fn;
  },
  join: async (opts) => {
    trtcCalls.push(["client.join", opts.roomId]);
  },
  subscribe: async (s) => trtcCalls.push(["client.subscribe", Boolean(s)]),
  publish: async () => trtcCalls.push("client.publish"),
  unpublish: async () => trtcCalls.push("client.unpublish"),
  leave: async () => trtcCalls.push("client.leave"),
};

const sandbox = {
  HTMLElement: MockHTMLElement,
  customElements: {
    define: (name, cls) => definedElements.set(name, cls),
    get: (name) => definedElements.get(name),
  },
  document: {
    createElement: (tag) => new MockElement(tag),
    head: { appendChild: () => {} },
  },
  window: {
    TRTC: {
      createClient: (opts) => {
        trtcCalls.push(["createClient", opts.sdkAppId, opts.userId, opts.enableAutoPlayDialog]);
        return mockClient;
      },
      createStream: (opts) => {
        trtcCalls.push(["createStream", opts.audio, opts.video, opts.userId]);
        return mockStream;
      },
    },
  },
  console,
  Promise,
  Error,
  Number,
  String,
  Boolean,
  Date,
};

vm.runInNewContext(code, sandbox);

const CardClass = definedElements.get("firstkeeper-intercom-card");
assert.ok(CardClass, "firstkeeper-intercom-card must be defined");

// 1. setConfig validation
const card = new CardClass();
assert.throws(() => card.setConfig({}), /requires 'dev_sn'/);

card.setConfig({
  dev_sn: "SN123",
  title: "Lobby Intercom",
  lock_entity: "lock.lobby",
  ring_entity: "binary_sensor.lobby_ringing",
  face_sensor: "sensor.lobby_last_face",
});
assert.equal(card._config.trtc_sdk_url, "/local/vendor/trtc.js");
assert.equal(card.getCardSize(), 6);

// 1b. Idle card with no history shows static "Intercom" SVG poster instead of black square
const emptyCard = new CardClass();
emptyCard.setConfig({ dev_sn: "SN_EMPTY" });
emptyCard.hass = {
  states: {},
  callWS: async () => ({ history_days: 3, items: [] }),
};
await new Promise((r) => setTimeout(r, 10));
const emptyPoster = emptyCard.shadowRoot.getElementById("video-poster");
const emptyCaption = emptyCard.shadowRoot.getElementById("poster-caption");
assert.equal(emptyPoster.style.display, "block");
assert.ok(emptyPoster.src.startsWith("data:image/svg+xml"));
assert.ok(decodeURIComponent(emptyPoster.src).includes("Intercom"));
assert.equal(emptyCaption.style.display, "none");

// 2. hass setter loads history & updates ringing badge
const wsCalls = [];
const serviceCalls = [];
const mockHass = {
  states: {
    "lock.lobby": { state: "locked" },
    "binary_sensor.lobby_ringing": { state: "on" },
    "sensor.lobby_last_face": { attributes: { event_id: "face1" } },
  },
  callWS: async (msg) => {
    wsCalls.push(msg);
    if (msg.type === "firstkeeper/get_face_history") {
      return {
        history_days: 3,
        items: [
          {
            id: "face1",
            emp_name: "Alice",
            event_time: "2026-12-28T10:00:00+00:00",
            snapshot_url: "/api/firstkeeper/snapshot/face1.jpg?authSig=abc",
          },
        ],
      };
    }
    if (msg.type === "firstkeeper/enter_trtc_room") {
      return { sdkAppId: 1400, roomId: 42, userId: "1001", userSig: "sig" };
    }
    throw new Error(`Unexpected WS: ${msg.type}`);
  },
  callService: async (domain, service, data) => {
    serviceCalls.push([domain, service, data]);
  },
};

card.hass = mockHass;
await new Promise((r) => setTimeout(r, 10));

assert.equal(wsCalls[0].type, "firstkeeper/get_face_history");
assert.equal(card._history.length, 1);
assert.equal(card.shadowRoot.getElementById("history-count").textContent, "1 face (3d)");
assert.equal(card.shadowRoot.getElementById("history-strip").children.length, 1);
assert.equal(card.shadowRoot.querySelector("ha-card").classList.contains("ringing"), true);
assert.equal(card.shadowRoot.getElementById("ring-badge").style.display, "inline-block");

// Unlock button reflects momentary lock_entity state
const unlockBtn = card.shadowRoot.getElementById("btn-unlock");
assert.equal(unlockBtn.textContent, "Unlock Door");
assert.equal(unlockBtn.classList.contains("door-open"), false);

mockHass.states["lock.lobby"] = { state: "unlocked" };
card.hass = mockHass;
assert.equal(unlockBtn.textContent, "Door Open");
assert.equal(unlockBtn.classList.contains("door-open"), true);

mockHass.states["lock.lobby"] = { state: "locked" };
card.hass = mockHass;
assert.equal(unlockBtn.textContent, "Unlock Door");
assert.equal(unlockBtn.classList.contains("door-open"), false);

// The latest recognized face fills the video frame while no call is active
const poster = card.shadowRoot.getElementById("video-poster");
const posterCaption = card.shadowRoot.getElementById("poster-caption");
assert.equal(poster.style.display, "block");
assert.equal(poster.src, "/api/firstkeeper/snapshot/face1.jpg?authSig=abc");
assert.ok(posterCaption.textContent.startsWith("Alice"));
assert.equal(posterCaption.style.display, "block");

// 3. Thumbnail click opens modal
card.shadowRoot.getElementById("history-strip").children[0].click();
assert.equal(card.shadowRoot.getElementById("modal").style.display, "flex");
assert.ok(card.shadowRoot.getElementById("modal-caption").textContent.includes("Alice"));

// 4. Unlock button calls lock.unlock
await card._unlockDoor();
assert.equal(
  JSON.stringify(serviceCalls[0]),
  JSON.stringify(["lock", "unlock", { entity_id: "lock.lobby" }])
);

// 4b. Unlock button reports missing lock_entity without calling lock.unlock
const missingLockCard = new CardClass();
missingLockCard.setConfig({ dev_sn: "SN_MISSING", lock_entity: "lock.missing" });
let missingServiceCalls = 0;
missingLockCard.hass = {
  states: {},
  callWS: async () => ({ history_days: 3, items: [] }),
  callService: async () => {
    missingServiceCalls += 1;
  },
};
await new Promise((r) => setTimeout(r, 10));
await missingLockCard._unlockDoor();
assert.equal(missingServiceCalls, 0);
assert.equal(
  missingLockCard.shadowRoot.getElementById("status").textContent,
  "Lock entity not found: lock.missing"
);

// 5. Video call -> stream subscribe -> mic toggle -> hang up
await card._startVideo();
assert.equal(card._inCall, true);
assert.equal(card.shadowRoot.getElementById("btn-stop").style.display, "inline-flex");
assert.equal(
  trtcCalls.find((c) => Array.isArray(c) && c[0] === "createClient")[3],
  false
);
mockClient.handlers["stream-subscribed"]({ stream: mockStream });
await new Promise((r) => setTimeout(r, 10));
assert.equal(card.shadowRoot.getElementById("status").textContent, "Connected");
assert.equal(card.shadowRoot.getElementById("play-prompt").style.display, "none");

// The poster is hidden during a call
assert.equal(card.shadowRoot.getElementById("video-poster").style.display, "none");
assert.equal(card.shadowRoot.getElementById("poster-caption").style.display, "none");

// Volume overlay: visible in call, steps of 10%, clamped to 0..100%
const sr = card.shadowRoot;
assert.equal(sr.getElementById("video-overlay").style.display, "flex");
assert.equal(sr.getElementById("vol-level").textContent, "100%");
sr.getElementById("vol-up").click();
assert.equal(sr.getElementById("vol-level").textContent, "100%");
sr.getElementById("vol-down").click();
sr.getElementById("vol-down").click();
assert.equal(sr.getElementById("vol-level").textContent, "80%");
assert.deepEqual(JSON.stringify(trtcCalls.filter((c) => c[0] === "setAudioVolume").at(-1)), JSON.stringify(["setAudioVolume", 0.8]));

// Clicking the video expands it; clicking again or the close button collapses it
sr.getElementById("video-wrap").click();
assert.equal(sr.getElementById("video-wrap").classList.contains("expanded"), true);
assert.equal(sr.getElementById("video-close").style.display, "inline-flex");
sr.getElementById("video-close").click();
assert.equal(sr.getElementById("video-wrap").classList.contains("expanded"), false);
sr.getElementById("video-wrap").click();
assert.equal(sr.getElementById("video-wrap").classList.contains("expanded"), true);

await card._toggleMic();
assert.equal(card._micOn, true);
assert.equal(card.shadowRoot.getElementById("btn-mic").textContent, "Mute Mic");

await card._stopVideo();
assert.equal(card.shadowRoot.getElementById("video-wrap").classList.contains("expanded"), false);
assert.equal(card.shadowRoot.getElementById("video-overlay").style.display, "none");
assert.equal(card.shadowRoot.getElementById("play-prompt").style.display, "none");
card.shadowRoot.getElementById("video-wrap").click();
assert.equal(card.shadowRoot.getElementById("video-wrap").classList.contains("expanded"), false);
assert.equal(card._inCall, false);
assert.equal(card.shadowRoot.getElementById("video-poster").style.display, "block");
assert.equal(card._micOn, false);
assert.ok(trtcCalls.some((c) => Array.isArray(c) && c[0] === "client.join" && c[1] === 42));
assert.ok(trtcCalls.includes("client.leave"));

// 5b. Mobile WebView autoplay block (play rejection + async 0x4043 stream error)
playBehavior = () => Promise.reject(Object.assign(new Error("NotAllowedError"), { name: "NotAllowedError" }));
await card._startVideo();
mockClient.handlers["stream-subscribed"]({ stream: mockStream });
await new Promise((r) => setTimeout(r, 10));
assert.equal(sr.getElementById("play-prompt").style.display, "flex");
assert.equal(sr.getElementById("status").textContent, "Tap the video to play with sound");

const resumesBefore = trtcCalls.filter((c) => c === "stream.resume").length;
let stopped = false;
sr.getElementById("play-prompt").click({ stopPropagation: () => { stopped = true; } });
await new Promise((r) => setTimeout(r, 10));
assert.equal(stopped, true);
assert.equal(sr.getElementById("video-wrap").classList.contains("expanded"), false);
assert.equal(trtcCalls.filter((c) => c === "stream.resume").length, resumesBefore + 1);
assert.equal(sr.getElementById("play-prompt").style.display, "none");
assert.equal(sr.getElementById("status").textContent, "Connected");

// Async TRTC 0x4043 PLAY_NOT_ALLOWED stream error also surfaces the inline prompt
mockStream.handlers.error({ getCode: () => 0x4043 });
assert.equal(sr.getElementById("play-prompt").style.display, "flex");
sr.getElementById("play-prompt").click();
await new Promise((r) => setTimeout(r, 10));
assert.equal(trtcCalls.filter((c) => c === "stream.resume").length, resumesBefore + 2);
assert.equal(sr.getElementById("play-prompt").style.display, "none");

// Hanging up while prompt is visible clears it
mockStream.handlers.error({ code: "PLAY_NOT_ALLOWED" });
assert.equal(sr.getElementById("play-prompt").style.display, "flex");
await card._stopVideo();
assert.equal(sr.getElementById("play-prompt").style.display, "none");
playBehavior = () => Promise.resolve();

// The Talk button uses the theme primary colour, not the grey secondary style
assert.ok(card.shadowRoot.innerHTML.includes('<button id="btn-mic" style="display:none;">Talk</button>'));

// An expired snapshot link falls back to the static "Intercom" poster and reloads history at most once per minute
const wsBefore = wsCalls.length;
card.shadowRoot.getElementById("video-poster").onerror();
assert.equal(card.shadowRoot.getElementById("video-poster").onerror, null);
assert.equal(wsCalls.length, wsBefore + 1);
assert.equal(poster.style.display, "block");
assert.ok(poster.src.startsWith("data:image/svg+xml"));
assert.ok(decodeURIComponent(poster.src).includes("Intercom"));
assert.equal(posterCaption.style.display, "none");
await new Promise((r) => setTimeout(r, 10));

// Even if another snapshot URL fails within 60s, reload is rate-limited
card._history = [
  { id: "face2", emp_name: "Bob", event_time: "2026-12-28T10:05:00+00:00", snapshot_url: "/api/firstkeeper/snapshot/face2.jpg?authSig=def" },
];
card._updatePoster();
card.shadowRoot.getElementById("video-poster").onerror();
assert.equal(wsCalls.length, wsBefore + 1);
assert.ok(poster.src.startsWith("data:image/svg+xml"));

// 6. Card picker registration and stub config
assert.equal(sandbox.window.customCards.length, 1);
assert.equal(sandbox.window.customCards[0].type, "firstkeeper-intercom-card");
assert.equal(CardClass.getStubConfig().dev_sn, "YOUR_DEVICE_SN");

// 7. Title is HTML-escaped
const xssCard = new CardClass();
xssCard.setConfig({ dev_sn: "SN1", title: '<img src=x onerror="alert(1)">' });
assert.ok(!xssCard.shadowRoot.innerHTML.includes("<img src=x"));
assert.ok(xssCard.shadowRoot.innerHTML.includes("&lt;img src=x"));

// 8. The mic stream uses the signed TRTC user id
assert.ok(trtcCalls.some((c) => Array.isArray(c) && c[0] === "createStream" && c[3] === "1001"));

// 9. Loading the script twice does not throw or double-register
vm.runInNewContext(code, sandbox);
assert.equal(sandbox.window.customCards.length, 1);

console.log("ALL CARD TESTS PASSED");
