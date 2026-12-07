/* Steam-style Raw Gamepad API Tester & Click-to-Rebind Input Mapper */
(function () {
  const $ = (s, r = document) => r.querySelector(s);

  const BINDINGS = [
    { key: "confirm", label: "Confirm / Select (A)", desc: "Open card, confirm option, or hold on apps" },
    { key: "back", label: "Back / Cancel (B)", desc: "Close menus or step back (Hold 2.5s to exit Tester)" },
    { key: "grabAction", label: "Grab / Move Card (Y)", desc: "Hold to reorder cards on shelves" },
    { key: "dockShortcut", label: "Pin to Front (X)", desc: "Pin focused item to the start of the row" },
    { key: "prevTab", label: "Previous Filter Tab (LB)", desc: "Switch left across All / Games / Apps / Favorites" },
    { key: "nextTab", label: "Next Filter Tab (RB)", desc: "Switch right across All / Games / Apps / Favorites" },
    { key: "lt", label: "Left Trigger (LT)", desc: "Jump to leftmost card on main screen (or left-click in mouse mode)" },
    { key: "rt", label: "Right Trigger (RT)", desc: "Jump to rightmost card on main screen (or right-click in mouse mode)" },
    { key: "sortCards", label: "Sort Tab Cards (R3)", desc: "Cycle card order (Recent / A–Z / Date Added / Size) on non-Recent tabs" },
    { key: "select", label: "Select / Exit Hold", desc: "Hold for 2.5s to exit running app/game to Home" },
    { key: "settings", label: "Start (Settings)", desc: "Open or close Launcher Settings" },
    { key: "dpadUp", label: "D-Pad Up", desc: "Accepts Button OR Axis/Hat D-Pad input" },
    { key: "dpadDown", label: "D-Pad Down", desc: "Accepts Button OR Axis/Hat D-Pad input" },
    { key: "dpadLeft", label: "D-Pad Left", desc: "Accepts Button OR Axis/Hat D-Pad input" },
    { key: "dpadRight", label: "D-Pad Right", desc: "Accepts Button OR Axis/Hat D-Pad input" },
    { key: "guide", label: "Guide / Home Button", desc: "Side overlay trigger index" },
    { key: "backPaddleLeft", label: "Left Back Paddle (L4)", desc: "Left rear grip / Hold for mouse cursor mode" },
    { key: "backPaddleRight", label: "Right Back Paddle (R4)", desc: "Right rear grip / Hold for mouse cursor mode" },
  ];

  const PRESETS = [
    {
      id: "standard",
      label: "Standard (SDL / XInput)",
      patch: { confirm: 0, back: 1, dockShortcut: 2, grabAction: 3, prevTab: 4, nextTab: 5, lt: 6, rt: 7, select: 8, settings: 9, sortCards: 11, dpadUp: 12, dpadDown: 13, dpadLeft: 14, dpadRight: 15, guide: 16, backPaddleLeft: 17, backPaddleRight: 18 },
      customized: false,
    },
    {
      id: "linux-raw-xbox",
      label: "Linux Raw Xbox (B6/B7 + Axes 6/7)",
      patch: {
        confirm: 0, back: 1, dockShortcut: 2, grabAction: 3, prevTab: 4, nextTab: 5,
        select: 6, settings: 7, guide: 8, sortCards: 10, lt: "axis:2:+1", rt: "axis:5:+1",
        dpadUp: "axis:7:-1", dpadDown: "axis:7:+1", dpadLeft: "axis:6:-1", dpadRight: "axis:6:+1", backPaddleLeft: 17, backPaddleRight: 18,
      },
      customized: true,
    },
    {
      id: "hid-generic",
      label: "HID Generic (B6/7 LB/RB, B10/11)",
      patch: { confirm: 0, back: 1, dockShortcut: 3, grabAction: 4, prevTab: 6, nextTab: 7, lt: 8, rt: 9, select: 10, settings: 11, sortCards: 11, guide: 12, dpadUp: 13, dpadDown: 14, dpadLeft: 15, dpadRight: 16, backPaddleLeft: 17, backPaddleRight: 18 },
      customized: true,
    },
  ];

  let ctx = null;
  let openState = false;
  let testMode = false; // OFF by default so menu navigation & click-to-rebind work cleanly
  let listeningKey = null;
  let rafId = null;
  let listenArmedAt = 0;
  let lastBoundAt = 0;
  let activePadIdx = 0;
  let focusKey = "ct-testmode";
  let prevSignalsSnapshot = new Map(); // padIdx -> { buttons: Set<number>, hats: Set<string>, activeAxes: Set<string> }
  let kbDpad = { up: false, down: false, left: false, right: false };
  let kbListenerBound = false;
  let domCache = null;

  function isOpen() {
    return openState;
  }

  function isTestMode() {
    return openState && testMode;
  }

  function justBoundRecently() {
    return performance.now() - lastBoundAt < 320;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function isBtnPressed(b) {
    return Boolean(b && (b.pressed || (typeof b.value === "number" && b.value > 0.5)));
  }

  function decodeHatAxes9(hat) {
    const out = [];
    if (typeof hat !== "number" || !Number.isFinite(hat)) return out;
    if (Math.abs(hat) > 1.05 || Math.abs(hat) <= 0.02) return out;
    const near = (target) => Math.abs(hat - target) <= 0.16;
    if (near(-1.0) || near(-0.714) || near(1.0)) out.push("up");
    if (near(-0.714) || near(-0.428) || near(-0.142)) out.push("right");
    if (near(-0.142) || near(0.142) || near(0.428)) out.push("down");
    if (near(0.428) || near(0.714) || near(1.0)) out.push("left");
    return out;
  }

  function onTesterKeyChange(pressed, e) {
    if (!openState) return;
    let dir = null;
    if (e.key === "ArrowUp") dir = "up";
    else if (e.key === "ArrowDown") dir = "down";
    else if (e.key === "ArrowLeft") dir = "left";
    else if (e.key === "ArrowRight") dir = "right";
    if (!dir) return;
    if (kbDpad[dir] !== pressed) {
      kbDpad[dir] = pressed;
    }
    if (testMode) e.preventDefault();
  }

  const onTesterKeyDown = (e) => onTesterKeyChange(true, e);
  const onTesterKeyUp = (e) => onTesterKeyChange(false, e);

  function setKbListeners(attach) {
    if (attach && !kbListenerBound) {
      window.addEventListener("keydown", onTesterKeyDown, true);
      window.addEventListener("keyup", onTesterKeyUp, true);
      kbListenerBound = true;
    } else if (!attach && kbListenerBound) {
      window.removeEventListener("keydown", onTesterKeyDown, true);
      window.removeEventListener("keyup", onTesterKeyUp, true);
      kbListenerBound = false;
      kbDpad = { up: false, down: false, left: false, right: false };
    }
  }

  function isBindingSpecActive(pad, spec) {
    if (!pad || spec === undefined || spec === null) return false;
    if (typeof spec === "number") {
      return isBtnPressed(pad.buttons[spec]);
    }
    if (typeof spec === "string") {
      const am = spec.match(/^axis:(\d+):(\+1|-1)$/);
      if (am) {
        const ax = Number(am[1]);
        const sign = am[2] === "+1" ? 1 : -1;
        const val = pad.axes[ax];
        return typeof val === "number" && Number.isFinite(val) && (sign > 0 ? val > 0.52 : val < -0.52);
      }
      const hm = spec.match(/^hat:(\d+):(up|down|left|right)$/);
      if (hm) {
        const ax = Number(hm[1]);
        const dir = hm[2];
        if (ax === 8 || ax === 9) return decodeHatAxes9(pad.axes[ax]).includes(dir);
      }
    }
    return false;
  }

  function formatBindingSpec(spec) {
    if (typeof spec === "number") return "Button " + spec;
    if (typeof spec === "string") {
      const am = spec.match(/^axis:(\d+):(\+1|-1)$/);
      if (am) return `Axis ${am[1]} (${am[2] === "+1" ? "+" : "-"})`;
      const hm = spec.match(/^hat:(\d+):(up|down|left|right)$/);
      if (hm) return `Axis ${hm[1]} Hat (${hm[2].toUpperCase()})`;
    }
    return "—";
  }

  function extractActiveDpadSignals(pad, gmap) {
    const state = { up: false, down: false, left: false, right: false };
    if (!pad) return state;

    const checks = [
      ["up", gmap && gmap.dpadUp !== undefined ? gmap.dpadUp : 12],
      ["down", gmap && gmap.dpadDown !== undefined ? gmap.dpadDown : 13],
      ["left", gmap && gmap.dpadLeft !== undefined ? gmap.dpadLeft : 14],
      ["right", gmap && gmap.dpadRight !== undefined ? gmap.dpadRight : 15],
    ];
    checks.forEach(([dir, spec]) => {
      if (isBindingSpecActive(pad, spec)) state[dir] = true;
    });

    // Standard buttons 12..15
    [[12, "up"], [13, "down"], [14, "left"], [15, "right"]].forEach(([idx, dir]) => {
      if (!state[dir] && isBtnPressed(pad.buttons[idx])) state[dir] = true;
    });

    // Hat switch on axes[9] (or axes[8] on 9-axis controllers)
    if (pad.axes.length >= 10) {
      for (const dir of decodeHatAxes9(pad.axes[9])) state[dir] = true;
    } else if (pad.axes.length === 9) {
      for (const dir of decodeHatAxes9(pad.axes[8])) state[dir] = true;
    }

    // Raw Linux D-Pad axes[6] / axes[7]
    if (pad.axes.length >= 8) {
      const ax6 = pad.axes[6];
      const ax7 = pad.axes[7];
      if (typeof ax6 === "number") {
        if (ax6 < -0.48) state.left = true;
        else if (ax6 > 0.48) state.right = true;
      }
      if (typeof ax7 === "number") {
        if (ax7 < -0.48) state.up = true;
        else if (ax7 > 0.48) state.down = true;
      }
    } else if (pad.axes.length >= 6) {
      // Some HID raw controllers report D-Pad on axes[4]/axes[5]
      const ax4 = pad.axes[4];
      const ax5 = pad.axes[5];
      if (typeof ax4 === "number") {
        if (ax4 < -0.52) state.left = true;
        else if (ax4 > 0.52) state.right = true;
      }
      if (typeof ax5 === "number") {
        if (ax5 < -0.52) state.up = true;
        else if (ax5 > 0.52) state.down = true;
      }
    }

    return state;
  }

  function extractMergedDpadSignals(pads, gmap) {
    const out = { up: false, down: false, left: false, right: false };
    pads.forEach((p) => {
      const s = extractActiveDpadSignals(p, gmap);
      if (s.up) out.up = true;
      if (s.down) out.down = true;
      if (s.left) out.left = true;
      if (s.right) out.right = true;
    });
    if (testMode) {
      if (kbDpad.up) out.up = true;
      if (kbDpad.down) out.down = true;
      if (kbDpad.left) out.left = true;
      if (kbDpad.right) out.right = true;
    }
    return out;
  }

  function getConnectedPads() {
    const raw = navigator.getGamepads ? navigator.getGamepads() : [];
    const list = [];
    for (let i = 0; i < raw.length; i++) {
      if (raw[i]) list.push(raw[i]);
    }
    return list;
  }

  function padHasAnyActivity(p) {
    if (!p) return false;
    if (p.buttons.some((b) => isBtnPressed(b))) return true;
    if (p.axes.length >= 10 && decodeHatAxes9(p.axes[9]).length > 0) return true;
    if (p.axes.length === 9 && decodeHatAxes9(p.axes[8]).length > 0) return true;
    if (p.axes.length >= 8 && (Math.abs(p.axes[6] || 0) > 0.48 || Math.abs(p.axes[7] || 0) > 0.48)) return true;
    if (p.axes.length >= 6 && p.axes.length < 8 && (Math.abs(p.axes[4] || 0) > 0.52 || Math.abs(p.axes[5] || 0) > 0.52)) return true;
    for (let i = 0; i < Math.min(4, p.axes.length); i++) {
      if (Math.abs(p.axes[i] || 0) > 0.48) return true;
    }
    return false;
  }

  function pickDisplayPad(pads) {
    if (!pads.length) return null;
    for (let i = 0; i < pads.length; i++) {
      if (padHasAnyActivity(pads[i])) {
        activePadIdx = i;
        return pads[i];
      }
    }
    if (activePadIdx >= pads.length) activePadIdx = 0;
    return pads[activePadIdx] || pads[0];
  }

  function snapshotSignalsByPad(pads) {
    const map = new Map();
    pads.forEach((p, idx) => {
      const buttons = new Set();
      p.buttons.forEach((b, bIdx) => {
        if (isBtnPressed(b)) buttons.add(bIdx);
      });
      const hats = new Set();
      if (p.axes.length >= 10) {
        decodeHatAxes9(p.axes[9]).forEach((dir) => hats.add("hat:9:" + dir));
      }
      if (p.axes.length === 9) {
        decodeHatAxes9(p.axes[8]).forEach((dir) => hats.add("hat:8:" + dir));
      }
      const activeAxes = new Set();
      const axes = Array.from(p.axes || [], (v) => (typeof v === "number" && Number.isFinite(v) ? v : 0));
      for (let i = 2; i < axes.length; i++) {
        const val = axes[i];
        const thr = (i === 6 || i === 7 || i === 4 || i === 5) ? 0.54 : 0.62;
        if (val >= thr) activeAxes.add(`axis:${i}:+1`);
        else if (val <= -thr) activeAxes.add(`axis:${i}:-1`);
      }
      map.set(idx, { buttons, hats, activeAxes, axes });
    });
    return map;
  }

  function armListening(key) {
    listeningKey = key;
    listenArmedAt = performance.now();
    prevSignalsSnapshot = snapshotSignalsByPad(getConnectedPads());
    render();
  }

  function cancelListening() {
    listeningKey = null;
    render();
  }

  function applyBinding(key, spec) {
    if (!ctx) return;
    const ui = ctx.getUi();
    if (!ui.gamepad || typeof ui.gamepad !== "object") {
      ui.gamepad = window.LauncherState.defaultUiConfig().gamepad;
    }
    if (!ui.gamepad.map || typeof ui.gamepad.map !== "object") {
      ui.gamepad.map = {};
    }
    ui.gamepad.map[key] = spec;
    ui.gamepad.customized = true;
    listeningKey = null;
    lastBoundAt = performance.now();
    focusKey = "bind-" + key;
    const pretty = formatBindingSpec(spec);
    if (typeof ctx.onSave === "function") ctx.onSave();
    if (window.toast) window.toast("Bound " + key + " → " + pretty);
    render();
  }

  function applyPreset(presetId) {
    if (!ctx) return;
    const preset = PRESETS.find((p) => p.id === presetId) || PRESETS[0];
    const ui = ctx.getUi();
    if (!ui.gamepad || typeof ui.gamepad !== "object") {
      ui.gamepad = window.LauncherState.defaultUiConfig().gamepad;
    }
    ui.gamepad.map = Object.assign({}, preset.patch);
    ui.gamepad.customized = preset.customized;
    listeningKey = null;
    if (typeof ctx.onSave === "function") ctx.onSave();
    if (window.toast) window.toast("Applied preset: " + preset.label);
    render();
  }

  function resetDefaults() {
    if (!ctx) return;
    const def = window.LauncherState.defaultUiConfig().gamepad;
    const ui = ctx.getUi();
    ui.gamepad = JSON.parse(JSON.stringify(def));
    listeningKey = null;
    if (typeof ctx.onSave === "function") ctx.onSave();
    if (window.toast) window.toast("Controller mapping reset to defaults");
    render();
  }

  function getFocusableTargets() {
    const sheet = $("#ct-sheet");
    if (!sheet) return [];
    return [...sheet.querySelectorAll("[data-ct-focus]")];
  }

  function ensureScrollVisible(el) {
    if (!el) return;
    const container = el.closest(".ct-pane");
    if (!container) return;
    const cr = container.getBoundingClientRect();
    const er = el.getBoundingClientRect();
    if (er.top < cr.top + 8 || er.bottom > cr.bottom - 8) {
      el.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "auto" });
    }
  }

  function applyFocusRing() {
    const list = getFocusableTargets();
    if (!list.length) return;
    let idx = list.findIndex((el) => el.dataset.ctFocus === focusKey);
    if (idx < 0) idx = 0;
    focusKey = list[idx].dataset.ctFocus;
    list.forEach((el, i) => {
      const on = i === idx && !testMode;
      el.classList.toggle("ct-keyfocus", on);
      if (on) ensureScrollVisible(el);
    });
  }

  function findNeighborKey(direction) {
    const list = getFocusableTargets();
    if (!list.length) return focusKey;
    const curIdx = Math.max(0, list.findIndex((el) => el.dataset.ctFocus === focusKey));
    const cur = list[curIdx].getBoundingClientRect();
    const cx = cur.left + cur.width / 2;
    const cy = cur.top + cur.height / 2;

    let bestIdx = -1;
    let bestScore = Infinity;

    list.forEach((el, i) => {
      if (i === curIdx) return;
      const r = el.getBoundingClientRect();
      if (r.width <= 0 && r.height <= 0) return;
      const rx = r.left + r.width / 2;
      const ry = r.top + r.height / 2;

      if (direction === "left" && rx >= cx - 6) return;
      if (direction === "right" && rx <= cx + 6) return;
      if (direction === "up" && ry >= cy - 6) return;
      if (direction === "down" && ry <= cy + 6) return;

      const dx = Math.abs(rx - cx);
      const dy = Math.abs(ry - cy);
      const score = (direction === "left" || direction === "right")
        ? dx + dy * 2.2
        : dy + dx * 0.45;
      if (score < bestScore) {
        bestScore = score;
        bestIdx = i;
      }
    });

    if (bestIdx >= 0) return list[bestIdx].dataset.ctFocus;
    return focusKey;
  }

  function handleAction(a) {
    if (!openState) return false;
    if (listeningKey) {
      if (a === "back") cancelListening();
      return true;
    }
    if (testMode) {
      return true;
    }

    if (a === "up" || a === "down" || a === "left" || a === "right") {
      const next = findNeighborKey(a);
      if (next !== focusKey) {
        focusKey = next;
        applyFocusRing();
      }
      return true;
    }
    if (a === "confirm") {
      const target = getFocusableTargets().find((el) => el.dataset.ctFocus === focusKey);
      if (target) target.click();
      return true;
    }
    if (a === "back") {
      if (window.toast) window.toast("Hold B for 2.0s (or select Close) to exit Tester");
      return true;
    }
    return false;
  }

  function updateBHoldProgress(pct, remainingSec, active) {
    const hud = (domCache && domCache.hud) || $("#ct-b-hold-hud");
    const fill = (domCache && domCache.holdFill) || $("#ct-b-hold-fill");
    const txt = (domCache && domCache.holdTxt) || $("#ct-b-hold-txt");
    if (!hud) return;
    hud.classList.toggle("active", Boolean(active));
    if (fill) fill.style.width = `${Math.max(0, Math.min(100, pct * 100)).toFixed(1)}%`;
    if (txt) {
      txt.textContent = active
        ? `Hold B to Exit (${remainingSec.toFixed(1)}s)`
        : "Hold B for 2.0s to exit Tester";
    }
  }

  function render() {
    const modal = $("#ct-modal");
    const sheet = $("#ct-sheet");
    if (!modal || !sheet || !openState || !ctx) return;
    const ui = ctx.getUi();
    const map = (ui.gamepad && ui.gamepad.map) || {};

    const pads = getConnectedPads();
    const activePad = pickDisplayPad(pads);
    const dpadState = extractMergedDpadSignals(pads, map);

    const btnCount = activePad ? activePad.buttons.length : 18;
    const buttonsHtml = Array.from({ length: btnCount }, (_, i) => {
      const b = activePad && activePad.buttons[i];
      const pressed = isBtnPressed(b);
      const val = b ? b.value.toFixed(2) : "0.00";
      return `
        <div class="ct-btn-cell ${pressed ? "pressed" : ""}" data-ct-btn="${i}">
          <span class="ct-btn-idx tabular">B${i}</span>
          <span class="ct-btn-val tabular">${val}</span>
        </div>
      `;
    }).join("");

    const axisCount = activePad ? Math.max(4, activePad.axes.length) : 4;
    const axesHtml = Array.from({ length: axisCount }, (_, i) => {
      const val = activePad && typeof activePad.axes[i] === "number" ? activePad.axes[i] : 0;
      const clamped = Math.max(-1, Math.min(1, val));
      const pct = ((clamped + 1) / 2) * 100;
      return `
        <div class="ct-axis-row" data-ct-axis="${i}">
          <span class="ct-axis-lbl tabular">Axis ${i}</span>
          <div class="ct-axis-track">
            <div class="ct-axis-center"></div>
            <div class="ct-axis-pip" style="left:${pct.toFixed(1)}%"></div>
          </div>
          <span class="ct-axis-val tabular">${val.toFixed(2)}</span>
        </div>
      `;
    }).join("");

    const lx = activePad && typeof activePad.axes[0] === "number" ? activePad.axes[0] : 0;
    const ly = activePad && typeof activePad.axes[1] === "number" ? activePad.axes[1] : 0;
    const rx = activePad && typeof activePad.axes[2] === "number" ? activePad.axes[2] : 0;
    const ry = activePad && typeof activePad.axes[3] === "number" ? activePad.axes[3] : 0;

    const mapHtml = BINDINGS.map((b) => {
      const spec = map[b.key];
      const isListening = listeningKey === b.key;
      return `
        <button type="button" class="ct-map-row ${isListening ? "listening" : ""}" data-ct-bind="${b.key}" data-ct-focus="bind-${b.key}">
          <div class="ct-map-info">
            <span class="ct-map-name">${escapeHtml(b.label)}</span>
            <span class="ct-map-desc">${escapeHtml(b.desc)}</span>
          </div>
          <span class="ct-map-val tabular">${isListening ? "Press input…" : escapeHtml(formatBindingSpec(spec))}</span>
        </button>
      `;
    }).join("");

    const dpadActiveDirs = ["up", "down", "left", "right"].filter((d) => dpadState[d]).map((d) => d.toUpperCase());

    sheet.innerHTML = `
      <header class="ct-head">
        <div>
          <h2>Controller Tester &amp; Input Mapper</h2>
          <p class="ct-sub">${activePad
            ? `${escapeHtml(activePad.id)} · ${escapeHtml(activePad.mapping || "raw evdev/hid")} mapping · ${activePad.buttons.length} buttons, ${activePad.axes.length} axes`
            : "No controller signal detected yet — press any button or D-Pad on your controller"}</p>
        </div>
        <div class="ct-head-actions">
          <button type="button" id="ct-testmode-btn" class="ed-mini ${testMode ? "primary" : ""}" data-ct-focus="ct-testmode">
            ${testMode ? "Test Mode: ON (Blocking Nav)" : "Test Mode: OFF (Navigate)"}
          </button>
          <button type="button" id="ct-preset-xbox-btn" class="ed-mini" data-ct-focus="ct-preset-xbox" title="Use Linux Raw Xbox evdev indices (B6=Select, B7=Start, Axes 6/7 D-Pad)">Linux Raw Xbox</button>
          <button type="button" id="ct-reset-btn" class="ed-mini" data-ct-focus="ct-reset">Reset Defaults</button>
          <button type="button" id="ct-close-btn" class="ed-mini" data-ct-focus="ct-close">Close</button>
        </div>
      </header>

      <div id="ct-b-hold-hud" class="ct-b-hold-hud">
        <span id="ct-b-hold-txt">Hold B for 2.0s to exit Tester</span>
        <div class="ct-b-hold-track"><div id="ct-b-hold-fill" class="ct-b-hold-fill"></div></div>
      </div>

      <div class="ct-body">
        <section class="ct-pane ct-live-pane" aria-label="Live controller state">
          <div class="ct-pane-title">Live Hardware Signals ${testMode ? "· TEST CAPTURE ACTIVE" : "· NAVIGATION ENABLED"}</div>
          <div class="ct-sticks">
            <div class="ct-stick-box">
              <div class="ct-stick-pad">
                <div class="ct-stick-cross"></div>
                <div id="ct-dot-l" class="ct-stick-dot" style="transform:translate(${(lx * 34).toFixed(1)}px, ${(ly * 34).toFixed(1)}px)"></div>
              </div>
              <span class="ct-stick-cap tabular">Left Stick (<span id="ct-xy-l">${lx.toFixed(2)}, ${ly.toFixed(2)}</span>)</span>
            </div>
            <div class="ct-stick-box">
              <div id="ct-dpad-pad" class="ct-dpad-pad" aria-label="D-Pad live indicator">
                <div id="ct-dp-up" class="ct-dpad-dir up ${dpadState.up ? "pressed" : ""}">▲</div>
                <div id="ct-dp-left" class="ct-dpad-dir left ${dpadState.left ? "pressed" : ""}">◀</div>
                <div class="ct-dpad-dir center">+</div>
                <div id="ct-dp-right" class="ct-dpad-dir right ${dpadState.right ? "pressed" : ""}">▶</div>
                <div id="ct-dp-down" class="ct-dpad-dir down ${dpadState.down ? "pressed" : ""}">▼</div>
              </div>
              <span class="ct-stick-cap tabular">D-Pad (<span id="ct-dpad-state">${dpadActiveDirs.length ? dpadActiveDirs.join("+") : "Idle"}</span>)</span>
            </div>
            <div class="ct-stick-box">
              <div class="ct-stick-pad">
                <div class="ct-stick-cross"></div>
                <div id="ct-dot-r" class="ct-stick-dot" style="transform:translate(${(rx * 34).toFixed(1)}px, ${(ry * 34).toFixed(1)}px)"></div>
              </div>
              <span class="ct-stick-cap tabular">Right Stick (<span id="ct-xy-r">${rx.toFixed(2)}, ${ry.toFixed(2)}</span>)</span>
            </div>
          </div>

          <div class="ct-sub-heading">Raw Button Indices (0 – ${btnCount - 1})</div>
          <div id="ct-btn-grid" class="ct-btn-grid">${buttonsHtml}</div>

          <div class="ct-sub-heading">Raw Analog Axes &amp; Hat Switches</div>
          <div id="ct-axes-list" class="ct-axes-list">${axesHtml}</div>
        </section>

        <section class="ct-pane ct-map-pane" aria-label="Input remapping">
          <div class="ct-pane-title">Click-to-Rebind Actions</div>
          <p class="ct-map-note">${listeningKey
            ? "Listening for next button, D-Pad direction, or hat/trigger axis… Press any control (Esc to cancel)."
            : (testMode
              ? "Test Mode is ON: menu navigation is paused so all controller inputs act as test signals. Click Test Mode OFF or hold B (2.0s) to return."
              : "Navigate with controller/arrows and press A or click any action to rebind (buttons or D-Pad axes). Turn Test Mode ON above to test B/D-Pad freely.")}</p>
          <div class="ct-map-list">${mapHtml}</div>
        </section>
      </div>
    `;

    domCache = {
      btnGrid: $("#ct-btn-grid"),
      btnCells: [...sheet.querySelectorAll("[data-ct-btn]")].map((cell) => ({
        cell,
        valEl: cell.querySelector(".ct-btn-val"),
      })),
      axisRows: [...sheet.querySelectorAll("[data-ct-axis]")].map((row) => ({
        row,
        pip: row.querySelector(".ct-axis-pip"),
        valEl: row.querySelector(".ct-axis-val"),
      })),
      hud: $("#ct-b-hold-hud"),
      holdFill: $("#ct-b-hold-fill"),
      holdTxt: $("#ct-b-hold-txt"),
      dotL: $("#ct-dot-l"),
      dotR: $("#ct-dot-r"),
      xyL: $("#ct-xy-l"),
      xyR: $("#ct-xy-r"),
      dpUp: $("#ct-dp-up"),
      dpDown: $("#ct-dp-down"),
      dpLeft: $("#ct-dp-left"),
      dpRight: $("#ct-dp-right"),
      dpState: $("#ct-dpad-state"),
    };

    $("#ct-testmode-btn").onclick = () => {
      testMode = !testMode;
      focusKey = "ct-testmode";
      render();
    };
    $("#ct-preset-xbox-btn").onclick = () => applyPreset("linux-raw-xbox");
    $("#ct-close-btn").onclick = () => close();
    $("#ct-reset-btn").onclick = () => resetDefaults();
    sheet.querySelectorAll("[data-ct-bind]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const k = btn.dataset.ctBind;
        focusKey = "bind-" + k;
        if (listeningKey === k) cancelListening();
        else armListening(k);
      });
    });

    applyFocusRing();
  }

  function detectNewBindingFromSnapshots(prevMap, curMap, pads) {
    for (const [pIdx, cur] of curMap.entries()) {
      const prev = prevMap.get(pIdx) || { buttons: new Set(), hats: new Set(), activeAxes: new Set(), axes: [] };

      // 1. Check newly pressed physical buttons (including D-Pad B12-B15 & analog triggers reporting as buttons)
      for (const btnIdx of cur.buttons) {
        if (!prev.buttons.has(btnIdx)) return btnIdx;
      }

      // 2. Check Axis 8 / Axis 9 hat switch transitions
      for (const hatSpec of cur.hats) {
        if (!prev.hats.has(hatSpec)) return hatSpec;
      }

      // 3. Check raw D-Pad axes (Axes 6/7 & 4/5 first, then remaining non-stick axes + Axis 2/5 triggers)
      const priorityAxes = [];
      for (const idx of [6, 7, 4, 5]) {
        if (idx < cur.axes.length) priorityAxes.push(idx);
      }
      for (let i = 8; i < cur.axes.length; i++) {
        if (i !== 9) priorityAxes.push(i);
      }
      if (cur.axes.length > 2) priorityAxes.push(2);

      for (const idx of priorityAxes) {
        for (const sign of ["+1", "-1"]) {
          const sig = `axis:${idx}:${sign}`;
          if (cur.activeAxes.has(sig) && !prev.activeAxes.has(sig)) {
            return sig;
          }
        }
      }
    }
    return null;
  }

  function updateLiveDom() {
    if (!openState) return;
    const pads = getConnectedPads();
    const activePad = pickDisplayPad(pads);
    const ui = ctx ? ctx.getUi() : null;
    const gmap = (ui && ui.gamepad && ui.gamepad.map) || {};

    if (activePad) {
      if (!domCache || !domCache.btnGrid || domCache.btnCells.length !== activePad.buttons.length || domCache.axisRows.length !== Math.max(4, activePad.axes.length)) {
        render();
      } else {
        activePad.buttons.forEach((b, i) => {
          const entry = domCache.btnCells[i];
          const pressed = isBtnPressed(b);
          if (entry) {
            entry.cell.classList.toggle("pressed", pressed);
            if (entry.valEl) entry.valEl.textContent = (b ? b.value : 0).toFixed(2);
          }
        });

        activePad.axes.forEach((val, i) => {
          const entry = domCache.axisRows[i];
          if (!entry) return;
          const clamped = Math.max(-1, Math.min(1, val));
          const pct = ((clamped + 1) / 2) * 100;
          if (entry.pip) entry.pip.style.left = pct.toFixed(1) + "%";
          if (entry.valEl) entry.valEl.textContent = val.toFixed(2);
        });

        const lx = typeof activePad.axes[0] === "number" ? activePad.axes[0] : 0;
        const ly = typeof activePad.axes[1] === "number" ? activePad.axes[1] : 0;
        const rx = typeof activePad.axes[2] === "number" ? activePad.axes[2] : 0;
        const ry = typeof activePad.axes[3] === "number" ? activePad.axes[3] : 0;
        if (domCache.dotL) domCache.dotL.style.transform = `translate(${(lx * 34).toFixed(1)}px, ${(ly * 34).toFixed(1)}px)`;
        if (domCache.dotR) domCache.dotR.style.transform = `translate(${(rx * 34).toFixed(1)}px, ${(ry * 34).toFixed(1)}px)`;
        if (domCache.xyL) domCache.xyL.textContent = `${lx.toFixed(2)}, ${ly.toFixed(2)}`;
        if (domCache.xyR) domCache.xyR.textContent = `${rx.toFixed(2)}, ${ry.toFixed(2)}`;
      }
    }

    if (domCache) {
      const dpad = extractMergedDpadSignals(pads, gmap);
      if (domCache.dpUp) domCache.dpUp.classList.toggle("pressed", dpad.up);
      if (domCache.dpDown) domCache.dpDown.classList.toggle("pressed", dpad.down);
      if (domCache.dpLeft) domCache.dpLeft.classList.toggle("pressed", dpad.left);
      if (domCache.dpRight) domCache.dpRight.classList.toggle("pressed", dpad.right);
      if (domCache.dpState) {
        const dirs = ["up", "down", "left", "right"].filter((d) => dpad[d]).map((d) => d.toUpperCase());
        domCache.dpState.textContent = dirs.length ? dirs.join("+") : "Idle";
      }
    }

    if (listeningKey && performance.now() - listenArmedAt > 140) {
      const currentMap = snapshotSignalsByPad(pads);
      const detected = detectNewBindingFromSnapshots(prevSignalsSnapshot, currentMap, pads);
      prevSignalsSnapshot = currentMap;
      if (detected !== null) {
        applyBinding(listeningKey, detected);
      }
    }

    rafId = requestAnimationFrame(updateLiveDom);
  }

  function open(appCtx) {
    ctx = appCtx;
    openState = true;
    testMode = false; // Default OFF so user can navigate & select actions cleanly
    listeningKey = null;
    focusKey = "ct-testmode";
    domCache = null;
    setKbListeners(true);
    const modal = $("#ct-modal");
    if (modal) modal.classList.remove("hidden");
    render();
    cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(updateLiveDom);
  }

  function close() {
    if (!openState) return;
    openState = false;
    testMode = false;
    listeningKey = null;
    domCache = null;
    setKbListeners(false);
    cancelAnimationFrame(rafId);
    rafId = null;
    const modal = $("#ct-modal");
    if (modal) modal.classList.add("hidden");
    if (ctx && typeof ctx.onClose === "function") ctx.onClose();
  }

  window.ControllerTester = {
    isOpen,
    isTestMode,
    justBoundRecently,
    open,
    close,
    handleAction,
    updateBHoldProgress,
    cancelListening,
    isListening: () => Boolean(listeningKey),
  };
})();
