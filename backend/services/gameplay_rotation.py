"""Persistent Background Gameplay Rotation Manager (Supabase Postgres + SQLite fallback).

Guarantees:
1. Uses ALL valid uploaded gameplay videos (not stuck on a single is_active=1 clip).
2. Randomized shuffle-bag cycle: no clip repeats until every available clip has been used.
3. Persists cycle state (`cycle_number`, `queue_json`, `used_ids_json`, `last_gameplay_id`)
   in Supabase Postgres using optimistic version locking so concurrent GitHub Actions runs
   don't pick the same background clip unnecessarily.
4. Skips missing, deleted, or corrupted videos automatically.
5. Works with 1 video, many videos, Supabase Storage clips, and Google Drive clips.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
from pathlib import Path
from typing import Any

import httpx

from backend.config import FFPROBE_BIN, SUPPORTED_VIDEO_EXTS
from backend.db import get_conn, utc_now

ROTATION_TABLE = "gameplay_rotation_state"
ROTATION_ROW_ID = "default"


def _sb_creds() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key or not url.startswith("https://"):
        return None
    return url, key


def _sb_headers(key: str, prefer: str = "") -> dict[str, str]:
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer:
        h["Prefer"] = prefer
    return h


def _ensure_sqlite_table() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gameplay_rotation_state (
                id TEXT PRIMARY KEY,
                cycle_number INTEGER NOT NULL DEFAULT 1,
                queue_json TEXT NOT NULL DEFAULT '[]',
                used_ids_json TEXT NOT NULL DEFAULT '[]',
                last_gameplay_id TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO gameplay_rotation_state
            (id, cycle_number, queue_json, used_ids_json, last_gameplay_id, version, updated_at)
            VALUES ('default', 1, '[]', '[]', '', 0, ?)
            """,
            (utc_now(),),
        )


def _load_rotation_state() -> tuple[dict[str, Any], str]:
    creds = _sb_creds()
    if creds:
        url, key = creds
        try:
            r = httpx.get(
                f"{url}/rest/v1/{ROTATION_TABLE}?id=eq.{ROTATION_ROW_ID}&select=*",
                headers=_sb_headers(key),
                timeout=15.0,
            )
            if r.status_code == 200:
                rows = r.json()
                if isinstance(rows, list) and rows:
                    row = rows[0]
                    return {
                        "cycle_number": int(row.get("cycle_number") or 1),
                        "queue": _parse_list(row.get("queue_json")),
                        "used_ids": _parse_list(row.get("used_ids_json")),
                        "last_gameplay_id": str(row.get("last_gameplay_id") or ""),
                        "version": int(row.get("version") or 0),
                    }, "supabase"
                # Seed default row if empty
                seed = {
                    "id": ROTATION_ROW_ID,
                    "cycle_number": 1,
                    "queue_json": "[]",
                    "used_ids_json": "[]",
                    "last_gameplay_id": "",
                    "version": 0,
                    "updated_at": utc_now(),
                }
                httpx.post(
                    f"{url}/rest/v1/{ROTATION_TABLE}",
                    headers=_sb_headers(key, "resolution=merge-duplicates,return=minimal"),
                    json=seed,
                    timeout=15.0,
                )
                return {
                    "cycle_number": 1,
                    "queue": [],
                    "used_ids": [],
                    "last_gameplay_id": "",
                    "version": 0,
                }, "supabase"
        except Exception as exc:
            print(f"[gameplay_rotation] Supabase read fallback to SQLite: {exc}", flush=True)

    _ensure_sqlite_table()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM gameplay_rotation_state WHERE id = ?", (ROTATION_ROW_ID,)).fetchone()
    if not row:
        return {"cycle_number": 1, "queue": [], "used_ids": [], "last_gameplay_id": "", "version": 0}, "sqlite"
    return {
        "cycle_number": int(row["cycle_number"] or 1),
        "queue": _parse_list(row["queue_json"]),
        "used_ids": _parse_list(row["used_ids_json"]),
        "last_gameplay_id": str(row["last_gameplay_id"] or ""),
        "version": int(row["version"] or 0),
    }, "sqlite"


