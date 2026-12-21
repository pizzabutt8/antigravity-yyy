"""Sync cloud-managed Supabase image packs into studio.db so the existing video pipeline uses them automatically.

Reuses the existing private Supabase Storage bucket (`studio-state`, prefix `image_pack/cloud_packs/<pack_id>/<file>`)
and existing `image_indexer.py` heuristics/thumbnails. Never touches or deletes existing legacy image packs.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import httpx

from backend.config import IMAGE_PACK_DIR, SUPPORTED_IMAGE_EXTS
from backend.db import get_conn, utc_now
from backend.services.image_indexer import _build_thumbnail, _heuristic_metadata
from backend.services.minecraft_taxonomy import classify_minecraft_image_meta


def _sb_creds() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        return None
    return url, key


def _sb_headers(key: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def sync_cloud_image_packs_to_sqlite() -> dict[str, Any]:
    """Fetch cloud_image_packs + cloud_image_assets from Supabase Postgres and register local files in studio.db."""
    creds = _sb_creds()
    if not creds:
        return {"ok": False, "reason": "supabase_not_configured", "packs": 0, "added": 0, "disabled": 0}
    url, key = creds

    try:
        with httpx.Client(timeout=20.0) as client:
            pr = client.get(
                f"{url}/rest/v1/cloud_image_packs?select=id,name,category,enabled,description,image_count,updated_at",
                headers=_sb_headers(key),
            )
            if pr.status_code == 404:
                return {"ok": True, "packs": 0, "added": 0, "disabled": 0, "note": "cloud_image_packs table not created yet"}
            pr.raise_for_status()
            packs = pr.json() if isinstance(pr.json(), list) else []

            ar = client.get(
                f"{url}/rest/v1/cloud_image_assets?select=id,pack_id,file_name,storage_key,mime_type,file_size,file_hash,enabled",
                headers=_sb_headers(key),
            )
            assets = ar.json() if (not ar.is_error and isinstance(ar.json(), list)) else []
    except Exception as exc:
        print(f"[cloud_image_packs] sync fetch skipped: {exc}", flush=True)
        return {"ok": False, "reason": str(exc), "packs": 0, "added": 0, "disabled": 0}

    now = utc_now()
    pack_map = {str(p["id"]): p for p in packs}
    added = 0
    disabled_count = 0

    with get_conn() as conn:
        for p in packs:
            pid = str(p["id"])
            enabled = bool(p.get("enabled", True))
            if not enabled:
                disabled_count += 1
            status_val = "ready" if enabled else "disabled"
            folder = str(IMAGE_PACK_DIR / "cloud_packs" / pid)
            existing = conn.execute("SELECT id FROM image_packs WHERE id = ?", (pid,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE image_packs SET name = ?, status = ?, updated_at = ? WHERE id = ?",
                    (str(p.get("name") or pid), status_val, now, pid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO image_packs (id, name, source_type, folder_path, total_images, analyzed_images, status, created_at, updated_at)
                    VALUES (?, ?, 'upload', ?, 0, 0, ?, ?, ?)
                    """,
                    (pid, str(p.get("name") or pid), folder, status_val, now, now),
                )

        for a in assets:
            pid = str(a.get("pack_id") or "")
            storage_key = str(a.get("storage_key") or "").lstrip("/")
            if not pid or not storage_key.startswith("image_pack/"):
                continue
            rel = storage_key[len("image_pack/"):]
            local_path = IMAGE_PACK_DIR / rel
            if not local_path.exists():
                continue
            if local_path.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
                continue
            pack_enabled = bool((pack_map.get(pid) or {}).get("enabled", True)) and bool(a.get("enabled", True))
            if not pack_enabled:
                continue
            exists = conn.execute("SELECT id FROM image_assets WHERE file_path = ?", (str(local_path),)).fetchone()
            if exists:
                continue

            file_hash = str(a.get("file_hash") or "")
            if not file_hash:
                file_hash = hashlib.sha256(local_path.read_bytes()).hexdigest()[:24]
            try:
                thumb_path, w, h, is_trans = _build_thumbnail(local_path, file_hash)
            except Exception:
                thumb_path, w, h, is_trans = "", 0, 0, 0
            meta = _heuristic_metadata(local_path, IMAGE_PACK_DIR / "cloud_packs" / pid)
            mc_meta = classify_minecraft_image_meta(
                caption=str(meta.get("caption", "")),
                file_name=local_path.name,
                keywords=list(meta.get("keywords", [])),
            )
            asset_id = str(a.get("id") or f"cimg_{file_hash[:12]}")
            conn.execute(
                """
                INSERT OR IGNORE INTO image_assets (
                    id, pack_id, file_path, file_name, file_hash, file_size,
                    width, height, thumb_path, caption, emotions_json, keywords_json,
                    energy, asset_role, mc_category, is_transparent, analyzed, analysis_source, created_at
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'cloud_heuristic', ?)
                """,
                (
                    asset_id,
                    pid,
                    str(local_path),
                    local_path.name,
                    file_hash,
                    local_path.stat().st_size,
                    w,
                    h,
                    thumb_path,
                    meta.get("caption", local_path.stem),
                    json.dumps(meta.get("emotions", ["curious"])),
                    json.dumps(meta.get("keywords", [])),
                    meta.get("energy", "medium"),
                    mc_meta.get("asset_role", "other"),
                    mc_meta.get("mc_category", ""),
                    is_trans,
                    now,
                ),
            )
            added += 1

              # Refresh counts on cloud packs
        for pid in pack_map:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM image_assets WHERE pack_id = ?",
                (pid,),
            ).fetchone()[0]

            analyzed_cnt = conn.execute(
                "SELECT COUNT(*) FROM image_assets WHERE pack_id = ? AND analyzed = 1",
                (pid,),
            ).fetchone()[0]

            conn.execute(
                "UPDATE image_packs SET total_images = ?, analyzed_images = ?, updated_at = ? WHERE id = ?",
                (cnt, analyzed_cnt, now, pid),
            )

    print(
        f"[cloud_image_packs] Synced {len(packs)} cloud pack(s), "
        f"registered {added} new image(s), {disabled_count} disabled.",
        flush=True,
    )
    return {
        "ok": True,
        "packs": len(packs),
        "added": added,
        "disabled": disabled_count,
    }
