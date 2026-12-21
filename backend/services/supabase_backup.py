"""Persistent incremental Supabase Storage backup/restore for studio.db, Image Packs, and Gameplay videos.

Key Render Free-tier (512 MB RAM) safeguards:
1. Startup restores ONLY `studio.db.gz` synchronously (< 1s, < 5 MB RAM) so port 10000 opens immediately.
2. Media files (`image_pack/` then `gameplay/`) restore asynchronously in the background using 256 KB
   streaming writes (`client.stream`) so downloading 40 MB video chunks never buffers huge payloads in RAM.
3. Uploads split files > 16 MB into 16 MB `.partNNN` chunks (while still supporting existing 40 MB chunks on restore).
"""
from __future__ import annotations

import asyncio
import gc
import gzip
import json
import mimetypes
import os
import sqlite3
import tarfile
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote

import httpx

from backend.config import DATA_DIR, DB_PATH, GAMEPLAY_DIR, IMAGE_PACK_DIR

BUCKET = "studio-state"
DB_OBJECT_KEY = "studio.db.gz"
LEGACY_TAR_KEY = "studio_backup.tar.gz"
CHUNK_BYTES = 16 * 1024 * 1024  # Safe under 50 MB Supabase limit & low peak RAM
STREAM_READ_BYTES = 256 * 1024

_SYNC_LOCK = threading.Lock()
_FILE_DL_LOCK = threading.Lock()
_LAST_DB_FP = ""
_SYNCED_FILES: dict[str, tuple[int, int]] = {}
_STOP_EVENT: asyncio.Event | None = None
_TASK: asyncio.Task | None = None
_RESTORE_TASK: asyncio.Task | None = None
_PAUSE_DEPTH = 0
_RESTORING_MEDIA = False


def set_backup_paused(paused: bool) -> None:
    global _PAUSE_DEPTH
    if paused:
        _PAUSE_DEPTH += 1
    else:
        _PAUSE_DEPTH = max(0, _PAUSE_DEPTH - 1)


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


def _list_remote_files(client: httpx.Client, url: str, key: str, prefix: str) -> list[tuple[str, int]]:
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


def _stream_download_to_handle(client: httpx.Client, url: str, key: str, obj_key: str, out_handle) -> bool:
    with client.stream(
        "GET", f"{url}/storage/v1/object/{BUCKET}/{_encode_key(obj_key)}", headers=_headers(key)
    ) as r:
        if r.is_error:
            return False
        wrote = False
        for chunk in r.iter_bytes(STREAM_READ_BYTES):
            if chunk:
                out_handle.write(chunk)
                wrote = True
        return wrote


def _restore_legacy_tar(client: httpx.Client, url: str, key: str) -> bool:
    tmp_tar = Path(tempfile.gettempdir()) / f"legacy_restore_{os.getpid()}.tar.gz"
    try:
        with open(tmp_tar, "wb") as tf:
            if not _stream_download_to_handle(client, url, key, LEGACY_TAR_KEY, tf):
                return False
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        IMAGE_PACK_DIR.mkdir(parents=True, exist_ok=True)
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
    """Fast synchronous DB-only restore on startup (< 1s, < 5 MB RAM) so startup never OOMs."""
    creds = _supabase_creds()
    if not creds:
        return False
    url, key = creds
    _ensure_bucket(url, key)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGE_PACK_DIR.mkdir(parents=True, exist_ok=True)
    GAMEPLAY_DIR.mkdir(parents=True, exist_ok=True)

    try:
        with httpx.Client(timeout=60.0) as client:
            db_res = client.get(f"{url}/storage/v1/object/{BUCKET}/{DB_OBJECT_KEY}", headers=_headers(key))
            if db_res.status_code in (400, 404):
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
        print("[supabase_backup] Restored studio.db from Supabase (media streaming next).", flush=True)
        return True
    except Exception as exc:
        print(f"[supabase_backup] DB restore failed: {exc}", flush=True)
        return False


