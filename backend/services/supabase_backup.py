"""Persistent Supabase Storage backup/restore for studio.db and uploaded/scouted Image Packs."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import tarfile
import tempfile
import threading
from pathlib import Path

import httpx

from backend.config import DATA_DIR, DB_PATH, IMAGE_PACK_DIR

BUCKET = "studio-state"
OBJECT_KEY = "studio_backup.tar.gz"
_SYNC_LOCK = threading.Lock()
_LAST_FP = ""
_STOP_EVENT: asyncio.Event | None = None
_TASK: asyncio.Task | None = None


def _supabase_creds() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        return None
    return url, key


def _headers(key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    if extra:
        h.update(extra)
    return h


def _ensure_bucket(url: str, key: str) -> None:
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                f"{url}/storage/v1/bucket",
                headers=_headers(key, {"Content-Type": "application/json"}),
                json={"id": BUCKET, "name": BUCKET, "public": False},
            )
            if r.is_error and r.status_code != 409:
                print(f"[supabase_backup] ensure_bucket HTTP {r.status_code}: {r.text[:160]}", flush=True)
    except Exception as exc:
        print(f"[supabase_backup] ensure_bucket error: {exc}", flush=True)


def restore_studio_state_from_supabase() -> bool:
    creds = _supabase_creds()
    if not creds:
        return False
    url, key = creds
    _ensure_bucket(url, key)
    try:
        with httpx.Client(timeout=60.0) as client:
            res = client.get(
                f"{url}/storage/v1/object/{BUCKET}/{OBJECT_KEY}",
                headers=_headers(key),
            )
        if res.status_code in (400, 404):
            print("[supabase_backup] No existing studio snapshot yet; starting fresh.", flush=True)
            return False
        if res.is_error or not res.content:
            print(f"[supabase_backup] Restore HTTP {res.status_code}", flush=True)
            return False

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        IMAGE_PACK_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tf:
            tf.write(res.content)
            tmp_tar = Path(tf.name)

        try:
            with tarfile.open(tmp_tar, "r:gz") as tar:
                for member in tar.getmembers():
                    if member.name.startswith("/") or ".." in Path(member.name).parts:
                        continue
                    if not (member.name == "studio.db" or member.name.startswith("image_pack/")):
                        continue
                    dest = DATA_DIR / member.name
                    if member.isdir():
                        dest.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        src = tar.extractfile(member)
                        if src is not None:
                            tmp_dest = dest.with_suffix(dest.suffix + ".restore")
                            tmp_dest.write_bytes(src.read())
                            tmp_dest.replace(dest)
            print("[supabase_backup] Restored studio.db & image_pack from Supabase Storage.", flush=True)
            return True
        finally:
            tmp_tar.unlink(missing_ok=True)
    except Exception as exc:
        print(f"[supabase_backup] Restore failed: {exc}", flush=True)
        return False


def _state_fingerprint() -> str:
    parts: list[str] = []
    for p in (DB_PATH, DB_PATH.with_name("studio.db-wal")):
        if p.exists():
            st = p.stat()
            parts.append(f"{p.name}:{st.st_size}:{int(st.st_mtime)}")
    if IMAGE_PACK_DIR.exists():
        cnt = 0
        tot = 0
        for f in IMAGE_PACK_DIR.rglob("*"):
            if f.is_file():
                cnt += 1
                tot += f.stat().st_size
        parts.append(f"imgs:{cnt}:{tot}")
    return "|".join(parts)


def sync_studio_state_to_supabase(force: bool = False) -> bool:
    global _LAST_FP
    creds = _supabase_creds()
    if not creds or not DB_PATH.exists():
        return False
    url, key = creds

    with _SYNC_LOCK:
        fp = _state_fingerprint()
        if not force and fp == _LAST_FP:
            return False

        tmp_db = Path(tempfile.gettempdir()) / f"studio_snap_{os.getpid()}.db"
        tmp_tar = Path(tempfile.gettempdir()) / f"studio_snap_{os.getpid()}.tar.gz"
        try:
            # Hot WAL-safe SQLite backup
            src_conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
            dst_conn = sqlite3.connect(str(tmp_db))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()

            with tarfile.open(tmp_tar, "w:gz") as tar:
                tar.add(tmp_db, arcname="studio.db")
                if IMAGE_PACK_DIR.exists():
                    for f in IMAGE_PACK_DIR.rglob("*"):
                        if f.is_file() and not f.name.endswith(".tmp"):
                            rel = Path("image_pack") / f.relative_to(IMAGE_PACK_DIR)
                            tar.add(f, arcname=rel.as_posix())

            payload = tmp_tar.read_bytes()
            with httpx.Client(timeout=60.0) as client:
                res = client.post(
                    f"{url}/storage/v1/object/{BUCKET}/{OBJECT_KEY}",
                    headers=_headers(key, {"Content-Type": "application/gzip", "x-upsert": "true"}),
                    content=payload,
                )
            if res.is_error:
                print(f"[supabase_backup] Upload HTTP {res.status_code}: {res.text[:160]}", flush=True)
                return False
            _LAST_FP = fp
            print(f"[supabase_backup] Synced studio.db & image_pack ({len(payload) // 1024} KB) to Supabase.", flush=True)
            return True
        except Exception as exc:
            print(f"[supabase_backup] Sync failed: {exc}", flush=True)
            return False
        finally:
            tmp_db.unlink(missing_ok=True)
            tmp_tar.unlink(missing_ok=True)


def trigger_async_backup() -> None:
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(asyncio.to_thread(sync_studio_state_to_supabase, True))
    except RuntimeError:
        threading.Thread(target=sync_studio_state_to_supabase, args=(True,), daemon=True).start()


async def _backup_loop() -> None:
    assert _STOP_EVENT is not None
    while not _STOP_EVENT.is_set():
        try:
            await asyncio.wait_for(_STOP_EVENT.wait(), timeout=25.0)
        except asyncio.TimeoutError:
            await asyncio.to_thread(sync_studio_state_to_supabase, False)


def start_studio_backup_loop() -> None:
    global _STOP_EVENT, _TASK
    if not _supabase_creds():
        return
    _STOP_EVENT = asyncio.Event()
    _TASK = asyncio.create_task(_backup_loop())


async def stop_studio_backup_loop() -> None:
    if _STOP_EVENT:
        _STOP_EVENT.set()
    if _TASK:
        try:
            await _TASK
        except Exception:
            pass
    await asyncio.to_thread(sync_studio_state_to_supabase, True)
