"""Config persistence for ~/.config/buildui/config.json with full v0.5.8 schema parity."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import safe_log_error


THEMES: Dict[str, Dict[str, str]] = {
    "dark": {
        "name": "Dark",
        "base": "#0c0e14",
        "surface": "#131722",
        "panel": "#f0121620",
        "fg": "#f2f4f8",
        "fg2": "#94a3b8",
        "glass": "#18ffffff",
        "glassBorder": "#26ffffff",
        "cardBg": "#131722",
    },
    "midnight": {
        "name": "Midnight",
        "base": "#070d22",
        "surface": "#0d1638",
        "panel": "#f20b122c",
        "fg": "#eef2ff",
        "fg2": "#99b0e0",
        "glass": "#1e7896ff",
        "glassBorder": "#3396afff",
        "cardBg": "#0d1638",
    },
    "black": {
        "name": "OLED Black",
        "base": "#000000",
        "surface": "#0c0c0e",
        "panel": "#f50c0c0e",
        "fg": "#ffffff",
        "fg2": "#8c92a4",
        "glass": "#14ffffff",
        "glassBorder": "#20ffffff",
        "cardBg": "#0c0c0e",
    },
    "light": {
        "name": "Light",
        "base": "#eff1f5",
        "surface": "#f8f9fc",
        "panel": "#f7f8f9fc",
        "fg": "#14171f",
        "fg2": "#525b70",
        "glass": "#a8ffffff",
        "glassBorder": "#2414171f",
        "cardBg": "#e4e8f0",
    },
}

THEME_ORDER: List[str] = ["dark", "midnight", "black", "light"]

# Mapping between v0.5.8 topTabsOrder IDs and display tab labels
TAB_ID_TO_LABEL: Dict[str, str] = {
    "recent": "Recent",
    "games": "Games",
    "apps": "Apps",
    "streaming": "Streaming",
    "non_steam": "Non-Steam",
    "emulators": "Emulators",
    "steam": "Steam",
    "gog": "GOG",
    "epic": "Epic",
    "favorites": "Favorites",
}


class ConfigStore:
    """Thread-safe atomic JSON reader/writer for ~/.config/buildui/config.json.

    Reads BOTH v0.5.8 keys (`accentColor`, `highlightColor`, `favs`, `layout`, `cards`,
    `background`, `widgets`, `dockStorefronts`, `dockPinnedIds`, `showHeroMeta`,
    `playtimeOnCards`) and BuildUI keys cleanly.
    """

    def __init__(self, config_dir: Path, logger: Optional[Any] = None) -> None:
        self.config_dir = Path(config_dir)
        self.config_file = self.config_dir / "config.json"
        self._logger = logger
        self._lock = threading.RLock()
        self.last_error: str = ""
        self.data: Dict[str, Any] = self.load()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            if not self.config_file.is_file():
                return {"ui": {}}
            try:
                raw = json.loads(self.config_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    raw.setdefault("ui", {})
                    if not isinstance(raw["ui"], dict):
                        safe_log_error(
                            self._logger,
                            "CONFIG_ERROR",
                            f"Resetting invalid non-object 'ui' section in {self.config_file}",
                        )
                        raw["ui"] = {}
                    self.last_error = ""
                    return raw
                self.last_error = safe_log_error(
                    self._logger,
                    "CONFIG_ERROR",
                    f"Config root in {self.config_file} is {type(raw).__name__}, expected JSON object; using defaults",
                )
            except Exception as exc:
                self.last_error = safe_log_error(
                    self._logger,
                    "CONFIG_ERROR",
                    f"Failed to read/parse {self.config_file}",
                    exc,
                )
            return {"ui": {}}

    def reload(self) -> Dict[str, Any]:
        self.data = self.load()
        return self.data

    def save(self) -> bool:
        with self._lock:
            tmp = self.config_file.with_suffix(".json.tmp")
            try:
                self.config_dir.mkdir(parents=True, exist_ok=True)
                payload = json.dumps(self.data, indent=2)
                tmp.write_text(payload, encoding="utf-8")
                os.replace(tmp, self.config_file)
                self.last_error = ""
                return True
            except Exception as exc:
                self.last_error = safe_log_error(
                    self._logger,
                    "CONFIG_ERROR",
                    f"Failed to save {self.config_file}",
                    exc,
                    include_traceback=True,
                )
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return False

    @property
    def ui(self) -> Dict[str, Any]:
        u = self.data.setdefault("ui", {})
        if not isinstance(u, dict):
            u = {}
            self.data["ui"] = u
        return u

    def _sub(self, key: str) -> Dict[str, Any]:
        val = self.ui.get(key)
        return val if isinstance(val, dict) else {}

    def get_theme_id(self) -> str:
        t = str(self.ui.get("theme") or "dark").strip().lower()
        return t if t in THEMES else "dark"

    def set_theme_id(self, theme_id: str) -> str:
        t = theme_id if theme_id in THEMES else "dark"
        self.ui["theme"] = t
        self.save()
        return t

    def cycle_theme(self) -> str:
        cur = self.get_theme_id()
        idx = THEME_ORDER.index(cur) if cur in THEME_ORDER else 0
        nxt = THEME_ORDER[(idx + 1) % len(THEME_ORDER)]
        return self.set_theme_id(nxt)

    def get_accent(self) -> str:
        raw = self.ui.get("accentColor") or self.ui.get("accent") or "#6ee7ff"
        val = str(raw).strip()
        return val if val.startswith("#") and len(val) in (4, 7, 9) else "#6ee7ff"

    def get_accent2(self) -> str:
        raw = self.ui.get("highlightColor") or self.ui.get("accent2") or "#a855f7"
        val = str(raw).strip()
        return val if val.startswith("#") and len(val) in (4, 7, 9) else "#a855f7"

    def get_favorites(self) -> List[str]:
        out: List[str] = []
        seen = set()
        for src in (self.ui.get("favs"), self.ui.get("favorites"), self.data.get("favorites")):
            if isinstance(src, list):
                for x in src:
                    if isinstance(x, str) and x and x not in seen:
                        seen.add(x)
                        out.append(x)
        return out

    def toggle_favorite(self, item_id: str) -> bool:
        favs = self.get_favorites()
        if item_id in favs:
            favs = [x for x in favs if x != item_id]
            is_fav = False
        else:
            favs.append(item_id)
            is_fav = True
        self.ui["favs"] = favs
        self.ui["favorites"] = favs
        self.save()
        return is_fav

    def get_hidden_ids(self) -> set:
        hidden = self.data.get("hidden_ids") or self.ui.get("hidden") or []
        return {str(x) for x in hidden if isinstance(x, str)} if isinstance(hidden, list) else set()

    # ---------------- v0.5.8 Layout, Cards, HUD & Sorting Metadata ----------------

    def _safe_int(self, val: Any, default: int, key: str) -> int:
        if val is None:
            return default
        try:
            return int(round(float(val)))
        except (TypeError, ValueError) as exc:
            safe_log_error(self._logger, "CONFIG_WARN", f"Invalid numeric config value for '{key}' ({val!r})", exc)
            return default

    def _safe_float(self, val: Any, default: float, key: str) -> float:
        if val is None:
            return default
        try:
            return float(val)
        except (TypeError, ValueError) as exc:
            safe_log_error(self._logger, "CONFIG_WARN", f"Invalid float config value for '{key}' ({val!r})", exc)
            return default

    def get_layout_metrics(self) -> Dict[str, Any]:
        lay = self._sub("layout")
        cards = self._sub("cards")
        bg = self._sub("background")
        widgets = self._sub("widgets")

        card_h = self._safe_int(lay.get("cardBaseHeight") or 262, 262, "layout.cardBaseHeight")
        card_h = max(160, min(420, card_h))
        card_w = int(round(card_h * 2.0 / 3.0))
        card_gap = max(8, min(64, self._safe_int(lay.get("cardGap") or 22, 22, "layout.cardGap")))
        card_radius = max(0, min(36, self._safe_int(lay.get("cardRadius"), 14, "layout.cardRadius")))
        margin_left = max(0, min(400, self._safe_int(lay.get("marginLeft"), 64, "layout.marginLeft")))
        margin_top = max(0, min(300, self._safe_int(lay.get("marginTop"), 72, "layout.marginTop")))

        focus_scale = max(1.0, min(1.30, self._safe_float(cards.get("focusScale") or 1.10, 1.10, "cards.focusScale")))
        unfocused_dim = max(0.25, min(1.0, self._safe_float(cards.get("unfocusedDim"), 0.52, "cards.unfocusedDim")))
        border_w = max(1, min(8, self._safe_int(cards.get("focusBorderThickness") or 3, 3, "cards.focusBorderThickness")))
        raw_fbc = str(cards.get("focusBorderColor") or "").strip()
        focus_border_color = raw_fbc if (raw_fbc.startswith("#") and len(raw_fbc) in (4, 7, 9)) else self.get_accent()
        focus_glow = max(0, min(64, self._safe_int(cards.get("focusGlow"), 26, "cards.focusGlow")))
        title_placement = str(cards.get("titlePlacement") or "auto")
        playtime_mode = str(self.ui.get("playtimeOnCards") or "focused")
        show_hero_meta = bool(self.ui.get("showHeroMeta", False))
        dimmer = max(0.0, min(0.85, self._safe_float(bg.get("dimmer", 48), 48.0, "background.dimmer") / 100.0))

        return {
            "cardHeight": card_h,
            "cardWidth": card_w,
            "cardGap": card_gap,
            "cardRadius": card_radius,
            "marginLeft": margin_left,
            "marginTop": margin_top,
            "focusScale": focus_scale,
            "unfocusedDim": unfocused_dim,
            "focusBorderWidth": border_w,
            "focusBorderColor": focus_border_color,
            "focusGlow": focus_glow,
            "titlePlacement": title_placement,
            "playtimeOnCards": playtime_mode,
            "showHeroMeta": show_hero_meta,
            "bgDimmer": dimmer,
            "showClock": bool(widgets.get("showClock", True)),
            "clock24h": bool(widgets.get("clock24h", False)),
            "showDate": bool(widgets.get("showDate", True)),
            "showStatusIcons": bool(widgets.get("showStatusIcons", True)),
        }

    def get_hud_offsets(self) -> Dict[str, Dict[str, Any]]:
        """Read `ui.hud.{topbar, clock, heroInfo, dock}` with exact v0.5.8 defaults."""
        defaults: Dict[str, Dict[str, Any]] = {
            "topbar": {"x": 0, "y": 0, "anchor": "top-left", "fontSize": 15, "visible": True},
            "clock": {"x": 0, "y": 0, "anchor": "top-right", "fontSize": 19, "visible": True},
            "heroInfo": {"x": 0, "y": 0, "anchor": "top-left", "fontSize": 54, "visible": True},
            "dock": {"x": 0, "y": 0, "anchor": "bottom-center", "fontSize": 13, "visible": True},
        }
        raw_hud = self._sub("hud")
        out: Dict[str, Dict[str, Any]] = {}
        for key, df in defaults.items():
            src = raw_hud.get(key) if isinstance(raw_hud.get(key), dict) else {}
            out[key] = {
                "x": self._safe_int(src.get("x"), 0, f"hud.{key}.x"),
                "y": self._safe_int(src.get("y"), 0, f"hud.{key}.y"),
                "anchor": str(src.get("anchor") or df["anchor"]),
                "fontSize": max(10, min(96, self._safe_int(src.get("fontSize") or df["fontSize"], int(df["fontSize"]), f"hud.{key}.fontSize"))),
                "visible": bool(src.get("visible", df["visible"])),
            }
        return out

    def get_audio_enabled(self) -> bool:
        audio = self._sub("audio")
        return bool(audio.get("enableSfx", True) or audio.get("enableMusic", True))

    def set_audio_enabled(self, enabled: bool) -> bool:
        audio = self.ui.get("audio")
        if not isinstance(audio, dict):
            audio = {}
            self.ui["audio"] = audio
        audio["enableSfx"] = bool(enabled)
        audio["enableMusic"] = bool(enabled)
        self.save()
        return bool(enabled)

    def get_recent_launched_ids(self) -> List[str]:
        raw = self.ui.get("recentLaunchedIds")
        if isinstance(raw, list):
            return [str(x) for x in raw if isinstance(x, str) and x]
        return []

    def get_tab_sort(self) -> Dict[str, str]:
        raw = self.ui.get("tabSort")
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)}
        return {}

    def get_card_order(self, row_id: str = "row-main") -> List[str]:
        raw = self.ui.get("cardOrder")
        if isinstance(raw, dict) and isinstance(raw.get(row_id), list):
            return [str(x) for x in raw[row_id] if isinstance(x, str) and x]
        return []

    def get_background_config(self) -> Dict[str, Any]:
        bg = self._sub("background")
        return {
            "mode": str(bg.get("mode") or "dynamic").strip().lower(),
            "wallpaperPath": str(bg.get("wallpaperPath") or "").strip(),
            "videoPath": str(bg.get("videoPath") or "").strip(),
            "enableGameVideo": bool(bg.get("enableGameVideo", True)),
            "dimmer": max(0.0, min(0.85, float(bg.get("dimmer", 48)) / 100.0)),
        }

    def get_visible_top_tabs(self, default_tabs: List[str]) -> List[str]:
        hidden_ids = set(str(x) for x in (self.ui.get("topTabsHidden") or []) if isinstance(x, str))
        order_ids = self.ui.get("topTabsOrder")
        if isinstance(order_ids, list) and order_ids:
            ordered: List[str] = []
            for tid in order_ids:
                lbl = TAB_ID_TO_LABEL.get(str(tid))
                if lbl and str(tid) not in hidden_ids and lbl not in ordered:
                    ordered.append(lbl)
            for lbl in default_tabs:
                tid = next((k for k, v in TAB_ID_TO_LABEL.items() if v == lbl), "")
                if tid not in hidden_ids and lbl not in ordered:
                    ordered.append(lbl)
            if ordered:
                return ordered
        return [lbl for lbl in default_tabs if next((k for k, v in TAB_ID_TO_LABEL.items() if v == lbl), "") not in hidden_ids] or list(default_tabs)

    def get_dock_storefronts(self) -> List[str]:
        sf = self.ui.get("dockStorefronts")
        if isinstance(sf, list) and sf:
            return [str(x) for x in sf if isinstance(x, str)]
        return []

    def get_dock_pinned_ids(self) -> List[str]:
        pinned = self.ui.get("dockPinnedIds")
        if isinstance(pinned, list):
            return [str(x) for x in pinned if isinstance(x, str)]
        return []

    def is_dock_pinned(self, item_id: str) -> bool:
        return bool(item_id and item_id in self.get_dock_pinned_ids())

    def toggle_dock_pin(self, item_id: str) -> bool:
        if not item_id:
            return False
        pinned = self.get_dock_pinned_ids()
        if item_id in pinned:
            pinned = [x for x in pinned if x != item_id]
            is_pinned = False
        else:
            pinned.append(item_id)
            is_pinned = True
        self.ui["dockPinnedIds"] = pinned
        self.save()
        return is_pinned

    def cycle_tab_sort(self, tab_id: str) -> str:
        """Cycle per-tab sort mode matching v0.5.8 (`default -> recent -> alphabetical -> date_added -> size_on_disk`)."""
        tid = str(tab_id or "").strip().lower()
        if not tid:
            return ""
        modes = ["", "recent", "alphabetical", "date_added", "size_on_disk"]
        tab_sort = self.ui.get("tabSort")
        if not isinstance(tab_sort, dict):
            tab_sort = {}
            self.ui["tabSort"] = tab_sort
        cur = str(tab_sort.get(tid) or "")
        idx = modes.index(cur) if cur in modes else 0
        nxt = modes[(idx + 1) % len(modes)]
        if nxt:
            tab_sort[tid] = nxt
        else:
            tab_sort.pop(tid, None)
        self.save()
        return nxt

    def move_card_in_row(
        self,
        visible_ids: List[str],
        item_id: str,
        delta: int,
        *,
        row_id: str = "row-main",
        tab_id: str = "",
    ) -> tuple[List[str], bool]:
        """Swap a card left (-1) or right (+1) in `ui.cardOrder['row-main']`, preserving Favorites-first group."""
        if not item_id or delta not in (-1, 1) or item_id not in visible_ids:
            return list(visible_ids), False

        favs = self.get_favorites()
        fav_set = set(favs)
        idx = visible_ids.index(item_id)
        target_idx = idx + delta
        if not (0 <= target_idx < len(visible_ids)):
            return list(visible_ids), False

        other_id = visible_ids[target_idx]
        # Respect v0.5.8 Favorites-first group constraint in main carousel
        if (item_id in fav_set) != (other_id in fav_set):
            return list(visible_ids), False

        new_visible = list(visible_ids)
        new_visible[idx], new_visible[target_idx] = new_visible[target_idx], new_visible[idx]

        # Build merged full row-main ordering so items outside current filter retain relative order
        existing = self.get_card_order(row_id)
        merged: List[str] = []
        seen = set()
        # Replace positions of visible_ids with new_visible while keeping hidden IDs in place
        vis_set = set(visible_ids)
        vis_iter = iter(new_visible)
        for eid in existing:
            if eid in vis_set:
                nxt = next(vis_iter, None)
                if nxt and nxt not in seen:
                    merged.append(nxt)
                    seen.add(nxt)
            elif eid not in seen:
                merged.append(eid)
                seen.add(eid)
        for nxt in new_visible:
            if nxt not in seen:
                merged.append(nxt)
                seen.add(nxt)

        card_order = self.ui.get("cardOrder")
        if not isinstance(card_order, dict):
            card_order = {}
            self.ui["cardOrder"] = card_order
        card_order[row_id] = merged

        # If moving between two favorites, update favs order too for parity
        if item_id in fav_set and other_id in fav_set:
            f_idx = favs.index(item_id)
            f_other = favs.index(other_id)
            favs[f_idx], favs[f_other] = favs[f_other], favs[f_idx]
            self.ui["favs"] = favs
            self.ui["favorites"] = favs

        # Switching to manual grab order clears explicit tabSort for that tab
        if tab_id and isinstance(self.ui.get("tabSort"), dict) and tab_id in self.ui["tabSort"]:
            self.ui["tabSort"].pop(tab_id, None)

        self.save()
        return new_visible, True

    # ---------------- Phase 2/2.1 Gamepad / FocusManager & Recent Launches ----------------

    def get_gamepad_config(self) -> Dict[str, Any]:
        gp = self.data.get("gamepad") if isinstance(self.data.get("gamepad"), dict) else {}

        raw_chord = gp.get("guideChord")
        if isinstance(raw_chord, list) and raw_chord:
            chord = [str(x).strip().lower() for x in raw_chord if isinstance(x, str) and x.strip()]
        else:
            chord = ["guide"]
        if not chord:
            chord = ["guide"]

        fallback_enabled = bool(gp.get("fallbackEnabled", True))
        raw_fb = gp.get("fallbackChord")
        if isinstance(raw_fb, list) and raw_fb:
            fb_chord = [str(x).strip().lower() for x in raw_fb if isinstance(x, str) and x.strip()]
        else:
            fb_chord = ["select", "start"]
        if not fb_chord:
            fb_chord = ["select", "start"]

        try:
            hold_sec = float(gp.get("quitHoldSeconds") if gp.get("quitHoldSeconds") is not None else 2.5)
        except (TypeError, ValueError):
            hold_sec = 2.5
        hold_sec = max(0.5, min(10.0, hold_sec))

        grab_mode = str(gp.get("overlayGrabMode") or "auto").strip().lower()
        if grab_mode not in ("auto", "grab_only", "both"):
            grab_mode = "auto"

        face_layout_mode = str(gp.get("faceLayoutMode") or "auto").strip().lower()
        if face_layout_mode not in ("auto", "nintendo"):
            face_layout_mode = "auto"

        raw_remap = gp.get("buttonRemap")
        button_remap: Dict[str, str] = {}
        if isinstance(raw_remap, dict):
            for k, v in raw_remap.items():
                ks = str(k or "").strip().lower()
                vs = str(v or "").strip().lower()
                if ks and vs:
                    button_remap[ks] = vs

        pause_game_on_overlay = bool(gp.get("pauseGameOnOverlay", True))

        return {
            "guideChord": chord,
            "fallbackEnabled": fallback_enabled,
            "fallbackChord": fb_chord,
            "quitHoldSeconds": round(hold_sec, 2),
            "overlayGrabMode": grab_mode,
            "faceLayoutMode": face_layout_mode,
            "buttonRemap": button_remap,
            "pauseGameOnOverlay": pause_game_on_overlay,
        }

    def set_gamepad_config(
        self,
        *,
        guide_chord: List[str] | None = None,
        fallback_enabled: bool | None = None,
        fallback_chord: List[str] | None = None,
        quit_hold_seconds: float | None = None,
        overlay_grab_mode: str | None = None,
        face_layout_mode: str | None = None,
        button_remap: Dict[str, str] | None = None,
        pause_game_on_overlay: bool | None = None,
    ) -> Dict[str, Any]:
        gp = self.data.setdefault("gamepad", {})
        if not isinstance(gp, dict):
            gp = {}
            self.data["gamepad"] = gp
        if guide_chord is not None:
            cleaned = [str(x).strip().lower() for x in guide_chord if str(x).strip()]
            gp["guideChord"] = cleaned or ["guide"]
        if fallback_enabled is not None:
            gp["fallbackEnabled"] = bool(fallback_enabled)
        if fallback_chord is not None:
            cleaned_fb = [str(x).strip().lower() for x in fallback_chord if str(x).strip()]
            gp["fallbackChord"] = cleaned_fb or ["select", "start"]
        if quit_hold_seconds is not None:
            gp["quitHoldSeconds"] = round(max(0.5, min(10.0, float(quit_hold_seconds))), 2)
        if overlay_grab_mode is not None and overlay_grab_mode in ("auto", "grab_only", "both"):
            gp["overlayGrabMode"] = overlay_grab_mode
        if face_layout_mode is not None and face_layout_mode in ("auto", "nintendo"):
            gp["faceLayoutMode"] = face_layout_mode
        if button_remap is not None:
            cleaned_map: Dict[str, str] = {}
            for k, v in button_remap.items():
                ks = str(k or "").strip().lower()
                vs = str(v or "").strip().lower()
                if ks and vs and ks != vs:
                    cleaned_map[ks] = vs
            gp["buttonRemap"] = cleaned_map
        if pause_game_on_overlay is not None:
            gp["pauseGameOnOverlay"] = bool(pause_game_on_overlay)
        self.save()
        return self.get_gamepad_config()

    def record_recent_launch(self, item_id: str) -> List[str]:
        if not item_id:
            return self.get_recent_launched_ids()
        cur = [x for x in self.get_recent_launched_ids() if x != item_id]
        cur.insert(0, item_id)
        self.ui["recentLaunchedIds"] = cur[:64]
        self.save()
        return self.ui["recentLaunchedIds"]

    # ---------------- Phase 2.2 Steam Silent Startup & Config Guard ----------------

    def get_steam_config(self) -> Dict[str, Any]:
        st = self.data.get("steam") if isinstance(self.data.get("steam"), dict) else {}
        start_silent = bool(st.get("startSteamSilentOnLaunch", True))
        consent = str(st.get("silentConfigConsent") or "").strip().lower()
        if consent not in ("accepted", "declined"):
            legacy_consent = str(self.ui.get("steamSilentConfigConsent") or "").strip().lower()
            if legacy_consent in ("accepted", "declined"):
                consent = legacy_consent
            elif bool(self.data.get("steam_silent_configured")):
                consent = "accepted"
            else:
                consent = "unset"
        return {
            "startSteamSilentOnLaunch": start_silent,
            "silentConfigConsent": consent,
        }

    def set_steam_config(
        self,
        *,
        start_steam_silent_on_launch: bool | None = None,
        silent_config_consent: str | None = None,
    ) -> Dict[str, Any]:
        st = self.data.setdefault("steam", {})
        if not isinstance(st, dict):
            st = {}
            self.data["steam"] = st
        if start_steam_silent_on_launch is not None:
            st["startSteamSilentOnLaunch"] = bool(start_steam_silent_on_launch)
        if silent_config_consent is not None and silent_config_consent in ("unset", "accepted", "declined"):
            st["silentConfigConsent"] = silent_config_consent
            if silent_config_consent == "accepted":
                self.data["steam_silent_configured"] = True
                self.ui["steamSilentConfigConsent"] = "accepted"
        self.save()
        return self.get_steam_config()