def _restore_single_remote_entry(
    client: httpx.Client,
    url: str,
    key: str,
    root_dir: Path,
    remote_prefix: str,
    obj_key: str,
    remote_size: int,
) -> bool:
    prefix_slash = f"{remote_prefix}/"
    rel = obj_key[len(prefix_slash):]
    if ".." in Path(rel).parts:
        return False
    dest = root_dir / rel
    if dest.exists() and remote_size > 0 and dest.stat().st_size == remote_size:
        st = dest.stat()
        _SYNCED_FILES[f"{remote_prefix}/{rel}"] = (st.st_size, int(st.st_mtime))
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_f = dest.with_suffix(dest.suffix + ".restore")
    with _FILE_DL_LOCK:
        if dest.exists() and remote_size > 0 and dest.stat().st_size == remote_size:
            st = dest.stat()
            _SYNCED_FILES[f"{remote_prefix}/{rel}"] = (st.st_size, int(st.st_mtime))
            return False
        try:
            with open(tmp_f, "wb") as out:
                if not _stream_download_to_handle(client, url, key, obj_key, out):
                    tmp_f.unlink(missing_ok=True)
                    return False
            tmp_f.replace(dest)
            st = dest.stat()
            _SYNCED_FILES[f"{remote_prefix}/{rel}"] = (st.st_size, int(st.st_mtime))
            return True
        except Exception:
            tmp_f.unlink(missing_ok=True)
            return False


def _restore_manifest_entry(
    client: httpx.Client,
    url: str,
    key: str,
    root_dir: Path,
    remote_prefix: str,
    m_key: str,
) -> bool:
    prefix_slash = f"{remote_prefix}/"
    rel = m_key[len(prefix_slash): -len(".manifest.json")]
    if ".." in Path(rel).parts:
        return False
    dest = root_dir / rel
    r = client.get(f"{url}/storage/v1/object/{BUCKET}/{_encode_key(m_key)}", headers=_headers(key))
    if r.is_error:
        return False
    try:
        meta = r.json()
        expected_size = int(meta.get("size") or 0)
        parts = int(meta.get("parts") or 0)
    except Exception:
        return False
    if dest.exists() and expected_size > 0 and dest.stat().st_size == expected_size:
        st = dest.stat()
        _SYNCED_FILES[f"{remote_prefix}/{rel}"] = (st.st_size, int(st.st_mtime))
        return False
    if parts <= 0:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_f = dest.with_suffix(dest.suffix + ".restore")
    with _FILE_DL_LOCK:
        if dest.exists() and expected_size > 0 and dest.stat().st_size == expected_size:
            st = dest.stat()
            _SYNCED_FILES[f"{remote_prefix}/{rel}"] = (st.st_size, int(st.st_mtime))
            return False
        try:
            with open(tmp_f, "wb") as out:
                for idx in range(parts):
                    p_key = f"{prefix_slash}{rel}.part{idx:03d}"
                    if not _stream_download_to_handle(client, url, key, p_key, out):
                        raise RuntimeError(f"Missing chunk {p_key}")
            tmp_f.replace(dest)
            st = dest.stat()
            _SYNCED_FILES[f"{remote_prefix}/{rel}"] = (st.st_size, int(st.st_mtime))
            gc.collect()
            return True
        except Exception as exc:
            print(f"[supabase_backup] Chunked restore failed ({rel}): {exc}", flush=True)
            tmp_f.unlink(missing_ok=True)
            return False


def _restore_directory_streaming(
    client: httpx.Client, url: str, key: str, root_dir: Path, remote_prefix: str
) -> tuple[int, int]:
    root_dir.mkdir(parents=True, exist_ok=True)
    remote_entries = _list_remote_files(client, url, key, remote_prefix)
    if not remote_entries:
        return 0, 0

    prefix_slash = f"{remote_prefix}/"
    manifests: list[str] = []
    single_files: list[tuple[str, int]] = []
    for obj_key, rsize in remote_entries:
        if not obj_key.startswith(prefix_slash):
            continue
        if obj_key.endswith(".manifest.json"):
            manifests.append(obj_key)
        elif ".part" in Path(obj_key).suffix:
            continue
        else:
            single_files.append((obj_key, rsize))

    downloaded = 0
    for obj_key, rsize in single_files:
        if _restore_single_remote_entry(client, url, key, root_dir, remote_prefix, obj_key, rsize):
            downloaded += 1

    for m_key in manifests:
        if _restore_manifest_entry(client, url, key, root_dir, remote_prefix, m_key):
            downloaded += 1

    return downloaded, len(single_files) + len(manifests)


