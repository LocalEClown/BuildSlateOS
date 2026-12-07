"""High-DPI circular & rounded-rectangle artwork masking for BuildUI (Qt 6 QQuickImageProvider).

Qt Quick's `Rectangle { clip: true; radius: R }` clips ONLY to the axis-aligned
bounding box, leaving square 90-degree corners on images. This provider performs
hardware-neutral, off-thread `QPainter` + `QPainterPath` masking once per image
so pinned dock apps are true circles and game cards match `ui.layout.cardRadius`
with zero blur shaders and zero extra Fedora dependencies.
"""

from __future__ import annotations

import hashlib
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .paths import safe_log_error


def make_circle_image_url(raw_url: str, width: int = 54, height: int = 54) -> str:
    """Wrap a cover/icon URL in the `image://buildui/circle` provider URI."""
    s = str(raw_url or "").strip()
    if not s or s.startswith("image://"):
        return s
    w = max(8, int(width or 54))
    h = max(8, int(height or 54))
    return f"image://buildui/circle?src={urllib.parse.quote(s, safe='')}&w={w}&h={h}"


def make_rounded_image_url(raw_url: str, width: int, height: int, radius: int) -> str:
    """Wrap a cover/tile URL in the `image://buildui/rounded` provider URI."""
    s = str(raw_url or "").strip()
    if not s or s.startswith("image://"):
        return s
    w = max(8, int(width or 175))
    h = max(8, int(height or 262))
    r = max(0, int(radius or 0))
    return f"image://buildui/rounded?src={urllib.parse.quote(s, safe='')}&w={w}&h={h}&r={r}"


def parse_mask_request(id_str: str) -> Dict[str, Any]:
    """Parse `circle?src=...&w=54&h=54` or `rounded?src=...&w=175&h=262&r=20`."""
    raw = str(id_str or "").lstrip("/")
    if "?" in raw:
        mode, query = raw.split("?", 1)
    else:
        mode, query = raw, ""
    qs = urllib.parse.parse_qs(query, keep_blank_values=False)

    def _int(key: str, default: int) -> int:
        try:
            return int(float((qs.get(key) or [default])[0]))
        except Exception:
            return default

    src = str((qs.get("src") or [""])[0] or "").strip()
    return {
        "mode": mode.strip().lower() or "rounded",
        "src": src,
        "w": max(8, _int("w", 175)),
        "h": max(8, _int("h", 262)),
        "r": max(0, _int("r", 14)),
    }


def compute_target_dimensions(
    base_w: int,
    base_h: int,
    base_r: int,
    req_w: int = 0,
    req_h: int = 0,
) -> Tuple[int, int, float]:
    """Scale pixel output & corner radius proportionally to `sourceSize`."""
    out_w = req_w if req_w > 0 else base_w
    out_h = req_h if req_h > 0 else base_h
    scale = min(out_w / max(1, base_w), out_h / max(1, base_h))
    scaled_r = max(0.0, float(base_r) * scale)
    return out_w, out_h, scaled_r


