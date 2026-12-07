"""Deterministic unit tests for BuildSlateOS v0.6.0 (Phase 1.1 / BuildUI)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from buildui.backend.config_store import THEMES, ConfigStore
from buildui.backend.library_scanner import (
    FILTER_TABS,
    format_playtime,
    item_matches_filter,
    resolve_config_media_path,
    resolve_tab_items,
    scan_full_library,
)
from buildui.backend.vdf import parse_text_vdf, walk_vdf_ci
from buildui.bootstrap_core import (
    PHASE1_BUILD_TOOL_PACKAGES,
    PHASE1_RUNTIME_PACKAGES,
    classify_phase1_missing,
    compute_repoquery_download_bytes,
    format_bytes,
    parse_dnf_download_size,
)
from buildui.icons import DOCK_STOREFRONTS, build_dock_entries, render_svg_data_uri
from buildui.image_provider import (
    compute_aspect_crop_rect,
    compute_target_dimensions,
    make_circle_image_url,
    make_rounded_image_url,
    parse_mask_request,
)
from buildui.migrator import (
    initialize_fresh_profile,
    inspect_legacy_v05_profile,
    migrate_from_v05,
    should_prompt_migration,
)
from buildui.video_fallback import (
    HeroVideoState,
    is_animated_image_source,
    is_video_source,
    order_video_candidates,
)


class TestMigrationNonDestructive(unittest.TestCase):
    def test_v05_migration_copies_all_assets_and_leaves_originals_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy = base / "custom-launcher"
            buildui = base / "buildui"
            (legacy / "media").mkdir(parents=True)
            (legacy / "fonts").mkdir(parents=True)
            (legacy / "sounds").mkdir(parents=True)
            (legacy / "webapp-profile").mkdir(parents=True)
            (legacy / "cloud-profile-amazon-luna" / "Local Storage").mkdir(parents=True)

            legacy_media_file = legacy / "media" / "steam-1145360-hero.jpg"
            legacy_media_file.write_bytes(b"\xff\xd8\xffFAKEJPG")
            (legacy / "fonts" / "CustomHUD.ttf").write_bytes(b"TTFDATA")
            (legacy / "sounds" / "move.wav").write_bytes(b"RIFFWAVE")
            (legacy / "webapp-profile" / "Cookies").write_bytes(b"SQLITE_COOKIES")
            (legacy / "cloud-profile-amazon-luna" / "Local Storage" / "luna.ldb").write_bytes(b"LUNA_SESSION")
            (legacy / "gog_library.json").write_text(
                json.dumps({"games": [{"id": "1207658924", "title": "The Witcher 3"}]}),
                encoding="utf-8",
            )

            # Dangling Chromium SingletonLock symlink must be skipped safely without crashing copytree
            os.symlink("fedora-99999", legacy / "webapp-profile" / "SingletonLock")

            orig_cfg_obj = {
                "ui": {
                    "theme": "midnight",
                    "accentColor": "#ff6b6b",
                    "highlightColor": "#feca57",
                    "favs": ["steam-1145360"],
                },
                "media_overrides": {
                    "steam-1145360": {"hero": str(legacy_media_file.resolve())}
                },
            }
            orig_cfg_text = json.dumps(orig_cfg_obj, indent=2)
            legacy_cfg_path = legacy / "config.json"
            legacy_cfg_path.write_text(orig_cfg_text, encoding="utf-8")
            orig_mtime = legacy_cfg_path.stat().st_mtime_ns

            self.assertTrue(should_prompt_migration(buildui, legacy))
            inv = inspect_legacy_v05_profile(legacy)
            self.assertTrue(inv.has_config)
            self.assertEqual(inv.media_files, 1)
            self.assertEqual(inv.fonts_files, 1)
            self.assertEqual(inv.sounds_files, 1)
            self.assertIn("webapp-profile", inv.browser_profiles)
            self.assertIn("cloud-profile-amazon-luna", inv.browser_profiles)
            self.assertIn("gog_library.json", inv.storefront_files)

            result = migrate_from_v05(legacy, buildui)
            self.assertTrue(result["ok"])
            self.assertGreaterEqual(result["copied_files"], 6)
            self.assertFalse(should_prompt_migration(buildui, legacy))

            self.assertTrue((buildui / "media" / "steam-1145360-hero.jpg").is_file())
            self.assertTrue((buildui / "fonts" / "CustomHUD.ttf").is_file())
            self.assertTrue((buildui / "sounds" / "move.wav").is_file())
            self.assertTrue((buildui / "webapp-profile" / "Cookies").is_file())
            self.assertFalse((buildui / "webapp-profile" / "SingletonLock").exists())
            self.assertFalse((buildui / "webapp-profile" / "SingletonLock").is_symlink())
            self.assertTrue((buildui / "cloud-profile-amazon-luna" / "Local Storage" / "luna.ldb").is_file())
            self.assertTrue((buildui / "gog_library.json").is_file())

            # Verify copied config rewrote legacy path prefix ONLY in the new copy
            new_cfg = json.loads((buildui / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(new_cfg["ui"]["theme"], "midnight")
            rewritten_hero = new_cfg["media_overrides"]["steam-1145360"]["hero"]
            self.assertTrue(rewritten_hero.startswith(str(buildui.resolve())))
            self.assertNotIn("custom-launcher", rewritten_hero)

            # Verify ConfigStore reads v0.5.8 accentColor / highlightColor / favs
            store = ConfigStore(buildui)
            self.assertEqual(store.get_accent(), "#ff6b6b")
            self.assertEqual(store.get_accent2(), "#feca57")
            self.assertEqual(store.get_favorites(), ["steam-1145360"])

            # Verify original legacy config.json is 100% untouched (content + mtime)
            self.assertEqual(legacy_cfg_path.read_text(encoding="utf-8"), orig_cfg_text)
            self.assertEqual(legacy_cfg_path.stat().st_mtime_ns, orig_mtime)

    def test_start_fresh_leaves_legacy_untouched_and_disables_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy = base / "custom-launcher"
            buildui = base / "buildui"
            legacy.mkdir()
            (legacy / "config.json").write_text('{"ui": {"theme": "light"}}', encoding="utf-8")

            self.assertTrue(should_prompt_migration(buildui, legacy))
            res = initialize_fresh_profile(buildui)
            self.assertTrue(res["ok"])
            self.assertFalse(should_prompt_migration(buildui, legacy))
            fresh_cfg = json.loads((buildui / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(fresh_cfg["ui"]["theme"], "dark")
            self.assertEqual((legacy / "config.json").read_text(encoding="utf-8"), '{"ui": {"theme": "light"}}')


class TestLibraryScanner(unittest.TestCase):
    def test_scans_steam_playtime_artwork_webm_siblings_animated_webp_and_v058_favs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_home = base / "home"
            config_dir = fake_home / ".config" / "buildui"
            steam_root = fake_home / ".local" / "share" / "Steam"
            (steam_root / "steamapps").mkdir(parents=True)
            (steam_root / "userdata" / "1001" / "config").mkdir(parents=True)
            (steam_root / "appcache" / "librarycache" / "1145360").mkdir(parents=True)
            (config_dir / "media").mkdir(parents=True)

            (steam_root / "steamapps" / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{steam_root}"\n  }}\n}}\n',
                encoding="utf-8",
            )
            (steam_root / "steamapps" / "common" / "Hades").mkdir(parents=True)
            (steam_root / "steamapps" / "common" / "Hades" / "Hades.exe").write_bytes(b"MZ")
            (steam_root / "steamapps" / "appmanifest_1145360.acf").write_text(
                '"AppState"\n{\n  "appid" "1145360"\n  "name" "Hades"\n  "StateFlags" "4"\n  "installdir" "Hades"\n  "SizeOnDisk" "12000000"\n  "LastUpdated" "1700000000"\n}\n',
                encoding="utf-8",
            )
            (steam_root / "steamapps" / "appmanifest_999999.acf").write_text(
                '"AppState"\n{\n  "appid" "999999"\n  "name" "Ghost Game"\n  "StateFlags" "4"\n  "installdir" "MissingDir"\n}\n',
                encoding="utf-8",
            )
            (steam_root / "steamapps" / "appmanifest_1493710.acf").write_text(
                '"AppState"\n{\n  "appid" "1493710"\n  "name" "Proton Experimental"\n  "StateFlags" "4"\n}\n',
                encoding="utf-8",
            )
            (steam_root / "userdata" / "1001" / "config" / "localconfig.vdf").write_text(
                '"UserLocalConfigStore"\n{\n  "Software"\n  {\n    "Valve"\n    {\n      "Steam"\n      {\n        "apps"\n        {\n          "1145360"\n          {\n            "Playtime" "240"\n          }\n        }\n      }\n    }\n  }\n}\n',
                encoding="utf-8",
            )
            (steam_root / "appcache" / "librarycache" / "1145360" / "library_600x900.jpg").write_bytes(b"JPG")
            (steam_root / "appcache" / "librarycache" / "1145360" / "library_hero.jpg").write_bytes(b"HERO")
            # Both MP4 and WebM VP9 sibling exist for Hades
            (config_dir / "media" / "steam-1145360-hero.mp4").write_bytes(b"MP4")
            (config_dir / "media" / "steam-1145360-hero.webm").write_bytes(b"WEBM")
            # Animated WebP hero for custom game
            (config_dir / "media" / "custom-balatro-hero.webp").write_bytes(b"RIFFWEBP")

            epic_dir = fake_home / ".config" / "heroic" / "legendaryConfig" / "legendary"
            epic_dir.mkdir(parents=True)
            (epic_dir / "installed.json").write_text(
                json.dumps({"CelesteEpic": {"title": "Celeste", "install_path": "/games/celeste"}}),
                encoding="utf-8",
            )

            (config_dir / "gog_library.json").write_text(
                json.dumps({"games": [{"id": "1207658924", "title": "The Witcher 3", "installed": True}]}),
                encoding="utf-8",
            )

            cfg = {
                "ui": {"favs": ["steam-1145360"]},
                "hidden_ids": ["app-twitch"],
                "custom_games": [
                    {"id": "custom-balatro", "title": "Balatro", "type": "game", "path": "/games/balatro.sh"}
                ],
                "media_overrides": {
                    "custom-balatro": {"hero": "art/custom-balatro/hero"}
                },
            }

            items, counts = scan_full_library(
                config_dir,
                cfg,
                home=fake_home,
                steam_roots_override=[steam_root],
            )
            by_id = {it["id"]: it for it in items}

            self.assertIn("steam-1145360", by_id)
            self.assertNotIn("steam-999999", by_id)
            self.assertNotIn("steam-1493710", by_id)
            self.assertNotIn("app-twitch", by_id)
            self.assertIn("custom-balatro", by_id)

            hades = by_id["steam-1145360"]
            self.assertTrue(hades["favorite"])  # Read from v0.5.8 ui.favs!
            self.assertEqual(hades["playtimeMinutes"], 240)
            self.assertEqual(hades["playtimeLabel"], "4.0h played")
            self.assertTrue(hades["gridUrl"].startswith("file://"))
            self.assertTrue(hades["heroUrl"].startswith("file://"))
            self.assertTrue(hades["hasVideo"])
            self.assertEqual(len(hades["videoCandidates"]), 2)
            self.assertTrue(any(u.endswith(".webm") for u in hades["videoCandidates"]))
            self.assertTrue(any(u.endswith(".mp4") for u in hades["videoCandidates"]))

            balatro = by_id["custom-balatro"]
            self.assertTrue(balatro["heroUrl"].endswith("custom-balatro-hero.webp"))
            self.assertTrue(balatro["heroIsAnimated"])

            # Verify /api/local-file?path=... resolution
            encoded = "/api/local-file?path=" + urllib.parse.quote(str(config_dir / "media" / "steam-1145360-hero.mp4"))
            self.assertTrue(resolve_config_media_path(encoded, config_dir).endswith("steam-1145360-hero.mp4"))

            self.assertTrue(item_matches_filter(hades, "Steam"))
            self.assertTrue(item_matches_filter(hades, "Favorites"))
            self.assertTrue(item_matches_filter(hades, "Games"))
            self.assertFalse(item_matches_filter(hades, "Non-Steam"))
            self.assertEqual(format_playtime(45), "45m played")
            self.assertEqual(format_playtime(650), "11h played")

    def test_vdf_parser_handles_escaped_quotes_and_case_insensitive_walk(self) -> None:
        parsed = parse_text_vdf('"Root"\n{\n  "Title" "A \\"Quoted\\" Game"\n}\n')
        self.assertEqual(walk_vdf_ci(parsed, "root", "title"), 'A "Quoted" Game')

    def test_resolve_tab_items_matches_v058_steam_sort_not_playtime(self) -> None:
        items = [
            {"id": "steam-2", "title": "Balatro", "type": "game", "source": "Steam", "playtimeMinutes": 4800, "favorite": False, "sizeBytes": 120},
            {"id": "steam-1", "title": "Ballionaire", "type": "game", "source": "Steam", "playtimeMinutes": 60, "favorite": False, "sizeBytes": 900},
            {"id": "steam-3", "title": "Celeste", "type": "game", "source": "Steam", "playtimeMinutes": 1200, "favorite": True, "sizeBytes": 400},
        ]
        # Default Steam sort without overrides: favorites first, then alphabetical (NOT forced by playtime!)
        steam_default = resolve_tab_items(items, "Steam", {"ui": {"favs": ["steam-3"]}})
        self.assertEqual([it["title"] for it in steam_default], ["Celeste", "Balatro", "Ballionaire"])

        # Explicit v0.5.8 favs / cardOrder / tabSort overrides where Ballionaire comes before Balatro
        cfg_ordered = {"ui": {"cardOrder": {"row-main": ["steam-1", "steam-2", "steam-3"]}}}
        self.assertEqual([it["title"] for it in resolve_tab_items(items, "Steam", cfg_ordered)], ["Ballionaire", "Balatro", "Celeste"])

        cfg_size = {"ui": {"tabSort": {"steam": "size_on_disk"}}}
        self.assertEqual([it["title"] for it in resolve_tab_items(items, "Steam", cfg_size)], ["Ballionaire", "Celeste", "Balatro"])

        cfg_recent = {"ui": {"recentLaunchedIds": ["steam-1", "steam-2"], "favs": ["steam-3"]}}
        self.assertEqual([it["title"] for it in resolve_tab_items(items, "Recent", cfg_recent)], ["Celeste", "Ballionaire", "Balatro"])

        favs_sorted = resolve_tab_items(items, "Favorites", {"ui": {"favs": ["steam-3"]}})
        self.assertEqual([it["id"] for it in favs_sorted], ["steam-3"])


class TestHeroVideoFallbackAndWebM(unittest.TestCase):
    def test_mp4_failure_automatically_falls_back_to_webm_then_still_art_with_note(self) -> None:
        self.assertTrue(is_video_source("file:///tmp/hero.mp4"))
        self.assertTrue(is_video_source("file:///tmp/hero.webm?v=1"))
        self.assertFalse(is_video_source("file:///tmp/hero.jpg"))
        self.assertTrue(is_animated_image_source("file:///tmp/hero.webp"))
        self.assertTrue(is_animated_image_source("file:///tmp/hero.gif"))

        # When h264_supported=False, WebM/VP9 is prioritized first!
        ordered = order_video_candidates(
            ["file:///tmp/hades.mp4", "file:///tmp/hades.webm"],
            h264_supported=False,
        )
        self.assertEqual(ordered[0], "file:///tmp/hades.webm")

        # When MP4 is tried first and fails, state machine switches to WebM before giving up
        st = HeroVideoState()
        st.select_item(
            "steam-1145360",
            ["file:///tmp/hades.mp4", "file:///tmp/hades.webm"],
            h264_supported=True,
        )
        self.assertEqual(st.video_url, "file:///tmp/hades.mp4")
        self.assertTrue(st.should_play_video)

        # Stale item failure ignored
        self.assertEqual(st.mark_codec_failure("FormatError", item_id="steam-999"), "ignored")
        self.assertEqual(st.video_url, "file:///tmp/hades.mp4")

        # MP4 fails -> automatically switches to WebM/VP9 sibling!
        self.assertEqual(
            st.mark_codec_failure("H.264 decoder unavailable", item_id="steam-1145360"),
            "switched_fallback",
        )
        self.assertEqual(st.video_url, "file:///tmp/hades.webm")
        self.assertTrue(st.used_webm_fallback)
        self.assertTrue(st.should_play_video)
        self.assertFalse(st.fallback_active)

        # If WebM ALSO fails -> guaranteed still artwork + unmissable on-screen note
        self.assertEqual(
            st.mark_codec_failure("VP9 stream corrupt", item_id="steam-1145360"),
            "fell_back_to_still",
        )
        self.assertFalse(st.should_play_video)
        self.assertTrue(st.fallback_active)
        self.assertTrue(st.show_fallback_note)
        self.assertIn("WebM/VP9", st.note)
        self.assertIn("Discover", st.note)

        # Dismiss hides note while keeping video disabled for this item
        st.dismiss_note()
        self.assertFalse(st.show_fallback_note)
        self.assertFalse(st.should_play_video)

        # Selecting next game resets state cleanly
        st.select_item("steam-504230", ["file:///tmp/celeste.webm"])
        self.assertTrue(st.should_play_video)
        self.assertFalse(st.fallback_active)


class TestDockIconsAndBootstrap(unittest.TestCase):
    def test_exact_v058_dock_entries_and_top_icons_include_xmlns_and_two_tone_colors(self) -> None:
        entries = build_dock_entries("#00ffaa", "#ff3399")
        self.assertEqual(len(entries), len(DOCK_STOREFRONTS) + 2)
        ids = [e["id"] for e in entries]
        self.assertEqual(ids[-2:], ["addApp", "settings"])

        for entry in entries:
            uri = entry["iconUri"]
            self.assertTrue(uri.startswith("data:image/svg+xml;utf8,"), entry["id"])
            svg = urllib.parse.unquote(uri.split(",", 1)[1])
            self.assertIn('xmlns="http://www.w3.org/2000/svg"', svg, entry["id"])
            self.assertIn("#00ffaa", svg, entry["id"])
            self.assertIn("#ff3399", svg, entry["id"])
            if entry["id"] == "amazon":
                self.assertEqual(entry["iconSize"], 36)

        for top_id in ("top_controller", "top_audio_on", "top_audio_muted", "top_settings", "top_power"):
            uri = render_svg_data_uri(top_id, "#00ffaa", "#ff3399")
            self.assertTrue(uri.startswith("data:image/svg+xml;utf8,"), top_id)

        # Respects pinned items (circular app icons vs rounded game icons), sepBefore divider & dockStorefronts
        filtered = build_dock_entries(
            "#00ffaa",
            "#ff3399",
            enabled_storefronts=["steam", "gog"],
            pinned_items=[
                {"id": "app-plex", "title": "Plex", "type": "app", "initial": "P", "gridUrl": "file:///tmp/plex.png"},
                {"id": "steam-1145360", "title": "Hades", "type": "game", "initial": "H", "gridUrl": "file:///tmp/hades.jpg"},
            ],
        )
        self.assertEqual([e["id"] for e in filtered], ["app-plex", "steam-1145360", "steam", "gog", "addApp", "settings"])
        self.assertTrue(filtered[0]["iconUri"].startswith("image://buildui/circle?"))
        self.assertTrue(filtered[1]["iconUri"].startswith("image://buildui/rounded?"))
        self.assertFalse(filtered[0]["sepBefore"])
        self.assertFalse(filtered[1]["sepBefore"])
        self.assertTrue(filtered[2]["sepBefore"])
        self.assertFalse(filtered[3]["sepBefore"])

    def test_image_provider_mask_url_parsing_and_aspect_crop(self) -> None:
        c_url = make_circle_image_url("file:///tmp/plex icon.png", 54, 54)
        self.assertTrue(c_url.startswith("image://buildui/circle?"))
        spec_c = parse_mask_request(c_url.replace("image://buildui/", "", 1))
        self.assertEqual(spec_c["mode"], "circle")
        self.assertEqual(spec_c["src"], "file:///tmp/plex icon.png")
        self.assertEqual((spec_c["w"], spec_c["h"]), (54, 54))

        r_url = make_rounded_image_url("file:///tmp/balatro.jpg", 175, 262, 20)
        spec_r = parse_mask_request(r_url.replace("image://buildui/", "", 1))
        self.assertEqual(spec_r["mode"], "rounded")
        self.assertEqual((spec_r["w"], spec_r["h"], spec_r["r"]), (175, 262, 20))

        # High-DPI request scales radius proportionally
        out_w, out_h, scaled_r = compute_target_dimensions(175, 262, 20, 350, 524)
        self.assertEqual((out_w, out_h), (350, 524))
        self.assertAlmostEqual(scaled_r, 40.0)

        # Wide landscape art cropped cleanly for portrait 2:3 target
        cx, cy, cw, ch = compute_aspect_crop_rect(1920, 1080, 200, 300)
        self.assertEqual((cy, cw, ch), (0, 720, 1080))
        self.assertEqual(cx, 600)

    def test_bootstrap_zero_missing_skips_pkexec_and_splits_categories(self) -> None:
        all_runtime = [spec.rpm for spec in PHASE1_RUNTIME_PACKAGES]
        res_ok = classify_phase1_missing(all_runtime, need_build_tools=False)
        self.assertEqual(res_ok["all_missing"], [])

        res_split = classify_phase1_missing(["python3-pyside6"], need_build_tools=True)
        runtime_rpms = {s.rpm for s in res_split["runtime"]}
        build_rpms = {s.rpm for s in res_split["build_tools"]}
        self.assertIn("qt6-qtmultimedia", runtime_rpms)
        self.assertIn("qt6-qtsvg", runtime_rpms)
        self.assertIn("gcc-c++", build_rpms)
        self.assertTrue(runtime_rpms.isdisjoint(build_rpms))
        self.assertEqual(len(build_rpms), len(PHASE1_BUILD_TOOL_PACKAGES))

    def test_dnf_size_and_repoquery_parsers(self) -> None:
        dnf5 = parse_dnf_download_size(
            "Total size of inbound packages is 42 MiB. Need to download 18.5 MiB.\n"
            "After this operation, 120 MiB extra will be used."
        )
        self.assertEqual(dnf5["source"], "dnf5-summary")
        self.assertGreater(dnf5["download_bytes"], 18 * 1024 * 1024)
        self.assertIn("MB", str(dnf5["download_label"]))

        dnf4 = parse_dnf_download_size("Total download size: 12 M\nInstalled size: 48 M")
        self.assertEqual(dnf4["source"], "dnf4-summary")
        self.assertEqual(dnf4["download_bytes"], 12 * 1024 * 1024)

        rq_bytes, rq_cnt = compute_repoquery_download_bytes(
            "qt6-qtmultimedia\t5242880\nqt6-qtsvg\t1048576\npython3-pyside6\t9999999\n",
            installed_names={"python3-pyside6"},
        )
        self.assertEqual(rq_cnt, 2)
        self.assertEqual(rq_bytes, 6 * 1024 * 1024)
        self.assertEqual(format_bytes(0), "0 B (already cached locally)")


class TestConfigStoreAndQmlParity(unittest.TestCase):
    def test_config_store_reads_v058_layout_cards_background_and_cycles_themes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "ui": {
                            "theme": "dark",
                            "accentColor": "#22d3ee",
                            "highlightColor": "#c084fc",
                            "favs": ["steam-1145360"],
                            "layout": {"cardBaseHeight": 270, "cardGap": 24, "cardRadius": 20, "marginLeft": 140, "marginTop": 90},
                            "cards": {
                                "focusScale": 1.12,
                                "unfocusedDim": 0.55,
                                "focusBorderThickness": 4,
                                "focusBorderColor": "#6ee7ff",
                                "focusGlow": 24,
                            },
                            "widgets": {"showStatusIcons": True, "showClock": True, "clock24h": True, "showDate": True},
                            "hud": {
                                "heroInfo": {"x": 18, "y": -6, "fontSize": 60, "anchor": "top-left", "visible": True},
                                "topbar": {"x": 8, "y": 4, "visible": True},
                                "clock": {"x": -4, "y": 2, "fontSize": 22},
                                "dock": {"x": 0, "y": -10, "visible": True},
                            },
                            "audio": {"enableSfx": False, "enableMusic": False},
                            "background": {"mode": "video", "videoPath": "/tmp/bg.mp4", "dimmer": 52},
                            "topTabsHidden": ["epic"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            store = ConfigStore(Path(tmp))
            self.assertEqual(store.get_accent(), "#22d3ee")
            self.assertEqual(store.get_accent2(), "#c084fc")
            self.assertEqual(store.get_favorites(), ["steam-1145360"])

            lay = store.get_layout_metrics()
            self.assertEqual(lay["cardHeight"], 270)
            self.assertEqual(lay["cardWidth"], 180)
            self.assertEqual(lay["cardGap"], 24)
            self.assertEqual(lay["cardRadius"], 20)
            self.assertEqual(lay["marginLeft"], 140)
            self.assertEqual(lay["marginTop"], 90)
            self.assertAlmostEqual(lay["focusScale"], 1.12)
            self.assertAlmostEqual(lay["unfocusedDim"], 0.55)
            self.assertEqual(lay["focusBorderWidth"], 4)
            self.assertEqual(lay["focusBorderColor"], "#6ee7ff")
            self.assertEqual(lay["focusGlow"], 24)
            self.assertTrue(lay["showStatusIcons"])
            self.assertFalse(lay["showHeroMeta"])

            hud = store.get_hud_offsets()
            self.assertEqual(hud["heroInfo"]["x"], 18)
            self.assertEqual(hud["heroInfo"]["fontSize"], 60)
            self.assertEqual(hud["clock"]["fontSize"], 22)
            self.assertEqual(hud["dock"]["y"], -10)
            self.assertFalse(store.get_audio_enabled())
            store.set_audio_enabled(True)
            self.assertTrue(store.get_audio_enabled())

            bg = store.get_background_config()
            self.assertEqual(bg["mode"], "video")
            self.assertEqual(bg["videoPath"], "/tmp/bg.mp4")

            tabs = store.get_visible_top_tabs(list(FILTER_TABS))
            self.assertNotIn("Epic", tabs)

            seen = [store.get_theme_id()]
            for _ in range(len(THEMES)):
                seen.append(store.cycle_theme())
            self.assertEqual(set(seen), {"dark", "midnight", "black", "light"})

    def test_qml_files_enforce_v058_parity_and_safe_video_playback(self) -> None:
        qml_dir = ROOT / "buildui" / "qml"
        expected = {
            "Main.qml",
            "HeroBackdrop.qml",
            "HeroVideoLayer.qml",
            "TopBar.qml",
            "GameCard.qml",
            "DockBar.qml",
            "MigrationDialog.qml",
            "ItemDetailModal.qml",
            "AboutDialog.qml",
        }
        actual = {p.name for p in qml_dir.glob("*.qml")}
        self.assertTrue(expected.issubset(actual))

        for name in expected:
            txt = (qml_dir / name).read_text(encoding="utf-8")
            self.assertNotIn("QtGraphicalEffects", txt, name)
            self.assertNotIn("GaussianBlur", txt, name)
            self.assertNotIn("FastBlur", txt, name)
            if name == "HeroVideoLayer.qml":
                self.assertIn("import QtMultimedia", txt)
                # Ensure Phase 1 false-positive hasVideo bug cannot regress
                self.assertIn("pos > 150", txt)
                self.assertNotIn("onHasVideoChanged", txt)
            else:
                self.assertNotIn("import QtMultimedia", txt, f"{name} must NOT import QtMultimedia directly")

        # Phase 1.3 QML parity checks
        topbar_txt = (qml_dir / "TopBar.qml").read_text(encoding="utf-8")
        self.assertIn("revealed && shell.topbarHudVisible", topbar_txt)
        self.assertIn("shell.marginLeft", topbar_txt)
        self.assertIn("shell.clockFontSize", topbar_txt)
        self.assertIn("shell.controllerConnected", topbar_txt)
        self.assertIn("shell.toggleAudioEnabled()", topbar_txt)
        self.assertIn("width: 45", topbar_txt)
        self.assertIn("height: 38", topbar_txt)
        self.assertNotIn("topThemeIconUri", topbar_txt)

        dock_txt = (qml_dir / "DockBar.qml").read_text(encoding="utf-8")
        self.assertIn("sepBefore", dock_txt)
        self.assertIn("radius: btnCircle.radius", dock_txt)
        self.assertNotIn("isActiveFilter", dock_txt)

        card_txt = (qml_dir / "GameCard.qml").read_text(encoding="utf-8")
        self.assertIn("shell.maskedRoundedUrl", card_txt)
        self.assertIn("shell.focusBorderColor", card_txt)
        self.assertNotIn("anchors.margins: -5", card_txt)

        main_txt = (qml_dir / "Main.qml").read_text(encoding="utf-8")
        self.assertIn("scale: win.menuActive ? 0.92 : 1.0", main_txt)
        self.assertIn("anchors.verticalCenter: parent.verticalCenter", main_txt)
        self.assertIn("shell.showHeroVideoFallbackNote", main_txt)
        self.assertIn("shell.heroHudX", main_txt)
        self.assertIn("shell.heroFontSize", main_txt)
        self.assertIn("shell.dockHudY", main_txt)

        hero_txt = (qml_dir / "HeroBackdrop.qml").read_text(encoding="utf-8")
        self.assertIn("AnimatedImage", hero_txt)


if __name__ == "__main__":
    unittest.main()