def restore_media_files_sync() -> None:
    """Restore image_pack and gameplay sequentially via low-RAM streaming."""
    global _RESTORING_MEDIA
    creds = _supabase_creds()
    if not creds:
        return
    url, key = creds
    _RESTORING_MEDIA = True
    try:
        with httpx.Client(timeout=180.0) as client:
            img_dl, img_tot = _restore_directory_streaming(client, url, key, IMAGE_PACK_DIR, "image_pack")
            gc.collect()
            gp_dl, gp_tot = _restore_directory_streaming(client, url, key, GAMEPLAY_DIR, "gameplay")
            gc.collect()
        print(
            f"[supabase_backup] Background restore done: {img_dl}/{img_tot} image_pack + {gp_dl}/{gp_tot} gameplay files.",
            flush=True,
        )
    except Exception as exc:
        print(f"[supabase_backup] Background media restore error: {exc}", flush=True)
    finally:
        _RESTORING_MEDIA = False


def ensure_local_file_from_supabase(local_path: Path) -> bool:
    """On-demand low-RAM restore for a gameplay/image file if needed before background restore completes."""
    if local_path.exists() and local_path.stat().st_size >= 64:
        return True
    if local_path.exists():
        local_path.unlink(missing_ok=True)
    creds = _supabase_creds()
    if not creds:
        return False
    url, key = creds

    resolved = local_path.resolve()
    root_dir: Path | None = None
    remote_prefix = ""
    for candidate_root, prefix in ((GAMEPLAY_DIR, "gameplay"), (IMAGE_PACK_DIR, "image_pack")):
        try:
            rel = resolved.relative_to(candidate_root.resolve()).as_posix()
            root_dir = candidate_root
            remote_prefix = prefix
            break
        except ValueError:
            continue
    if root_dir is None:
        return False

    obj_key = f"{remote_prefix}/{rel}"
    manifest_key = f"{obj_key}.manifest.json"
    with httpx.Client(timeout=180.0) as client:
        if _restore_manifest_entry(client, url, key, root_dir, remote_prefix, manifest_key):
            return local_path.exists()
        if _restore_single_remote_entry(client, url, key, root_dir, remote_prefix, obj_key, 0):
            return local_path.exists()
    return local_path.exists()


def _db_fingerprint() -> str:
    parts: list[str] = []
    for p in (DB_PATH, DB_PATH.with_name("studio.db-wal")):
        if p.exists():
            st = p.stat()
            parts.append(f"{p.name}:{st.st_size}:{int(st.st_mtime)}")
    return "|".join(parts)


def _collect_pending(root_dir: Path, remote_prefix: str, exclude_names: set[str] | None = None) -> list[tuple[Path, str, int, int]]:
    pending: list[tuple[Path, str, int, int]] = []
    if not root_dir.exists():
        return pending
    excl = exclude_names or set()
    for f in root_dir.rglob("*"):
        if not f.is_file() or f.name in excl or f.name.endswith((".tmp", ".restore")):
            continue
        rel = f.relative_to(root_dir).as_posix()
        st = f.stat()
        sig = (st.st_size, int(st.st_mtime))
        if _SYNCED_FILES.get(f"{remote_prefix}/{rel}") != sig:
            pending.append((f, rel, st.st_size, int(st.st_mtime)))
    return pending


