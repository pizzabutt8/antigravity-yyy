"""Persistent incremental Supabase Storage backup/restore for studio.db and Image Packs.

Stores studio.db as gzipped `studio.db.gz` and each image individually under `image_pack/<rel_path>`
so large Image Packs (50MB-500MB+) never hit Supabase Storage's 50MB single-object limit (HTTP 413).
"""
from __future__ import annotations

import asyncio
import gzip
import mimetypes
import os
import sqlite3
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import httpx

from backend.config import DATA_DIR, DB_PATH, IMAGE_PACK_DIR

BUCKET = "studio-state"
DB_OBJECT_KEY = "studio.db.gz"
LEGACY_TAR_KEY = "studio_backup.tar.gz"
MAX_SINGLE_OBJECT_BYTES = 48 * 1024 * 1024  # Supabase Free tier max single object is 50 MB

_SYNC_LOCK = threading.Lock()
_LAST_DB_FP = ""
_SYNCED_FILES: dict[str, tuple[int, int]] = {}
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


def _encode_key(obj_key: str) -> str:
    return quote(obj_key.lstrip("/"), safe="/")


def _ensure_bucket(url: str, key: str) -> None:
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.post(
                f"{url}/storage/v1/bucket",
                headers=_headers(key, {"Content-Type": "application/json"}),
                json={"id": BUCKET, "name": BUCKET, "public": False},
            )
            if r.is_error and r.status_code != 409 and "BucketAlreadyExists" not in r.text and '"409"' not in r.text:
                print(f"[supabase_backup] ensure_bucket HTTP {r.status_code}: {r.text[:160]}", flush=True)
    except Exception as exc:
        print(f"[supabase_backup] ensure_bucket error: {exc}", flush=True)


def _list_remote_files(client: httpx.Client, url: str, key: str, prefix: str = "image_pack") -> list[tuple[str, int]]:
    """Recursively list all (object_path, size_bytes) under `prefix` in the bucket."""
    found: list[tuple[str, int]] = []
    stack = [prefix.strip("/")]
    while stack:
        cur = stack.pop()
        offset = 0
        while True:
            r = client.post(
                f"{url}/storage/v1/object/list/{BUCKET}",
                headers=_headers(key, {"Content-Type": "application/json"}),
                json={"prefix": cur, "limit": 1000, "offset": offset, "sortBy": {"column": "name", "order": "asc"}},
            )
            if r.is_error:
                break
            items = r.json()
            if not isinstance(items, list) or not items:
                break
            for item in items:
                name = str(item.get("name") or "").strip("/")
                if not name or name == ".emptyFolderPlaceholder":
                    continue
                full_key = f"{cur}/{name}" if cur else name
                if item.get("id") is None:
                    stack.append(full_key)
                else:
                    meta = item.get("metadata") or {}
                    size = int(meta.get("size") or 0)
                    found.append((full_key, size))
            if len(items) < 1000:
                break
            offset += len(items)
    return found


def _restore_legacy_tar(client: httpx.Client, url: str, key: str) -> bool:
    res = client.get(f"{url}/storage/v1/object/{BUCKET}/{LEGACY_TAR_KEY}", headers=_headers(key))
    if res.status_code in (400, 404) or res.is_error or not res.content:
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
        print("[supabase_backup] Restored studio.db & image_pack from legacy snapshot.", flush=True)
        return True
    finally:
        tmp_tar.unlink(missing_ok=True)


def restore_studio_state_from_supabase() -> bool:
    creds = _supabase_creds()
    if not creds:
        return False
    url, key = creds
    _ensure_bucket(url, key)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGE_PACK_DIR.mkdir(parents=True, exist_ok=True)

    try:
        with httpx.Client(timeout=60.0) as client:
            db_res = client.get(f"{url}/storage/v1/object/{BUCKET}/{DB_OBJECT_KEY}", headers=_headers(key))
            if db_res.status_code in (400, 404):
                # Fall back to legacy tarball if incremental DB snapshot hasn't been written yet
                if _restore_legacy_tar(client, url, key):
                    return True
                print("[supabase_backup] No existing studio snapshot yet; starting fresh.", flush=True)
                return False
            if db_res.is_error or not db_res.content:
                print(f"[supabase_backup] Restore DB HTTP {db_res.status_code}", flush=True)
                return False

            tmp_db = DB_PATH.with_suffix(".db.restore")
            tmp_db.write_bytes(gzip.decompress(db_res.content))
            tmp_db.replace(DB_PATH)

            remote_imgs = _list_remote_files(client, url, key, "image_pack")

        def _download_one(entry: tuple[str, int]) -> bool:
            obj_key, remote_size = entry
            if not obj_key.startswith("image_pack/"):
                return False
            rel = obj_key[len("image_pack/"):]
            if ".." in Path(rel).parts:
                return False
            dest = IMAGE_PACK_DIR / rel
            if dest.exists() and remote_size > 0 and dest.stat().st_size == remote_size:
                st = dest.stat()
                _SYNCED_FILES[rel] = (st.st_size, int(st.st_mtime))
                return False
            dest.parent.mkdir(parents=True, exist_ok=True)
            with httpx.Client(timeout=60.0) as c:
                r = c.get(f"{url}/storage/v1/object/{BUCKET}/{_encode_key(obj_key)}", headers=_headers(key))
            if r.is_error or not r.content:
                return False
            tmp_f = dest.with_suffix(dest.suffix + ".restore")
            tmp_f.write_bytes(r.content)
            tmp_f.replace(dest)
            st = dest.stat()
            _SYNCED_FILES[rel] = (st.st_size, int(st.st_mtime))
            return True

        downloaded = 0
        if remote_imgs:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for did_dl in pool.map(_download_one, remote_imgs):
                    if did_dl:
                        downloaded += 1

        print(f"[supabase_backup] Restored studio.db + {downloaded}/{len(remote_imgs)} image_pack files from Supabase.", flush=True)
        return True
    except Exception as exc:
        print(f"[supabase_backup] Restore failed: {exc}", flush=True)
        return False