def _save_rotation_state(state: dict[str, Any], expected_version: int, backend: str) -> bool:
    now = utc_now()
    payload = {
        "cycle_number": int(state["cycle_number"]),
        "queue_json": json.dumps(state["queue"]),
        "used_ids_json": json.dumps(state["used_ids"]),
        "last_gameplay_id": str(state.get("last_gameplay_id") or ""),
        "version": expected_version + 1,
        "updated_at": now,
    }
    if backend == "supabase":
        creds = _sb_creds()
        if not creds:
            return False
        url, key = creds
        try:
            r = httpx.patch(
                f"{url}/rest/v1/{ROTATION_TABLE}?id=eq.{ROTATION_ROW_ID}&version=eq.{expected_version}",
                headers=_sb_headers(key, "return=representation"),
                json=payload,
                timeout=15.0,
            )
            if r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == 1:
                return True
            return False
        except Exception as exc:
            print(f"[gameplay_rotation] Supabase optimistic update failed: {exc}", flush=True)
            return False

    _ensure_sqlite_table()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE gameplay_rotation_state
            SET cycle_number = ?, queue_json = ?, used_ids_json = ?, last_gameplay_id = ?, version = ?, updated_at = ?
            WHERE id = ? AND version = ?
            """,
            (
                payload["cycle_number"],
                payload["queue_json"],
                payload["used_ids_json"],
                payload["last_gameplay_id"],
                payload["version"],
                now,
                ROTATION_ROW_ID,
                expected_version,
            ),
        )
        return cur.rowcount == 1


def _parse_list(raw: Any) -> list[str]:
    try:
        val = json.loads(raw) if isinstance(raw, str) else raw
        return [str(x) for x in val if x] if isinstance(val, list) else []
    except Exception:
        return []


def verify_video_file(video_path: Path) -> tuple[bool, float, str]:
    """Validate gameplay video exists, is non-empty, and has a decodable video stream via ffprobe."""
    if not video_path.exists():
        return False, 0.0, "file_missing"
    if video_path.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
        return False, 0.0, f"unsupported_ext:{video_path.suffix}"
    if video_path.stat().st_size < 4096:
        return False, 0.0, f"file_too_small:{video_path.stat().st_size}"
    try:
        res = subprocess.run(
            [
                FFPROBE_BIN,
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height:format=duration",
                "-of", "json",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if res.returncode != 0:
            return False, 0.0, f"ffprobe_failed:{res.stderr[-100:]}"
        data = json.loads(res.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return False, 0.0, "no_video_stream"
        dur = float((data.get("format") or {}).get("duration") or 0.0)
        if dur <= 0.1:
            return False, 0.0, f"invalid_duration:{dur}"
        return True, dur, ""
    except Exception as exc:
        return False, 0.0, f"probe_error:{exc}"


def list_candidate_gameplay_assets(include_google_drive: bool = False) -> list[dict[str, Any]]:
    """Return ALL active gameplay videos (strictly excludes deactivated/inactive clips, remaps stale paths)."""
    from backend.services.media_verifier import resolve_local_media_path

    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM gameplay_assets WHERE COALESCE(is_active, 1) = 1 ORDER BY created_at ASC"
            ).fetchall()
        ]
    out = []
    for r in rows:
        src = str(r.get("source_type") or "")
        if src == "google_drive":
            if include_google_drive and r.get("drive_file_id"):
                out.append(r)
        elif r.get("file_path"):
            resolved = resolve_local_media_path(r["file_path"], kind="gameplay")
            r["file_path"] = str(resolved)
            out.append(r)
    return out


def _build_shuffled_cycle_queue(available_ids: list[str], last_id: str) -> list[str]:
    shuffled = list(available_ids)
    random.shuffle(shuffled)
    # Avoid immediately repeating the last video of the previous cycle when >= 2 clips exist
    if len(shuffled) >= 2 and last_id and shuffled[0] == last_id:
        swap_idx = random.randint(1, len(shuffled) - 1)
        shuffled[0], shuffled[swap_idx] = shuffled[swap_idx], shuffled[0]
    return shuffled


def select_next_gameplay_asset(
    *,
    include_google_drive: bool = False,
    exclude_ids: set[str] | None = None,
    rng_seed: int | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Atomically select and persist the next unused gameplay clip from the current rotation cycle.

    Returns (asset_dict_or_None, meta_dict).
    """
    if rng_seed is not None:
        random.seed(rng_seed)

    excluded = exclude_ids or set()
    candidates = [
        a for a in list_candidate_gameplay_assets(include_google_drive=include_google_drive)
        if a["id"] not in excluded
    ]
    if not candidates:
        return None, {"backend": "none", "cycle_number": 0, "remaining_in_cycle": 0, "total_candidates": 0}

    by_id = {a["id"]: a for a in candidates}
    available_ids = list(by_id.keys())

    # Retry optimistic lock up to 5 times so concurrent workers pick different clips
    for _attempt in range(5):
        state, backend = _load_rotation_state()
        expected_ver = int(state.get("version") or 0)
        cycle = int(state.get("cycle_number") or 1)
        last_id = str(state.get("last_gameplay_id") or "")
        # Prune deleted/excluded IDs from saved queue & used list
        queue = [gid for gid in state.get("queue", []) if gid in by_id]
        used = [gid for gid in state.get("used_ids", []) if gid in by_id]

        # Include newly added gameplay videos in the current cycle without resetting history!
        known = set(queue) | set(used)
        newly_added = [gid for gid in available_ids if gid not in known]
        if newly_added:
            random.shuffle(newly_added)
            queue.extend(newly_added)

        if not queue:
            # All available videos were used — advance to a brand new shuffled cycle!
            if used:
                cycle += 1
            queue = _build_shuffled_cycle_queue(available_ids, last_id)
            used = []

        chosen_id = queue.pop(0)
        used.append(chosen_id)
        new_state = {
            "cycle_number": cycle,
            "queue": queue,
            "used_ids": used,
            "last_gameplay_id": chosen_id,
        }
        if _save_rotation_state(new_state, expected_ver, backend):
            meta = {
                "backend": backend,
                "cycle_number": cycle,
                "selected_id": chosen_id,
                "remaining_in_cycle": len(queue),
                "total_candidates": len(available_ids),
            }
            print(
                f"[gameplay_rotation] Selected '{by_id[chosen_id].get('title') or chosen_id}' "
                f"(id={chosen_id}, cycle={cycle}, remaining={len(queue)}/{len(available_ids)}, backend={backend})",
                flush=True,
            )
            return by_id[chosen_id], meta

    # Fallback if contention persisted after 5 optimistic retries
    fallback = random.choice(candidates)
    return fallback, {
        "backend": "contention_fallback",
        "cycle_number": 0,
        "selected_id": fallback["id"],
        "remaining_in_cycle": 0,
        "total_candidates": len(available_ids),
    }