def _upload_one_file(client: httpx.Client, url: str, key: str, f: Path, remote_prefix: str, rel: str, size: int, mtime: int) -> bool:
    cache_key = f"{remote_prefix}/{rel}"
    if size <= CHUNK_BYTES:
        mime = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        r = client.post(
            f"{url}/storage/v1/object/{BUCKET}/{remote_prefix}/{_encode_key(rel)}",
            headers=_headers(key, {"Content-Type": mime, "x-upsert": "true"}),
            content=f.read_bytes(),
        )
        if r.is_error:
            print(f"[supabase_backup] Upload HTTP {r.status_code} ({cache_key}): {r.text[:140]}", flush=True)
            return False
        _SYNCED_FILES[cache_key] = (size, mtime)
        return True

    parts = 0
    with open(f, "rb") as src:
        while True:
            chunk = src.read(CHUNK_BYTES)
            if not chunk:
                break
            p_key = f"{remote_prefix}/{_encode_key(rel)}.part{parts:03d}"
            r = client.post(
                f"{url}/storage/v1/object/{BUCKET}/{p_key}",
                headers=_headers(key, {"Content-Type": "application/octet-stream", "x-upsert": "true"}),
                content=chunk,
            )
            del chunk
            if r.is_error:
                print(f"[supabase_backup] Chunk upload HTTP {r.status_code} ({cache_key} part {parts}): {r.text[:140]}", flush=True)
                return False
            parts += 1
    manifest = json.dumps({"size": size, "mtime": mtime, "parts": parts}).encode("utf-8")
    mr = client.post(
        f"{url}/storage/v1/object/{BUCKET}/{remote_prefix}/{_encode_key(rel)}.manifest.json",
        headers=_headers(key, {"Content-Type": "application/json", "x-upsert": "true"}),
        content=manifest,
    )
    if mr.is_error:
        print(f"[supabase_backup] Manifest upload HTTP {mr.status_code} ({cache_key}): {mr.text[:140]}", flush=True)
        return False
    _SYNCED_FILES[cache_key] = (size, mtime)
    gc.collect()
    return True


def sync_studio_state_to_supabase(force: bool = False) -> bool:
    global _LAST_DB_FP
    if _RESTORING_MEDIA:
        return False
    creds = _supabase_creds()
    if not creds or not DB_PATH.exists():
        return False
    url, key = creds

    with _SYNC_LOCK:
        db_fp = _db_fingerprint()
        db_changed = force or (db_fp != _LAST_DB_FP)

        pending_imgs = _collect_pending(IMAGE_PACK_DIR, "image_pack")
        pending_gps = _collect_pending(GAMEPLAY_DIR, "gameplay", exclude_names={"_starter_parkour_loop.mp4"})

        if not db_changed and not pending_imgs and not pending_gps:
            return False

        uploaded_imgs = 0
        uploaded_gps = 0
        db_synced = False
        tmp_db = Path(tempfile.gettempdir()) / f"studio_snap_{os.getpid()}.db"
        try:
            with httpx.Client(timeout=120.0) as client:
                for f, rel, size, mtime in pending_imgs:
                    if _upload_one_file(client, url, key, f, "image_pack", rel, size, mtime):
                        uploaded_imgs += 1

                for f, rel, size, mtime in pending_gps:
                    if _upload_one_file(client, url, key, f, "gameplay", rel, size, mtime):
                        uploaded_gps += 1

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

            if db_synced or uploaded_imgs or uploaded_gps:
                print(
                    f"[supabase_backup] Synced studio.db ({'yes' if db_synced else 'unchanged'}) + {uploaded_imgs} image_pack + {uploaded_gps} gameplay file(s).",
                    flush=True,
                )
            return db_synced or uploaded_imgs > 0 or uploaded_gps > 0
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
            if _PAUSE_DEPTH == 0 and not _RESTORING_MEDIA:
                await asyncio.to_thread(sync_studio_state_to_supabase, False)


def start_studio_backup_loop() -> None:
    global _STOP_EVENT, _TASK, _RESTORE_TASK
    if not _supabase_creds():
        return
    _RESTORE_TASK = asyncio.create_task(asyncio.to_thread(restore_media_files_sync))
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
