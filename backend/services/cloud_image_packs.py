"""Sync cloud-managed Supabase image packs into studio.db with verified downloads & strict 3-category roles.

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
from backend.services.media_verifier import download_verified_image_from_supabase
from backend.services.minecraft_taxonomy import classify_minecraft_image_meta


def _sb_creds() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        return None
    return url, key


def _sb_headers(key: str) -> dict[str, str]:
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _role_from_pack_category(pack_category: str, pack_name: str, file_name: str, heuristic_role: str) -> str:
    """Strictly map uploaded pack category/name into the 3 supported visual categories."""
    cat = (pack_category or "").strip().lower()
    pname = (pack_name or "").strip().lower()
    fname = (file_name or "").strip().lower()

    if cat in ("characters", "character", "main_character") or any(
        tok in pname for tok in ("main character", "main_character", "avatar", "character pack", "my character")
    ):
        return "main_character"
    if cat in ("memes", "meme", "reactions", "reaction") or any(
        tok in pname for tok in ("meme", "reaction")
    ):
        return "meme_reaction"
    if any(tok in fname for tok in ("main_char", "character_", "avatar_", "hero_pose")):
        return "main_character"
    if heuristic_role in ("main_character", "meme_reaction", "minecraft_entity", "minecraft_scene"):
        return heuristic_role
    return "minecraft_scene" if any(tok in fname for tok in ("room", "tower", "cave", "base", "city", "castle", "village", "biome", "temple", "door", "portal", "nether", "end", "house")) else "minecraft_entity"


def sync_cloud_image_packs_to_sqlite(*, download_missing: bool = True) -> dict[str, Any]:
    """Fetch cloud_image_packs + cloud_image_assets from Supabase Postgres, download verified images, and register in studio.db."""
    creds = _sb_creds()
    if not creds:
        return {"ok": False, "reason": "supabase_not_configured", "packs": 0, "added": 0, "downloaded": 0, "failed": 0, "disabled": 0}
    url, key = creds

    try:
        with httpx.Client(timeout=20.0) as client:
            pr = client.get(
                f"{url}/rest/v1/cloud_image_packs?select=id,name,category,enabled,description,image_count,updated_at",
                headers=_sb_headers(key),
            )
            if pr.status_code == 404:
                return {"ok": True, "packs": 0, "added": 0, "downloaded": 0, "failed": 0, "disabled": 0, "note": "cloud_image_packs table not created yet"}
            pr.raise_for_status()
            packs = pr.json() if isinstance(pr.json(), list) else []

            ar = client.get(
                f"{url}/rest/v1/cloud_image_assets?select=id,pack_id,file_name,storage_key,mime_type,file_size,file_hash,enabled",
                headers=_sb_headers(key),
            )
            assets = ar.json() if (not ar.is_error and isinstance(ar.json(), list)) else []
    except Exception as exc:
        print(f"[cloud_image_packs] sync fetch skipped: {exc}", flush=True)
        return {"ok": False, "reason": str(exc), "packs": 0, "added": 0, "downloaded": 0, "failed": 0, "disabled": 0}

    now = utc_now()
    pack_map = {str(p["id"]): p for p in packs}
    added = 0
    updated_roles = 0
    downloaded = 0
    failed = 0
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
            pack_info = pack_map.get(pid) or {}
            pack_enabled = bool(pack_info.get("enabled", True)) and bool(a.get("enabled", True))
            rel = storage_key[len("image_pack/"):]
            local_path = IMAGE_PACK_DIR / rel
            if not pack_enabled:
                # Ensure disabled individual cloud images are removed from active SQLite pool
                conn.execute("DELETE FROM image_assets WHERE file_path = ?", (str(local_path),))
                continue

            if local_path.suffix.lower() not in SUPPORTED_IMAGE_EXTS:
                continue

            if download_missing or not local_path.exists():
                dl = download_verified_image_from_supabase(local_path, storage_key=storage_key, retries=3)
                if not dl.get("ok"):
                    failed += 1
                    print(f"[cloud_image_packs] Skipping failed image {storage_key}: {dl.get('error')}", flush=True)
                    continue
                if dl.get("downloaded"):
                    downloaded += 1
                is_trans = 1 if dl.get("is_transparent") else 0
                w = int(dl.get("width") or 0)
                h = int(dl.get("height") or 0)
            else:
                if not local_path.exists():
                    continue
                is_trans = 0
                w = 0
                h = 0

            meta = _heuristic_metadata(local_path, IMAGE_PACK_DIR / "cloud_packs" / pid)
            mc_meta = classify_minecraft_image_meta(
                caption=str(meta.get("caption", "")),
                file_name=local_path.name,
                keywords=list(meta.get("keywords", [])),
            )
            strict_role = _role_from_pack_category(
                str(pack_info.get("category") or ""),
                str(pack_info.get("name") or ""),
                local_path.name,
                str(mc_meta.get("asset_role") or "other"),
            )

            exists = conn.execute("SELECT id, asset_role, is_transparent FROM image_assets WHERE file_path = ?", (str(local_path),)).fetchone()
            if exists:
                if exists["asset_role"] != strict_role or (is_trans and not exists["is_transparent"]):
                    conn.execute(
                        "UPDATE image_assets SET asset_role = ?, is_transparent = ? WHERE id = ?",
                        (strict_role, max(int(exists["is_transparent"] or 0), is_trans), exists["id"]),
                    )
                    updated_roles += 1
                continue

            file_hash = str(a.get("file_hash") or "")
            if not file_hash:
                file_hash = hashlib.sha256(local_path.read_bytes()).hexdigest()[:24]
            try:
                thumb_path, tw, th, t_trans = _build_thumbnail(local_path, file_hash)
                w = tw or w
                h = th or h
                is_trans = max(is_trans, int(t_trans or 0))
            except Exception:
                thumb_path = ""

            asset_id = str(a.get("id") or f"cimg_{file_hash[:12]}")
            conn.execute(
                """
                INSERT OR IGNORE INTO image_assets (
                    id, pack_id, file_path, file_name, file_hash, file_size,
                    width, height, thumb_path, caption, emotions_json, keywords_json,
                    energy, asset_role, mc_category, is_transparent, analyzed, analysis_source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'cloud_heuristic', ?)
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
                    json.dumps(mc_meta.get("keywords") or meta.get("keywords", [])),
                    meta.get("energy", "medium"),
                    strict_role,
                    mc_meta.get("mc_category", ""),
                    is_trans,
                    now,
                ),
            )
            added += 1

        # Refresh counts on cloud packs
        for pid in pack_map:
            cnt = conn.execute("SELECT COUNT(*) FROM image_assets WHERE pack_id = ?", (pid,)).fetchone()[0]
            analyzed_cnt = conn.execute("SELECT COUNT(*) FROM image_assets WHERE pack_id = ? AND analyzed = 1", (pid,)).fetchone()[0]
            conn.execute(
                "UPDATE image_packs SET total_images = ?, analyzed_images = ?, updated_at = ? WHERE id = ?",
                (cnt, analyzed_cnt, now, pid),
            )

    print(
        f"[cloud_image_packs] Synced {len(packs)} cloud pack(s): "
        f"{added} added, {downloaded} downloaded, {updated_roles} role-fixed, {failed} failed, {disabled_count} disabled.",
        flush=True,
    )
    return {
        "ok": True,
        "packs": len(packs),
        "added": added,
        "downloaded": downloaded,
        "updated_roles": updated_roles,
        "failed": failed,
        "disabled": disabled_count,
    }
