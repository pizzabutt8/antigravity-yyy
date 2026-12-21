"""Verified media download, integrity checking, and transparent-PNG detection helpers."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from PIL import Image

from backend.config import IMAGE_PACK_DIR, SUPPORTED_IMAGE_EXTS

BUCKET = "studio-state"
STREAM_BYTES = 256 * 1024


def _sb_creds() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        return None
    return url, key


def verify_image_file(path: Path, *, check_ext: bool = True) -> tuple[bool, int, int, bool, str]:
    """Validate that `path` exists, is non-empty, and decodes cleanly via Pillow.

    Returns (ok, width, height, has_transparent_bg, error_reason).
    """
    if not path.exists():
        return False, 0, 0, False, "file_missing"
    if check_ext and path.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
        return False, 0, 0, False, f"unsupported_ext:{path.suffix}"
    size = path.stat().st_size
    if size < 64:
        return False, 0, 0, False, f"file_too_small:{size}"
    try:
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im2:
            w, h = im2.size
            if w <= 0 or h <= 0:
                return False, 0, 0, False, "invalid_dimensions"
            is_trans = False
            if im2.mode in ("RGBA", "LA") or ("transparency" in im2.info):
                rgba = im2.convert("RGBA")
                pts = [
                    (min(2, w - 1), min(2, h - 1)),
                    (max(0, w - 3), min(2, h - 1)),
                    (min(2, w - 1), max(0, h - 3)),
                    (max(0, w - 3), max(0, h - 3)),
                    (w // 2, min(2, h - 1)),
                ]
                trans_corners = sum(1 for px, py in pts if rgba.getpixel((px, py))[3] < 200)
                is_trans = trans_corners >= 3
        return True, w, h, is_trans, ""
    except Exception as exc:
        return False, 0, 0, False, f"corrupt_image:{type(exc).__name__}:{str(exc)[:80]}"


def infer_storage_key_for_image(local_path: Path) -> str:
    """Derive `studio-state` Storage object key (`image_pack/...`) from a local path."""
    try:
        rel = local_path.resolve().relative_to(IMAGE_PACK_DIR.resolve()).as_posix()
        return f"image_pack/{rel}"
    except Exception:
        posix = local_path.as_posix()
        marker = "/image_pack/"
        if marker in posix:
            return "image_pack/" + posix.split(marker, 1)[1]
        return ""


def download_verified_image_from_supabase(
    local_path: Path,
    storage_key: str = "",
    *,
    retries: int = 3,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """Ensure `local_path` exists and is a valid decodable image; retry Supabase download if needed.

    Never silently swallows corrupt files. Deletes broken downloads so retries start clean.
    """
    ok, w, h, is_trans, reason = verify_image_file(local_path)
    if ok:
        return {
            "ok": True,
            "path": str(local_path),
            "downloaded": False,
            "width": w,
            "height": h,
            "is_transparent": is_trans,
            "source": "local_cache",
        }

    # If a corrupt/empty file sat locally, remove it before re-downloading
    if local_path.exists():
        print(f"[media_verifier] Removing invalid cached image {local_path.name} ({reason})", flush=True)
        local_path.unlink(missing_ok=True)

    creds = _sb_creds()
    if not creds:
        return {"ok": False, "path": str(local_path), "error": f"supabase_not_configured ({reason})"}
    url, key = creds
    obj_key = (storage_key or "").lstrip("/") or infer_storage_key_for_image(local_path)
    if not obj_key:
        return {"ok": False, "path": str(local_path), "error": f"unknown_storage_key ({reason})"}

    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    encoded = quote(obj_key, safe="/")
    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = local_path.with_suffix(local_path.suffix + ".dl.tmp")
    last_err = reason

    for attempt in range(1, max(1, retries) + 1):
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream("GET", f"{url}/storage/v1/object/{BUCKET}/{encoded}", headers=headers) as resp:
                    if resp.status_code == 404:
                        last_err = f"supabase_404:{obj_key}"
                        break
                    if resp.is_error:
                        last_err = f"supabase_http_{resp.status_code}:{obj_key}"
                        raise RuntimeError(last_err)
                    with open(tmp_path, "wb") as out:
                        for chunk in resp.iter_bytes(STREAM_BYTES):
                            if chunk:
                                out.write(chunk)
            ok2, w2, h2, is_trans2, r2 = verify_image_file(tmp_path, check_ext=False)
            if not ok2:
                tmp_path.unlink(missing_ok=True)
                last_err = f"downloaded_invalid:{r2}"
                raise RuntimeError(last_err)
            tmp_path.replace(local_path)
            print(f"[media_verifier] Downloaded & verified {obj_key} ({w2}x{h2}, alpha={is_trans2})", flush=True)
            return {
                "ok": True,
                "path": str(local_path),
                "downloaded": True,
                "width": w2,
                "height": h2,
                "is_transparent": is_trans2,
                "source": "supabase_storage",
                "storage_key": obj_key,
            }
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            last_err = str(exc)
            if attempt < retries:
                time.sleep(min(4.0, 0.8 * attempt))

    print(f"[media_verifier] FAILED downloading {obj_key}: {last_err}", flush=True)
    return {"ok": False, "path": str(local_path), "storage_key": obj_key, "error": last_err}
