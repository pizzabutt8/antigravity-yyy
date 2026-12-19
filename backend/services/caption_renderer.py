"""Standalone Qt DirectWrite+HarfBuzz overlay renderer for crisp Hindi Devanagari, Color Emojis, and Image Cards.

Invoked via subprocess by video_editor.py so Qt GUI thread runs cleanly and exits without leaking memory.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter, QPainterPath, QPen

# Cache decoded & scaled assets across beats so repeated character/meme images aren't decoded 5-15x
_IMAGE_CACHE: dict[str, tuple[QImage, bool]] = {}


def _draw_highlighted_caption(p: QPainter, beat: dict, width: int) -> None:
    caption_text = str(beat.get("caption_text", "")).strip()
    if not caption_text:
        return
    # Upper-case punchy Roman captions match reference YouTube Shorts style; preserve Devanagari as-is
    is_ascii = all(ord(ch) < 128 for ch in caption_text)
    display_text = caption_text.upper() if is_ascii else caption_text
    hw = str(beat.get("highlight_word") or "").strip().upper()
    if not hw:
        words = [w.strip(".,!?") for w in display_text.split() if len(w.strip(".,!?")) >= 3]
        hw = max(words, key=len) if words else ""

    cfont = QFont("Nirmala UI", 64 if is_ascii else 58)
    cfont.setBold(True)
    p.setFont(cfont)
    fm = p.fontMetrics()

    tokens = display_text.split()
    max_line_w = width - 130
    lines: list[list[str]] = []
    cur: list[str] = []
    for tok in tokens:
        cand = " ".join(cur + [tok])
        if cur and fm.horizontalAdvance(cand) > max_line_w:
            lines.append(cur)
            cur = [tok]
        else:
            cur.append(tok)
    if cur:
        lines.append(cur)
    lines = lines[:3]

    line_h = int(fm.height() * 1.15)
    total_h = len(lines) * line_h
    start_y = int(170 + max(0, (240 - total_h) / 2))

    for li, line_words in enumerate(lines):
        full_line = " ".join(line_words)
        line_w = fm.horizontalAdvance(full_line)
        x = (width - line_w) / 2.0
        y = start_y + li * line_h + fm.ascent()

        for wi, w in enumerate(line_words):
            word_draw = w + (" " if wi < len(line_words) - 1 else "")
            clean_w = w.strip(".,!?:;\"'").upper()
            is_hl = bool(hw and clean_w == hw.strip(".,!?:;\"'").upper())
            color = QColor(250, 204, 21, 255) if is_hl else QColor(255, 255, 255, 255)

            # Thick crisp black outline
            p.setPen(QColor(0, 0, 0, 245))
            for dx, dy in ((-5, -5), (5, -5), (-5, 5), (5, 5), (-5, 0), (5, 0), (0, -5), (0, 5)):
                p.drawText(int(x + dx), int(y + dy), w)
            p.setPen(color)
            p.drawText(int(x), int(y), w)
            x += fm.horizontalAdvance(word_draw)


def _qimage_has_transparent_bg(qimg: QImage) -> bool:
    if qimg.isNull() or not qimg.hasAlphaChannel():
        return False
    w, h = qimg.width(), qimg.height()
    # Sample corners & top-edge center to verify cutout PNG vs opaque rectangle with alpha channel
    pts = [(2, 2), (max(0, w - 3), 2), (2, max(0, h - 3)), (max(0, w - 3), max(0, h - 3)), (w // 2, 2)]
    trans_corners = sum(1 for px, py in pts if qimg.pixelColor(px, py).alpha() < 200)
    return trans_corners >= 3


def _load_scaled_asset(img_path: str, hint_transparent: bool) -> tuple[QImage | None, bool]:
    cached = _IMAGE_CACHE.get(img_path)
    if cached is not None:
        scaled, was_trans = cached
        return scaled, (hint_transparent or was_trans)
    if not img_path or not Path(img_path).exists():
        return None, False
    raw = QImage(img_path)
    if raw.isNull():
        return None, False
    is_trans = hint_transparent or _qimage_has_transparent_bg(raw)
    max_w, max_h = (880, 940) if is_trans else (860, 820)
    scaled = raw.scaled(max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    _IMAGE_CACHE[img_path] = (scaled, is_trans)
    return scaled, is_trans


def _render_single_beat(beat: dict, out_path: Path, out_w: int = 1080, out_h: int = 1920) -> None:
    width, height = 1080, 1920
    canvas = QImage(out_w, out_h, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(QColor(0, 0, 0, 0))

    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if out_w != width or out_h != height:
        p.scale(out_w / float(width), out_h / float(height))

    # 1. Top Bold Highlighted Hinglish/Hindi Caption
    _draw_highlighted_caption(p, beat, width)

    # 2. Expressive Reaction Emoji (subtle & clean on high-energy beats)
    emoji = str(beat.get("emoji", "")).strip()
    is_char = beat.get("asset_role") == "main_character"
    if emoji and not is_char:
        efont = QFont("Segoe UI Emoji", 74)
        p.setFont(efont)
        emoji_rect = QRectF(70, 420, width - 140, 115)
        p.drawText(emoji_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, emoji)

    # 3. Centered Visual Asset: Floating transparent sticker for Main Character cutouts OR crisp rounded card for scenes/memes
    img_path = str(beat.get("image_path", ""))
    scaled, transparent_cutout = _load_scaled_asset(img_path, bool(beat.get("is_transparent")))
    if scaled is not None:
        if transparent_cutout:
            max_h = 940
            sw, sh = scaled.width(), scaled.height()
            x = (width - sw) / 2.0
            y = 540 + (max_h - sh) / 2.0
            p.drawImage(int(x), int(y), scaled)
        else:
            max_h = 820
            sw, sh = scaled.width(), scaled.height()
            x = (width - sw) / 2.0
            y = 560 + (max_h - sh) / 2.0
            card_rect = QRectF(x, y, sw, sh)

            for pad, alpha in ((20, 48), (11, 80), (4, 115)):
                sh_path = QPainterPath()
                sh_path.addRoundedRect(card_rect.adjusted(-pad, -pad + 8, pad, pad + 8), 26, 26)
                p.fillPath(sh_path, QColor(0, 0, 0, alpha))

            clip = QPainterPath()
            clip.addRoundedRect(card_rect, 22, 22)
            p.save()
            p.setClipPath(clip)
            p.drawImage(int(x), int(y), scaled)
            p.restore()

            p.setPen(QPen(QColor(255, 255, 255, 200), 4))
            p.drawRoundedRect(card_rect, 22, 22)

    p.end()
    canvas.save(str(out_path), "PNG", 90)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Usage: caption_renderer.py <manifest.json> [width] [height]")
    manifest_path = Path(sys.argv[1])
    out_w = int(sys.argv[2]) if len(sys.argv) >= 3 else 1080
    out_h = int(sys.argv[3]) if len(sys.argv) >= 4 else 1920
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    _app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    for fp in (r"C:\Windows\Fonts\Nirmala.ttc", r"C:\Windows\Fonts\seguiemj.ttf"):
        if Path(fp).exists():
            QFontDatabase.addApplicationFont(fp)

    for job in manifest:
        _render_single_beat(job["beat"], Path(job["out_png"]), out_w=out_w, out_h=out_h)


if __name__ == "__main__":
    main()