def _db_fingerprint() -> str:
    parts: list[str] = []
    for p in (DB_PATH, DB_PATH.with_name("studio.db-wal")):
        if p.exists():
            st = p.stat()
            parts.append(f"{p.name}:{st.st_size}:{int(st.st_mtime)}")
    return "|".join(parts)


def sync_studio_state_to_supabase(force: bool = False) -> bool:
    global _LAST_DB_FP
    creds = _supabase_creds()
    if not creds or not DB_PATH.exists():
        return False
    url, key = creds

    with _SYNC_LOCK:
        db_fp = _db_fingerprint()
        db_changed = force or (db_fp != _LAST_DB_FP)

        to_upload: list[tuple[Path, str, int, int]] = []
        if IMAGE_PACK_DIR.exists():
            for f in IMAGE_PACK_DIR.rglob("*"):
                if not f.is_file() or f.name.endswith((".tmp", ".restore")):
                    continue
                rel = f.relative_to(IMAGE_PACK_DIR).as_posix()
                st = f.stat()
                sig = (st.st_size, int(st.st_mtime))
                if _SYNCED_FILES.get(rel) != sig:
                    to_upload.append((f, rel, st.st_size, int(st.st_mtime)))

        if not db_changed and not to_upload:
            return False

        uploaded_imgs = 0
        db_synced = False
        tmp_db = Path(tempfile.gettempdir()) / f"studio_snap_{os.getpid()}.db"
        try:
            with httpx.Client(timeout=60.0) as client:
                for f, rel, size, mtime in to_upload:
                    if size > MAX_SINGLE_OBJECT_BYTES:
                        print(f"[supabase_backup] Skipping {rel} ({size // (1024 * 1024)} MB > 48 MB limit)", flush=True)
                        _SYNCED_FILES[rel] = (size, mtime)
                        continue
                    mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                    r = client.post(
                        f"{url}/storage/v1/object/{BUCKET}/image_pack/{_encode_key(rel)}",
                        headers=_headers(key, {"Content-Type": mime, "x-upsert": "true"}),
                        content=f.read_bytes(),
                    )
                    if r.is_error:
                        print(f"[supabase_backup] Image upload HTTP {r.status_code} ({rel}): {r.text[:140]}", flush=True)
                    else:
                        _SYNCED_FILES[rel] = (size, mtime)
                        uploaded_imgs += 1

                if db_changed:
                    src_conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
                    dst_conn = sqlite3.connect(str(tmp_db))
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                        src_conn.close()

                    gz_bytes = gzip.compress(tmp_db.read_bytes(), compresslevel=6)
                    res = client.post(
                        f"{url}/storage/v1/object/{BUCKET}/{DB_OBJECT_KEY}",
                        headers=_headers(key, {"Content-Type": "application/gzip", "x-upsert": "true"}),
                        content=gz_bytes,
                    )
                    if res.is_error:
                        print(f"[supabase_backup] DB upload HTTP {res.status_code}: {res.text[:160]}", flush=True)
                    else:
                        _LAST_DB_FP = db_fp
                        db_synced = True

            if db_synced or uploaded_imgs:
                print(
                    f"[supabase_backup] Synced studio.db ({'yes' if db_synced else 'unchanged'}) + {uploaded_imgs} image_pack file(s) to Supabase.",
                    flush=True,
                )
            return db_synced or uploaded_imgs > 0
        except Exception as exc:
            print(f"[supabase_backup] Sync failed: {exc}", flush=True)
            return False
        finally:
            tmp_db.unlink(missing_ok=True)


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
