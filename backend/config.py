"""Global paths, tool resolution, and configuration helpers."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "studio.db"
IMAGE_PACK_DIR = DATA_DIR / "image_pack"
THUMB_CACHE_DIR = DATA_DIR / "thumb_cache"
GAMEPLAY_DIR = DATA_DIR / "gameplay"
AUDIO_DIR = DATA_DIR / "audio"
RENDERS_DIR = DATA_DIR / "renders"
TEMP_DIR = DATA_DIR / "temp"
SECRETS_KEY_PATH = DATA_DIR / ".studio_secret.key"
FRONTEND_DIST_DIR = BASE_DIR / "frontend" / "dist"

for _d in (
    DATA_DIR,
    IMAGE_PACK_DIR,
    THUMB_CACHE_DIR,
    GAMEPLAY_DIR,
    AUDIO_DIR,
    RENDERS_DIR,
    TEMP_DIR,
):
    _d.mkdir(parents=True, exist_ok=True)


def find_ffmpeg() -> str:
    """Locate ffmpeg executable on PATH or WinGet packages directory."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        winget_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_root.exists():
            for exe in winget_root.rglob("ffmpeg.exe"):
                return str(exe)
    return "ffmpeg"


def find_ffprobe() -> str:
    """Locate ffprobe executable on PATH or alongside ffmpeg."""
    found = shutil.which("ffprobe")
    if found:
        return found
    ffmpeg_path = Path(find_ffmpeg())
    candidate = ffmpeg_path.parent / "ffprobe.exe"
    if candidate.exists():
        return str(candidate)
    return "ffprobe"


def find_node() -> str:
    """Locate Node.js executable for yt-dlp JS runtime support."""
    found = shutil.which("node")
    if found:
        return found
    default_win = Path(r"C:\Program Files\nodejs\node.exe")
    if default_win.exists():
        return str(default_win)
    return "node"


FFMPEG_BIN = find_ffmpeg()
FFPROBE_BIN = find_ffprobe()
NODE_BIN = find_node()
PYTHON_BIN = sys.executable

DEFAULT_EXAMPLE_CHANNEL = "https://www.youtube.com/@catkincraft"
DEFAULT_CATEGORIES = [
    "Minecraft Mysteries",
    "Minecraft Lores",
    "Gaming Facts",
    "Shocking Experiments",
    "Horror Lore",
]
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}

EMOTION_PALETTE = [
    ("shocked", "😱", "surprised amazed jaw drop gasp viral shock"),
    ("curious", "🤔", "thinking wondering question mystery secret clue"),
    ("scared", "💀", "dead scary terrifying dark creepy trap danger"),
    ("crying", "😭", "sad crying disaster fail broken tragedy lag"),
    ("laughing", "😂", "funny comedy troll prank hilarious meme"),
    ("evil", "😈", "evil villain greedy revenge trap sinister"),
    ("cool", "😎", "smart overpowered pro genius epic winning"),
    ("angry", "😡", "mad rage furious frustrated banned"),
    ("money", "🤑", "rich cash billion million profit gold diamonds"),
    ("confused", "🤨", "weird suspicious strange glitch broken"),
    ("speechless", "😶", "awkward silent speechless stunned awkwardness"),
    ("pleading", "🙏", "insane impossible crazy unbelievable please"),
]
