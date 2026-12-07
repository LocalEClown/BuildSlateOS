"""Deterministic OS-level controller FocusManager for BuildSlateOS Phase 2.1.

Pure-Python state machine with zero Qt/GUI dependencies so it is 100% unit-testable.
Phase 2.1 behavior matches v0.5.8 (`couch-launcher/js/app.js`) timing & button map:
- Exact v0.5.8 nav timings: initial repeat 320ms, interval 92ms, discrete D-pad
  release grace 38ms (immediately cancelled when opposite direction is pressed).
- Exact v0.5.8 button map: A = details sheet, B = back/close/cancel, X = dock pin,
  Y = hold-to-grab/move card (plus Select+Y = Diagnostics), LB/RB = tabs,
  LT/RT = one-shot jump first/last card, R3 = cycle tab sort, Start = Settings.
- Supports 8BitDo / Nintendo face layout swap (`A<->B`, `X<->Y`) + custom per-button remap.
- Supports Guide (`BTN_MODE`) & Steam Virtual Gamepad Guide bypass + `"Guide pressed"` toast
  + Home Quick Guide overlay stub.
- Remappable Guide chord + configurable & disableable fallback chord (default Select+Start).
- Configurable Hold-Select clean quit duration (default 2.5s, matching v0.5.x).
- `clear_held_inputs()` + stuck-input watchdog reconciling against live hardware state.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

FALLBACK_CHORD: Tuple[str, ...] = ("select", "start")

FALLBACK_CHORD_PRESETS: List[Dict[str, object]] = [
    {"id": "select+start", "label": "Select + Start (Default)", "tokens": ["select", "start"]},
    {"id": "l3+r3", "label": "L3 + R3 (Click Both Sticks)", "tokens": ["l3", "r3"]},
    {"id": "select+r3", "label": "Select + R3", "tokens": ["select", "r3"]},
]

GUIDE_CHORD_PRESETS: List[Dict[str, object]] = [
    {"id": "guide", "label": "Guide / Home Button (BTN_MODE)", "tokens": ["guide"]},
    {"id": "select+l3", "label": "Select + L3", "tokens": ["select", "l3"]},
    {"id": "select+r3", "label": "Select + R3", "tokens": ["select", "r3"]},
    {"id": "lb+rb", "label": "LB + RB", "tokens": ["lb", "rb"]},
    {"id": "select+start", "label": "Select + Start", "tokens": ["select", "start"]},
]

REMAP_BUTTON_CHOICES: List[Tuple[str, str]] = [
    ("a", "A (Confirm / Open Details)"),
    ("b", "B (Back / Close)"),
    ("x", "X (Pin / Unpin Dock)"),
    ("y", "Y (Hold to Move Card)"),
    ("lb", "LB (Prev Filter Tab)"),
    ("rb", "RB (Next Filter Tab)"),
    ("lt", "LT (Jump First Card)"),
    ("rt", "RT (Jump Last Card)"),
    ("l3", "L3 (Left Stick Click)"),
    ("r3", "R3 (Cycle Tab Sort)"),
    ("select", "Select / Minus"),
    ("start", "Start / Plus (Settings)"),
    ("guide", "Guide / Home"),
]

_TOKEN_ORDER = [
    "guide",
    "select",
    "start",
    "lb",
    "rb",
    "lt",
    "rt",
    "l3",
    "r3",
    "a",
    "b",
    "x",
    "y",
    "up",
    "down",
    "left",
    "right",
    "paddle_l",
    "paddle_r",
]

_TOKEN_LABELS = {
    "guide": "Guide",
    "select": "Select",
    "start": "Start",
    "lb": "LB",
    "rb": "RB",
    "lt": "LT",
    "rt": "RT",
    "l3": "L3",
    "r3": "R3",
    "a": "A",
    "b": "B",
    "x": "X",
    "y": "Y",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "paddle_l": "Paddle L",
    "paddle_r": "Paddle R",
}

REPEATABLE_DIRS = {"up", "down", "left", "right"}

OPPOSITE_DIR = {
    "left": "right",
    "right": "left",
    "up": "down",
    "down": "up",
}

NINTENDO_FACE_SWAP = {
    "a": "b",
    "b": "a",
    "x": "y",
    "y": "x",
}


def normalize_chord(tokens: Optional[Iterable[str]]) -> Tuple[str, ...]:
    """Normalize a button chord tuple in canonical sorted order (defaults to `('guide',)`)."""
    cleaned: Set[str] = set()
    if tokens:
        for raw in tokens:
            t = str(raw or "").strip().lower()
            if t:
                cleaned.add(t)
    if not cleaned:
        return ("guide",)
    order_map = {tok: idx for idx, tok in enumerate(_TOKEN_ORDER)}
    return tuple(sorted(cleaned, key=lambda t: (order_map.get(t, 999), t)))


def format_chord(tokens: Sequence[str]) -> str:
    norm = normalize_chord(tokens)
    return " + ".join(_TOKEN_LABELS.get(t, t.upper()) for t in norm)


def token_label(tok: str) -> str:
    t = str(tok or "").strip().lower()
    return _TOKEN_LABELS.get(t, t.upper())


@dataclass
class FocusAction:
    kind: str
    value: object = None


class FocusManager:
    """Thread-compatible deterministic FocusManager state machine."""

    STATE_LAUNCHER = "launcher"
    STATE_GAME = "game"
    STATE_OVERLAY = "overlay"
    STATE_FORCE_CLOSE = "force_close_prompt"

    def __init__(
        self,
        *,
        guide_chord: Optional[Sequence[str]] = None,
        fallback_enabled: bool = True,
        fallback_chord: Optional[Sequence[str]] = None,
        quit_hold_seconds: float = 2.5,
        repeat_initial_delay: float = 0.320,
        repeat_interval: float = 0.092,
        dir_release_grace: float = 0.038,
        grab_hold_seconds: float = 0.42,
        chord_debounce_sec: float = 0.45,
        face_layout_mode: str = "auto",
        button_remap: Optional[Dict[str, str]] = None,
    ) -> None:
        self.state: str = self.STATE_LAUNCHER
        self.game_running: bool = False
        self.guide_chord: Tuple[str, ...] = normalize_chord(guide_chord or ["guide"])
        self.fallback_enabled: bool = bool(fallback_enabled)
        self.fallback_chord: Tuple[str, ...] = normalize_chord(fallback_chord or FALLBACK_CHORD)
        self.quit_hold_seconds: float = max(0.5, min(10.0, float(quit_hold_seconds)))
        self.repeat_initial_delay: float = float(repeat_initial_delay)
        self.repeat_interval: float = float(repeat_interval)
        self.dir_release_grace: float = float(dir_release_grace)
        self.grab_hold_seconds: float = float(grab_hold_seconds)
        self.chord_debounce_sec: float = float(chord_debounce_sec)

        self.face_layout_mode: str = face_layout_mode if face_layout_mode in ("auto", "nintendo") else "auto"
        self.button_remap: Dict[str, str] = {}
        if button_remap:
            self.set_button_remap(button_remap)

        # Pressed button state + timestamps + repeat scheduling
        self._pressed: Set[str] = set()
        self._pressed_since: Dict[str, float] = {}
        self._repeat_next_at: Dict[str, float] = {}
        self._dir_grace_until: Dict[str, float] = {}
        self._dir_is_discrete: Dict[str, bool] = {}

        # Chord firing latches so holding Guide / Select+Start fires once per press
        self._guide_latched: bool = False
        self._fallback_latched: bool = False
        self._diag_latched: bool = False
        self._last_overlay_toggle_at: float = -10.0

        # Prevent double-firing Guide if both physical & Steam Virtual Gamepad emit BTN_MODE
        self._last_physical_guide_at: float = -10.0
        self._last_virtual_guide_at: float = -10.0

        # Hold-Select timer tracking
        self._select_held_since: Optional[float] = None
        self._select_hold_cancelled: bool = False
        self._select_hold_fired: bool = False
        self.hold_select_progress: float = 0.0

        # Hold-Y card grab timer tracking in carousel
        self._y_held_since: Optional[float] = None
        self._y_hold_fired: bool = False
        self.moving_card_active: bool = False
        self.in_carousel_zone: bool = True

        # Live Guide-chord recording & per-button remap recording mode
        self.recording_chord: bool = False
        self._recorded_tokens: Set[str] = set()
        self.recording_remap_target: str = ""

        # Overlay exclusivity state
        self.grab_active: bool = False
        self.game_paused: bool = False

    # ---------------- Configuration & Layout Remapping ----------------

    def set_guide_chord(self, tokens: Sequence[str]) -> Tuple[str, ...]:
        self.guide_chord = normalize_chord(tokens)
        return self.guide_chord

    def set_fallback_enabled(self, enabled: bool) -> bool:
        self.fallback_enabled = bool(enabled)
        return self.fallback_enabled

    def set_fallback_chord(self, tokens: Sequence[str]) -> Tuple[str, ...]:
        self.fallback_chord = normalize_chord(tokens)
        return self.fallback_chord

    def set_quit_hold_seconds(self, seconds: float) -> float:
        self.quit_hold_seconds = round(max(0.5, min(10.0, float(seconds))), 2)
        return self.quit_hold_seconds

    def set_face_layout_mode(self, mode: str) -> str:
        self.face_layout_mode = mode if mode in ("auto", "nintendo") else "auto"
        return self.face_layout_mode

    def set_button_remap(self, mapping: Dict[str, str]) -> Dict[str, str]:
        cleaned: Dict[str, str] = {}
        for k, v in (mapping or {}).items():
            ks = str(k or "").strip().lower()
            vs = str(v or "").strip().lower()
            if ks and vs and ks != vs:
                cleaned[ks] = vs
        self.button_remap = cleaned
        return dict(self.button_remap)

    def remap_control(self, raw_ctrl: str) -> str:
        raw = str(raw_ctrl or "").strip().lower()
        if not raw:
            return ""
        if raw in self.button_remap:
            return self.button_remap[raw]
        if self.face_layout_mode == "nintendo" and raw in NINTENDO_FACE_SWAP:
            return NINTENDO_FACE_SWAP[raw]
        return raw

    def set_carousel_context(self, *, in_carousel: bool, moving_card: bool) -> None:
        self.in_carousel_zone = bool(in_carousel)
        self.moving_card_active = bool(moving_card)
        if not self.in_carousel_zone:
            self._y_held_since = None

    def start_chord_recording(self) -> None:
        self.recording_remap_target = ""
        self.recording_chord = True
        self._recorded_tokens.clear()

    def cancel_chord_recording(self) -> None:
        self.recording_chord = False
        self._recorded_tokens.clear()

    def start_button_remap(self, target_logical: str) -> None:
        self.recording_chord = False
        self._recorded_tokens.clear()
        self.recording_remap_target = str(target_logical or "").strip().lower()

    def cancel_button_remap(self) -> None:
        self.recording_remap_target = ""

    # ---------------- Held-State Reset & Watchdog ----------------

    def _reset_hold_select(self, actions: List[FocusAction]) -> None:
        was_progress = self.hold_select_progress > 0.0
        self._select_held_since = None
        self._select_hold_cancelled = False
        self._select_hold_fired = False
        self.hold_select_progress = 0.0
        if was_progress:
            actions.append(FocusAction("hold_select_progress", 0.0))

    def clear_held_inputs(self, reason: str = "manual") -> List[FocusAction]:
        """Clear every held button, repeat timer, direction grace, and chord hold cleanly."""
        actions: List[FocusAction] = []
        had_state = bool(
            self._pressed
            or self._repeat_next_at
            or self._dir_grace_until
            or self._y_held_since is not None
            or self._select_held_since is not None
        )
        self._pressed.clear()
        self._pressed_since.clear()
        self._repeat_next_at.clear()
        self._dir_grace_until.clear()
        self._dir_is_discrete.clear()
        self._guide_latched = False
        self._fallback_latched = False
        self._diag_latched = False
        self._y_held_since = None
        self._y_hold_fired = False
        self._reset_hold_select(actions)
        if had_state:
            actions.append(FocusAction("inputs_cleared", reason))
        return actions

    # ---------------- State Transitions ----------------

    def set_game_running(self, running: bool, now: float = 0.0) -> List[FocusAction]:
        actions: List[FocusAction] = []
        running_b = bool(running)
        if running_b == self.game_running:
            return actions

        self.game_running = running_b
        actions.extend(self.clear_held_inputs("game_running_changed"))

        if running_b:
            self.state = self.STATE_GAME
            self.recording_chord = False
            self._recorded_tokens.clear()
            self.recording_remap_target = ""
        else:
            if self.grab_active:
                self.grab_active = False
                actions.append(FocusAction("grab_change", False))
            if self.game_paused:
                self.game_paused = False
                actions.append(FocusAction("pause_game", False))
            if self.state != self.STATE_LAUNCHER:
                actions.append(FocusAction("close_overlay", {"reason": "game_exited"}))
            self.state = self.STATE_LAUNCHER
        actions.append(FocusAction("state_changed", self.state))
        return actions

    def open_overlay(self, now: float = 0.0) -> List[FocusAction]:
        actions: List[FocusAction] = []
        if self.state == self.STATE_OVERLAY:
            return actions
        self._last_overlay_toggle_at = now
        self._repeat_next_at.clear()
        self._dir_grace_until.clear()
        self._y_held_since = None
        self._reset_hold_select(actions)
        self.state = self.STATE_OVERLAY
        if not self.grab_active:
            self.grab_active = True
            actions.append(FocusAction("grab_change", True))
        if self.game_running and not self.game_paused:
            self.game_paused = True
            actions.append(FocusAction("pause_game", True))
        actions.append(FocusAction("open_overlay", {"paused": self.game_paused, "grab": self.grab_active}))
        actions.append(FocusAction("state_changed", self.state))
        return actions

    def close_overlay(self, now: float = 0.0, reason: str = "user_closed") -> List[FocusAction]:
        actions: List[FocusAction] = []
        self._last_overlay_toggle_at = now
        self._repeat_next_at.clear()
        self._dir_grace_until.clear()
        self._reset_hold_select(actions)
        if self.grab_active:
            self.grab_active = False
            actions.append(FocusAction("grab_change", False))
        if self.game_paused:
            self.game_paused = False
            actions.append(FocusAction("pause_game", False))
        self.state = self.STATE_GAME if self.game_running else self.STATE_LAUNCHER
        actions.append(FocusAction("close_overlay", {"reason": reason}))
        actions.append(FocusAction("state_changed", self.state))
        return actions

    def enter_force_close_prompt(self, now: float = 0.0) -> List[FocusAction]:
        actions: List[FocusAction] = []
        self._repeat_next_at.clear()
        self._dir_grace_until.clear()
        self._reset_hold_select(actions)
        self.state = self.STATE_FORCE_CLOSE
        if not self.grab_active:
            self.grab_active = True
            actions.append(FocusAction("grab_change", True))
        if self.game_running and not self.game_paused:
            self.game_paused = True
            actions.append(FocusAction("pause_game", True))
        actions.append(FocusAction("open_force_close_prompt", True))
        actions.append(FocusAction("state_changed", self.state))
        return actions

    def resolve_force_close_prompt(self, confirmed: bool, now: float = 0.0) -> List[FocusAction]:
        actions: List[FocusAction] = []
        self._repeat_next_at.clear()
        self._dir_grace_until.clear()
        self._reset_hold_select(actions)
        if confirmed:
            actions.append(FocusAction("confirm_force_close", True))
            return actions

        if self.grab_active:
            self.grab_active = False
            actions.append(FocusAction("grab_change", False))
        if self.game_paused:
            self.game_paused = False
            actions.append(FocusAction("pause_game", False))
        self.state = self.STATE_GAME if self.game_running else self.STATE_LAUNCHER
        actions.append(FocusAction("cancel_force_close_prompt", True))
        actions.append(FocusAction("state_changed", self.state))
        return actions

    def handle_overlay_crashed(self, now: float = 0.0) -> List[FocusAction]:
        """Guarantees grab + pause are restored cleanly if the overlay helper crashes."""
        actions: List[FocusAction] = []
        actions.extend(self.clear_held_inputs("overlay_crashed"))
        if self.grab_active:
            self.grab_active = False
            actions.append(FocusAction("grab_change", False))
        if self.game_paused:
            self.game_paused = False
            actions.append(FocusAction("pause_game", False))
        self.state = self.STATE_GAME if self.game_running else self.STATE_LAUNCHER
        actions.append(FocusAction("overlay_crashed_recovered", {"restoredState": self.state}))
        actions.append(FocusAction("state_changed", self.state))
        return actions

    def _matches_chord(self, chord: Tuple[str, ...]) -> bool:
        return bool(chord) and all(tok in self._pressed for tok in chord)

    def _is_fallback_chord_matched(self) -> bool:
        return self.fallback_enabled and self._matches_chord(self.fallback_chord)

    # ---------------- Button / Axis Event Handling ----------------

    def handle_button(
        self,
        ctrl: str,
        pressed: bool,
        *,
        is_steam_virtual: bool = False,
        has_physical_pad: bool = True,
        is_discrete: bool = False,
        now: float = 0.0,
    ) -> List[FocusAction]:
        actions: List[FocusAction] = []
        raw_tok = str(ctrl or "").strip().lower()
        if not raw_tok:
            return actions

        tok = raw_tok if self.recording_remap_target else self.remap_control(raw_tok)
        if not tok:
            return actions

        # Steam Input handling:
        # Ignore duplicate events from Steam Virtual Gamepad while physical pad is present,
        # EXCEPT `guide` (because Steam intercepts BTN_MODE via hidraw and re-emits it on
        # Steam Virtual Gamepad). Deduplicate within 0.15s if both nodes emit it.
        if is_steam_virtual and has_physical_pad:
            if tok != "guide":
                return actions
            if (now - self._last_physical_guide_at) < 0.15:
                return actions
            if pressed:
                self._last_virtual_guide_at = now
        elif not is_steam_virtual and tok == "guide":
            if (now - self._last_virtual_guide_at) < 0.15:
                self._last_physical_guide_at = now
                return actions
            if pressed:
                self._last_physical_guide_at = now

        was_pressed = tok in self._pressed
        if pressed:
            self._pressed.add(tok)
            if not was_pressed:
                self._pressed_since[tok] = now
            if tok in REPEATABLE_DIRS:
                self._dir_is_discrete[tok] = bool(is_discrete)
            self._dir_grace_until.pop(tok, None)
            opp = OPPOSITE_DIR.get(tok)
            if opp:
                # Immediately cancel opposite direction grace + repeat when direction reverses
                was_in_grace = opp in self._dir_grace_until
                self._dir_grace_until.pop(opp, None)
                self._repeat_next_at.pop(opp, None)
                self._dir_is_discrete.pop(opp, None)
                if was_in_grace:
                    self._pressed.discard(opp)
                    self._pressed_since.pop(opp, None)
        else:
            effective_discrete = bool(is_discrete or self._dir_is_discrete.pop(tok, False))
            if effective_discrete and tok in REPEATABLE_DIRS and tok in self._repeat_next_at and self.dir_release_grace > 0:
                opp = OPPOSITE_DIR.get(tok)
                if opp and opp in self._pressed:
                    self._pressed.discard(tok)
                    self._pressed_since.pop(tok, None)
                    self._repeat_next_at.pop(tok, None)
                    self._dir_grace_until.pop(tok, None)
                else:
                    # Wait brief 38ms release grace before stopping discrete D-pad hold
                    self._dir_grace_until[tok] = now + self.dir_release_grace
            else:
                self._pressed.discard(tok)
                self._pressed_since.pop(tok, None)
                self._repeat_next_at.pop(tok, None)
                self._dir_grace_until.pop(tok, None)

        # Always show clear Guide toast whenever BTN_MODE / Guide arrives
        if tok == "guide" and pressed and not was_pressed and not self.recording_remap_target:
            actions.append(
                FocusAction(
                    "guide_pressed_toast",
                    {"virtual": is_steam_virtual, "now": now},
                )
            )

        # Update chord latches when chord buttons are released
        if not self._matches_chord(self.guide_chord):
            self._guide_latched = False
        if not self._is_fallback_chord_matched():
            self._fallback_latched = False
        if not ("select" in self._pressed and "y" in self._pressed):
            self._diag_latched = False

        # Live per-button remap capture (inside Controller Settings modal)
        if self.state == self.STATE_LAUNCHER and self.recording_remap_target:
            if pressed and not was_pressed:
                target = self.recording_remap_target
                self.recording_remap_target = ""
                if raw_tok == target:
                    self.button_remap.pop(raw_tok, None)
                else:
                    self.button_remap[raw_tok] = target
                actions.append(
                    FocusAction(
                        "button_remapped",
                        {"raw": raw_tok, "target": target, "remap": dict(self.button_remap)},
                    )
                )
            return actions

        # Live Guide chord capture mode (inside Controller Diagnostics / Settings UI)
        if self.state == self.STATE_LAUNCHER and self.recording_chord:
            if pressed:
                self._recorded_tokens.add(tok)
                actions.append(
                    FocusAction("chord_recording_update", format_chord(sorted(self._recorded_tokens)))
                )
            elif not self._pressed and self._recorded_tokens:
                new_chord = self.set_guide_chord(sorted(self._recorded_tokens))
                self.recording_chord = False
                self._recorded_tokens.clear()
                actions.append(FocusAction("chord_recorded", list(new_chord)))
            return actions

        # ---------------- STATE: GAME (strict isolation!) ----------------
        if self.state == self.STATE_GAME:
            # While a game is running, ignore EVERY input EXCEPT:
            #   1. Guide chord (default `guide`)
            #   2. Enabled fallback chord (default `select+start`, optional/remappable)
            #   3. Hold-Select (`quit_hold_seconds`, default 2.5s)
            if pressed and self._is_fallback_chord_matched():
                self._select_hold_cancelled = True
                if self.hold_select_progress > 0.0:
                    self.hold_select_progress = 0.0
                    actions.append(FocusAction("hold_select_progress", 0.0))

            guide_hit = self._matches_chord(self.guide_chord) and not self._guide_latched
            fallback_hit = self._is_fallback_chord_matched() and not self._fallback_latched

            if (guide_hit or fallback_hit) and (now - self._last_overlay_toggle_at) >= self.chord_debounce_sec:
                if guide_hit:
                    self._guide_latched = True
                if fallback_hit:
                    self._fallback_latched = True
                actions.extend(self.open_overlay(now=now))
                return actions

            if tok == "select":
                if pressed and not was_pressed:
                    self._select_held_since = now
                    self._select_hold_cancelled = False
                    self._select_hold_fired = False
                    self.hold_select_progress = 0.0
                elif not pressed:
                    self._reset_hold_select(actions)
            elif pressed and "select" in self._pressed and self.fallback_enabled and tok in self.fallback_chord:
                self._select_hold_cancelled = True
                if self.hold_select_progress > 0.0:
                    self.hold_select_progress = 0.0
                    actions.append(FocusAction("hold_select_progress", 0.0))

            return actions

        # ---------------- STATE: OVERLAY ----------------
        if self.state == self.STATE_OVERLAY:
            guide_hit = self._matches_chord(self.guide_chord) and not self._guide_latched
            fallback_hit = self._is_fallback_chord_matched() and not self._fallback_latched
            if (guide_hit or fallback_hit) and (now - self._last_overlay_toggle_at) >= self.chord_debounce_sec:
                if guide_hit:
                    self._guide_latched = True
                if fallback_hit:
                    self._fallback_latched = True
                actions.extend(self.close_overlay(now=now, reason="guide_chord"))
                return actions

            if tok == "select":
                if pressed and not was_pressed:
                    self._select_held_since = now
                    self._select_hold_cancelled = False
                    self._select_hold_fired = False
                elif not pressed:
                    self._reset_hold_select(actions)
            elif pressed and self._is_fallback_chord_matched():
                self._select_hold_cancelled = True

            if pressed and not was_pressed:
                if tok == "b":
                    actions.extend(self.close_overlay(now=now, reason="b_button"))
                    return actions
                if tok in {"up", "down", "left", "right", "a"}:
                    actions.append(FocusAction("overlay_nav", tok))
                    if tok in REPEATABLE_DIRS:
                        self._repeat_next_at[tok] = now + self.repeat_initial_delay
            return actions

        # ---------------- STATE: FORCE_CLOSE_PROMPT ----------------
        if self.state == self.STATE_FORCE_CLOSE:
            if pressed and not was_pressed:
                if tok in {"left", "right", "a", "b"}:
                    actions.append(FocusAction("force_close_nav", tok))
            return actions

        # ---------------- STATE: LAUNCHER ----------------
        # 1. Select+Y shortcut -> always opens Controller Diagnostics cleanly from pad
        if "select" in self._pressed and "y" in self._pressed and not self._diag_latched:
            self._diag_latched = True
            self._y_held_since = None
            self._y_hold_fired = True
            actions.append(FocusAction("open_controller_diagnostics", True))
            return actions

        # 2. Guide chord OR enabled Fallback chord at Home opens Home Quick Guide stub
        guide_hit = self._matches_chord(self.guide_chord) and not self._guide_latched
        fallback_hit = self._is_fallback_chord_matched() and not self._fallback_latched
        if (guide_hit or fallback_hit) and (now - self._last_overlay_toggle_at) >= self.chord_debounce_sec:
            self._last_overlay_toggle_at = now
            if guide_hit:
                self._guide_latched = True
            if fallback_hit:
                self._fallback_latched = True
            actions.append(
                FocusAction(
                    "open_home_quick_guide",
                    {"chord": format_chord(self.fallback_chord if fallback_hit else self.guide_chord)},
                )
            )
            return actions

        # 3. Hold-to-grab (`Y`) in carousel (v0.5.8 `grabAction`), cancelled cleanly by Select+Y
        if tok == "y":
            if pressed and not was_pressed:
                if self.moving_card_active:
                    self._y_hold_fired = True
                    self._y_held_since = None
                    actions.append(FocusAction("nav", "y"))
                elif self.in_carousel_zone and "select" not in self._pressed:
                    self._y_held_since = now
                    self._y_hold_fired = False
                else:
                    actions.append(FocusAction("nav", "y"))
            elif not pressed:
                was_short_tap = (
                    self._y_held_since is not None
                    and not self._y_hold_fired
                    and not self._diag_latched
                    and (now - self._y_held_since) < self.grab_hold_seconds
                )
                self._y_held_since = None
                self._y_hold_fired = False
                if was_short_tap:
                    actions.append(FocusAction("y_tap_hint", True))
            return actions

        # 4. Discrete navigation actions (LT/RT are strictly one-shot per press!)
        if pressed and not was_pressed:
            if tok in {"up", "down", "left", "right", "a", "b", "x", "lb", "rb", "lt", "rt", "r3", "start"}:
                actions.append(FocusAction("nav", tok))
                if tok in REPEATABLE_DIRS:
                    self._repeat_next_at[tok] = now + self.repeat_initial_delay

        return actions

    def tick(self, now: float, *, live_pressed: Optional[Set[str]] = None) -> List[FocusAction]:
        """Advance hold timers, release grace, repeat timers, and stuck-input watchdog (~45ms)."""
        actions: List[FocusAction] = []

        # 0. Expire discrete D-pad release grace cleanly
        for tok, deadline in list(self._dir_grace_until.items()):
            if now >= deadline:
                self._dir_grace_until.pop(tok, None)
                self._pressed.discard(tok)
                self._pressed_since.pop(tok, None)
                self._repeat_next_at.pop(tok, None)

        # 1. Stuck-input watchdog: reconcile against live evdev state + trigger jam safety
        stale_cleared: List[str] = []
        if live_pressed is not None:
            mapped_live = {self.remap_control(raw) for raw in live_pressed}
            for tok in list(self._pressed):
                if tok in self._dir_grace_until:
                    continue
                if tok not in mapped_live:
                    stale_cleared.append(tok)
                    self._pressed.discard(tok)
                    self._pressed_since.pop(tok, None)
                    self._repeat_next_at.pop(tok, None)
                    if tok == "select":
                        self._reset_hold_select(actions)
                    elif tok == "y":
                        self._y_held_since = None

        # Safety fallback even without live_pressed: triggers should never stay jammed > 2.0s
        for trig in ("lt", "rt"):
            since = self._pressed_since.get(trig)
            if trig in self._pressed and since is not None and (now - since) >= 2.0:
                stale_cleared.append(trig)
                self._pressed.discard(trig)
                self._pressed_since.pop(trig, None)

        if stale_cleared:
            if not self._matches_chord(self.guide_chord):
                self._guide_latched = False
            if not self._is_fallback_chord_matched():
                self._fallback_latched = False
            if not ("select" in self._pressed and "y" in self._pressed):
                self._diag_latched = False
            actions.append(FocusAction("watchdog_cleared", sorted(set(stale_cleared))))

        # 2. Hold-Y to grab & reorder card in Launcher carousel
        if (
            self.state == self.STATE_LAUNCHER
            and self.in_carousel_zone
            and not self.moving_card_active
            and "y" in self._pressed
            and "select" not in self._pressed
            and self._y_held_since is not None
            and not self._y_hold_fired
        ):
            if (now - self._y_held_since) >= self.grab_hold_seconds:
                self._y_hold_fired = True
                self._y_held_since = None
                actions.append(FocusAction("grab_card_hold", True))

        # 3. Hold-Select progression while game or overlay is active
        if (
            self.game_running
            and self.state in (self.STATE_GAME, self.STATE_OVERLAY)
            and "select" in self._pressed
            and self._select_held_since is not None
            and not self._select_hold_cancelled
            and not self._select_hold_fired
            and not self._is_fallback_chord_matched()
        ):
            elapsed = max(0.0, now - self._select_held_since)
            progress = min(1.0, elapsed / self.quit_hold_seconds)
            if abs(progress - self.hold_select_progress) >= 0.04 or progress >= 1.0:
                self.hold_select_progress = progress
                actions.append(FocusAction("hold_select_progress", round(progress, 2)))
            if elapsed >= self.quit_hold_seconds:
                self._select_hold_fired = True
                self.hold_select_progress = 0.0
                actions.append(FocusAction("hold_select_progress", 0.0))
                actions.append(FocusAction("request_quit_game", "hold_select"))

        # 4. Controlled D-pad / Left Stick repeat in launcher or overlay (never in GAME state, never LT/RT!)
        if self.state in (self.STATE_LAUNCHER, self.STATE_OVERLAY):
            nav_kind = "nav" if self.state == self.STATE_LAUNCHER else "overlay_nav"
            for tok in list(self._repeat_next_at.keys()):
                if tok not in self._pressed or tok not in REPEATABLE_DIRS:
                    self._repeat_next_at.pop(tok, None)
                    continue
                next_t = self._repeat_next_at[tok]
                if now >= next_t:
                    self._repeat_next_at[tok] = now + self.repeat_interval
                    actions.append(FocusAction(nav_kind, tok))

        return actions