def compute_aspect_crop_rect(src_w: int, src_h: int, dst_w: int, dst_h: int) -> Tuple[int, int, int, int]:
    """Compute center-crop source rectangle matching `Image.PreserveAspectCrop`."""
    if src_w <= 0 or src_h <= 0 or dst_w <= 0 or dst_h <= 0:
        return (0, 0, max(1, src_w), max(1, src_h))
    src_ratio = src_w / float(src_h)
    dst_ratio = dst_w / float(dst_h)
    if src_ratio > dst_ratio:
        crop_h = src_h
        crop_w = max(1, int(round(src_h * dst_ratio)))
        x = max(0, (src_w - crop_w) // 2)
        y = 0
    else:
        crop_w = src_w
        crop_h = max(1, int(round(src_w / dst_ratio)))
        x = 0
        y = max(0, (src_h - crop_h) // 2)
    return (x, y, crop_w, crop_h)


try:
    from PySide6.QtCore import QByteArray, QRect, QRectF, QSize, Qt  # type: ignore
    from PySide6.QtGui import QImage, QImageReader, QPainter, QPainterPath  # type: ignore
    from PySide6.QtQml import QQmlImageProviderBase  # type: ignore
    from PySide6.QtQuick import QQuickImageProvider  # type: ignore

    _REMOTE_CACHE_DIR = Path(tempfile.gettempdir()) / "buildui-art-cache"

    def _load_qimage_from_source(src: str, logger: Optional[Any] = None) -> QImage:
        if not src:
            return QImage()

        if src.startswith("data:image/svg+xml"):
            try:
                from PySide6.QtSvg import QSvgRenderer  # type: ignore

                if ";base64," in src:
                    import base64

                    svg_bytes = base64.b64decode(src.split(";base64,", 1)[1])
                elif "," in src:
                    svg_bytes = urllib.parse.unquote(src.split(",", 1)[1]).encode("utf-8")
                else:
                    svg_bytes = b""
                if svg_bytes:
                    renderer = QSvgRenderer(QByteArray(svg_bytes))
                    if renderer.isValid():
                        img = QImage(256, 256, QImage.Format.Format_ARGB32_Premultiplied)
                        img.fill(Qt.GlobalColor.transparent)
                        p = QPainter(img)
                        try:
                            renderer.render(p)
                        finally:
                            p.end()
                        return img
            except Exception as exc:
                safe_log_error(logger, "IMAGE_ERROR", "Failed to render inline SVG data URI", exc)
                return QImage()

        local_path = ""
        if src.startswith("file://"):
            local_path = urllib.parse.unquote(urllib.parse.urlparse(src).path)
        elif src.startswith(("http://", "https://")):
            try:
                _REMOTE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                key = hashlib.sha256(src.encode("utf-8")).hexdigest()[:24]
                ext = Path(urllib.parse.urlparse(src).path).suffix.lower()
                if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"):
                    ext = ".img"
                cached = _REMOTE_CACHE_DIR / f"{key}{ext}"
                if not cached.is_file() or cached.stat().st_size == 0:
                    req = urllib.request.Request(
                        src,
                        headers={"User-Agent": "BuildSlateOS/0.6.0"},
                    )
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        data = resp.read(16 * 1024 * 1024)
                    if data:
                        tmp = cached.with_suffix(".tmp")
                        tmp.write_bytes(data)
                        tmp.replace(cached)
                if cached.is_file():
                    local_path = str(cached)
            except Exception as exc:
                safe_log_error(logger, "IMAGE_ERROR", f"Failed to fetch remote artwork {src[:120]}", exc)
                return QImage()
        else:
            local_path = src

        if not local_path or not Path(local_path).is_file():
            return QImage()

        try:
            reader = QImageReader(local_path)
            reader.setAutoTransform(True)
            img = reader.read()
            if img.isNull():
                img = QImage(local_path)
            if img.isNull():
                safe_log_error(logger, "IMAGE_ERROR", f"Qt failed to decode image '{local_path}': {reader.errorString()}")
            return img
        except Exception as exc:
            safe_log_error(logger, "IMAGE_ERROR", f"Exception reading image '{local_path}'", exc)
            return QImage()

    def mask_qimage(
        src_image: QImage,
        out_w: int,
        out_h: int,
        radius: float,
        *,
        circle: bool = False,
        logger: Optional[Any] = None,
    ) -> QImage:
        """Center-crop and anti-alias clip `src_image` to a circle or rounded rect."""
        if src_image.isNull() or out_w <= 0 or out_h <= 0:
            return QImage()

        try:
            out = QImage(out_w, out_h, QImage.Format.Format_ARGB32_Premultiplied)
            out.fill(Qt.GlobalColor.transparent)

            cx, cy, cw, ch = compute_aspect_crop_rect(src_image.width(), src_image.height(), out_w, out_h)
            painter = QPainter(out)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

                clip_path = QPainterPath()
                target_rect = QRectF(0.0, 0.0, float(out_w), float(out_h))
                if circle:
                    clip_path.addEllipse(target_rect)
                else:
                    r = min(float(radius), min(out_w, out_h) / 2.0)
                    if r > 0.0:
                        clip_path.addRoundedRect(target_rect, r, r)
                    else:
                        clip_path.addRect(target_rect)

                painter.setClipPath(clip_path)
                painter.drawImage(
                    QRect(0, 0, out_w, out_h),
                    src_image,
                    QRect(cx, cy, cw, ch),
                )
            finally:
                painter.end()
            return out
        except Exception as exc:
            safe_log_error(logger, "IMAGE_ERROR", f"Failed to mask image ({out_w}x{out_h})", exc)
            return QImage()

    class BuildUIImageProvider(QQuickImageProvider):
        """Asynchronous Qt 6 image provider applying exact circle/rounded clipping."""

        def __init__(self, logger: Optional[Any] = None) -> None:
            self._logger = logger
            try:
                super().__init__(
                    QQmlImageProviderBase.ImageType.Image,
                    QQmlImageProviderBase.Flag.ForceAsynchronousImageLoading,
                )
            except Exception:
                super().__init__(QQuickImageProvider.Image)

        def requestImage(self, id_str: str, size: QSize, requestedSize: QSize) -> QImage:
            try:
                spec = parse_mask_request(id_str)
                src_img = _load_qimage_from_source(spec["src"], logger=self._logger)
                if src_img.isNull():
                    return QImage()

                req_w = requestedSize.width() if requestedSize is not None and requestedSize.isValid() else 0
                req_h = requestedSize.height() if requestedSize is not None and requestedSize.isValid() else 0
                out_w, out_h, scaled_r = compute_target_dimensions(
                    spec["w"],
                    spec["h"],
                    spec["r"],
                    req_w,
                    req_h,
                )
                masked = mask_qimage(
                    src_img,
                    out_w,
                    out_h,
                    scaled_r,
                    circle=(spec["mode"] == "circle"),
                    logger=self._logger,
                )
                if size is not None and not masked.isNull():
                    size.setWidth(masked.width())
                    size.setHeight(masked.height())
                return masked
            except Exception as exc:
                safe_log_error(self._logger, "IMAGE_ERROR", f"requestImage failed for '{id_str[:120]}'", exc)
                return QImage()

except Exception:
    # Allows pure logic tests on headless environments without PySide6 installed
    BuildUIImageProvider = None  # type: ignore
