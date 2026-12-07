"""Stock Fedora hero & background video codec fallback state machine (Phase 1.1).

Features:
- Ordered multi-candidate playback queue with automatic WebM/VP9 fallback
  (if an MP4/MKV/MOV fails on stock Fedora's `ffmpeg-free`, automatically falls
  back to any available `.webm` VP9/VP8 candidate before giving up to still art).
- Proactively prefers WebM/VP9 when QtMultimedia reports H.264/HEVC decoders absent
  and a `.webm` sibling exists.
- Guarantees that ANY unrecoverable video decode failure (Qt error, InvalidMedia,
  missing QtMultimedia module, or 3.5s frame-decode stall) ALWAYS transitions to
  static hero artwork AND displays a clear, unmissable on-screen note with the
  exact failed format/decoder error and graphical Fedora fix steps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence


VIDEO_EXTENSIONS = {".mp4", ".webm", ".mkv", ".mov", ".m4v", ".ogv"}
ANIMATED_IMAGE_EXTENSIONS = {".webp", ".gif", ".apng"}


def get_source_extension(path_or_url: str) -> str:
    s = str(path_or_url or "").strip().lower()
    if not s:
        return ""
    clean = s.split("?", 1)[0].split("#", 1)[0]
    return Path(clean).suffix


def is_video_source(path_or_url: str) -> bool:
    return get_source_extension(path_or_url) in VIDEO_EXTENSIONS


def is_animated_image_source(path_or_url: str) -> bool:
    return get_source_extension(path_or_url) in ANIMATED_IMAGE_EXTENSIONS


def infer_codec_hint(url: str, reason: str = "") -> str:
    ext = get_source_extension(url)
    low_r = (reason or "").lower()
    if "h264" in low_r or "h.264" in low_r or "avc" in low_r:
        return "H.264 / AVC"
    if "hevc" in low_r or "h265" in low_r or "h.265" in low_r:
        return "H.265 / HEVC"
    if "vp9" in low_r or "vp8" in low_r or ext == ".webm":
        return "WebM (VP8/VP9)"
    if ext in (".mp4", ".m4v", ".mov"):
        return "MP4 (H.264/HEVC)"
    if ext == ".mkv":
        return "Matroska (MKV)"
    return ext.lstrip(".").upper() or "Video"


def order_video_candidates(
    candidates: Sequence[str],
    *,
    h264_supported: Optional[bool] = None,
) -> List[str]:
    """Deduplicate valid video candidates; prefer WebM/VP9 first if H.264 is unavailable."""
    unique: List[str] = []
    seen = set()
    for raw in candidates:
        u = str(raw or "").strip()
        if not u or u in seen or not is_video_source(u):
            continue
        seen.add(u)
        unique.append(u)

    if len(unique) <= 1:
        return unique

    # If we know H.264 isn't supported on stock Fedora, move WebM/VP9 candidates ahead of MP4/MKV/MOV
    if h264_supported is False:
        webms = [u for u in unique if get_source_extension(u) == ".webm"]
        others = [u for u in unique if get_source_extension(u) != ".webm"]
        return webms + others

    return unique


@dataclass
class HeroVideoState:
    item_id: str = ""
    candidates: List[str] = field(default_factory=list)
    candidate_index: int = 0
    failed_attempts: List[str] = field(default_factory=list)
    fallback_active: bool = False
    used_webm_fallback: bool = False
    note: str = ""
    detail: str = ""
    note_dismissed: bool = False

    @property
    def video_url(self) -> str:
        if 0 <= self.candidate_index < len(self.candidates):
            return self.candidates[self.candidate_index]
        return ""

    def select_item(
        self,
        item_id: str,
        candidates: Sequence[str] | str,
        *,
        h264_supported: Optional[bool] = None,
    ) -> "HeroVideoState":
        if isinstance(candidates, str):
            raw_list = [candidates] if candidates else []
        else:
            raw_list = list(candidates)

        self.item_id = str(item_id or "")
        self.candidates = order_video_candidates(raw_list, h264_supported=h264_supported)
        self.candidate_index = 0
        self.failed_attempts = []
        self.fallback_active = False
        self.used_webm_fallback = False
        self.note = ""
        self.detail = ""
        self.note_dismissed = False
        return self

    @property
    def should_play_video(self) -> bool:
        return bool(self.video_url) and not self.fallback_active

    @property
    def show_fallback_note(self) -> bool:
        return bool(self.fallback_active and self.note and not self.note_dismissed)

    def mark_codec_failure(self, reason: str, item_id: Optional[str] = None) -> str:
        """Handle failure on current candidate.

        Returns:
          - "ignored": stale item_id or no active video
          - "switched_fallback": switched to next candidate (e.g. WebM/VP9 fallback)
          - "fell_back_to_still": all candidates failed; showing still hero art + on-screen note
        """
        if item_id is not None and item_id != self.item_id:
            return "ignored"
        cur_url = self.video_url
        if not cur_url or self.fallback_active:
            return "ignored"

        clean_reason = str(reason or "Unsupported video codec").strip()
        codec_hint = infer_codec_hint(cur_url, clean_reason)
        self.failed_attempts.append(f"{codec_hint}: {clean_reason}")

        # Try next fallback candidate (e.g. WebM/VP9 sibling) before giving up!
        if self.candidate_index + 1 < len(self.candidates):
            self.candidate_index += 1
            if get_source_extension(self.video_url) == ".webm":
                self.used_webm_fallback = True
            return "switched_fallback"

        self.fallback_active = True
        self.detail = f"{codec_hint} — {clean_reason}"
        self.note = (
            f"Hero video failed ({codec_hint}) — showing still artwork. "
            "WebM/VP9 plays natively on Fedora, or install RPM Fusion Free codecs via Discover."
        )
        self.note_dismissed = False
        return "fell_back_to_still"

    def dismiss_note(self) -> None:
        self.note_dismissed = True
