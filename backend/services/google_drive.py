"""Google Drive storage for reusable background gameplay videos."""
from __future__ import annotations

import hashlib
import mimetypes
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi.responses import StreamingResponse

from backend.config import TEMP_DIR, SUPPORTED_VIDEO_EXTS
from backend.db import get_conn, utc_now
from backend.services.youtube_publisher import _build_google_creds

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
DRIVE_FOLDER_NAME = "Lapemint_Background_Library"
_DOWNLOAD_LOCKS: dict[str, threading.Lock] = {}
_DOWNLOAD_LOCKS_GUARD = threading.Lock()
_FOLDER_LOCK = threading.Lock()


def _access_token() -> str:
    creds = _build_google_creds(require_oauth=True)
    if creds.scopes and DRIVE_SCOPE not in creds.scopes:
        raise RuntimeError(
            "Google Drive permission is missing. Reconnect Google in Connectors and approve the new Drive access."
        )
    if not creds.token:
        raise RuntimeError("Google authorization has no access token. Reconnect Google and try again.")
    return creds.token


def _validate_file_id(file_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
        raise ValueError("Invalid Google Drive file ID.")
    return file_id


def _validate_upload_url(session_url: str) -> str:
    parsed = urlsplit(session_url)
    query = parse_qs(parsed.query)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "www.googleapis.com"
        or parsed.username
        or parsed.password
        or parsed.path != "/upload/drive/v3/files"
        or query.get("uploadType") != ["resumable"]
        or not query.get("upload_id")
    ):
        raise ValueError("Invalid Google Drive upload session.")
    return session_url


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_access_token()}"}


def _raise_drive_error(response: httpx.Response) -> None:
    if response.is_error:
        detail = ""
        try:
            detail = response.json().get("error", {}).get("message", "")
        except (ValueError, AttributeError):
            pass
        if response.status_code == 403 and "insufficient" in detail.lower():
            raise RuntimeError(
                "Google Drive access was not approved. Reconnect Google and grant the requested Drive permission."
            )
        raise RuntimeError(f"Google Drive returned HTTP {response.status_code}: {detail or response.text[:200]}")


def drive_status() -> dict[str, Any]:
    try:
        _access_token()
    except Exception as exc:
        return {"connected": False, "error": str(exc)}
    return {"connected": True, "folder_name": DRIVE_FOLDER_NAME}


def _drive_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
        response = client.request(method, url, headers=_headers(), **kwargs)
    _raise_drive_error(response)
    return response


def _ensure_folder() -> str:
    with _FOLDER_LOCK:
        query = (
            "mimeType='application/vnd.google-apps.folder' and "
            f"name='{DRIVE_FOLDER_NAME}' and trashed=false"
        )
        response = _drive_request(
            "GET",
            f"{DRIVE_API}/files",
            params={"q": query, "pageSize": "100", "fields": "files(id,name)"},
        )
        folders = response.json().get("files", [])
        if folders:
            return folders[0]["id"]
        response = _drive_request(
            "POST",
            f"{DRIVE_API}/files",
            json={"name": DRIVE_FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
            params={"fields": "id,name"},
        )
        return response.json()["id"]


def _video_files() -> list[dict[str, Any]]:
    folder_id = _ensure_folder()
    files: list[dict[str, Any]] = []
    page_token = ""
    while True:
        params: dict[str, str] = {
            "q": f"'{folder_id}' in parents and trashed=false",
            "pageSize": "1000",
            "orderBy": "createdTime desc",
            "fields": (
                "nextPageToken,files(id,name,size,mimeType,createdTime,modifiedTime,md5Checksum,"
                "webViewLink,videoMediaMetadata)"
            ),
        }
        if page_token:
            params["pageToken"] = page_token
        response = _drive_request("GET", f"{DRIVE_API}/files", params=params)
        payload = response.json()
        files.extend(
            item
            for item in payload.get("files", [])
            if item.get("mimeType", "").startswith("video/")
        )
        page_token = payload.get("nextPageToken", "")
        if not page_token:
            break
    return files


def _metadata_to_asset(item: dict[str, Any]) -> dict[str, Any]:
    file_id = str(item["id"])
    gameplay_id = "gp_drive_" + hashlib.sha256(file_id.encode("utf-8")).hexdigest()[:12]
    file_path = f"gdrive:{file_id}"
    video_meta = item.get("videoMediaMetadata") or {}
    created_at = item.get("createdTime") or utc_now()
    title = item.get("name") or "Background video"
    size = int(item.get("size") or 0)
    duration = float(video_meta.get("durationMillis") or 0) / 1000
    width = int(video_meta.get("width") or 0)
    height = int(video_meta.get("height") or 0)
    with get_conn() as conn:
        existing_row = conn.execute("SELECT is_active FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone()
        default_active = int(existing_row["is_active"]) if existing_row is not None else 1
        conn.execute(
            """
            INSERT INTO gameplay_assets
                (id,title,file_path,source_type,drive_file_id,file_size_bytes,drive_modified_time,drive_md5_checksum,drive_web_view_link,
                 duration_sec,width,height,fps,thumb_path,is_active,created_at)
            VALUES (?, ?, ?, 'google_drive', ?, ?, ?, ?, ?, ?, ?, ?, 30, '', ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                file_size_bytes=excluded.file_size_bytes,
                drive_modified_time=excluded.drive_modified_time,
                drive_md5_checksum=excluded.drive_md5_checksum,
                drive_web_view_link=excluded.drive_web_view_link,
                duration_sec=excluded.duration_sec,
                width=excluded.width,
                height=excluded.height
            """,
            (
                gameplay_id,
                title,
                file_path,
                file_id,
                size,
                item.get("modifiedTime", ""),
                item.get("md5Checksum", ""),
                item.get("webViewLink", ""),
                duration,
                width,
                height,
                default_active,
                created_at,
            ),
        )
        row = conn.execute("SELECT * FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone()
    return dict(row)


def list_drive_gameplay_assets() -> list[dict[str, Any]]:
    _cleanup_stale_drive_cache()
    items = _video_files()
    file_ids = {item["id"] for item in items}
    with get_conn() as conn:
        stale = [
            row["id"]
            for row in conn.execute(
                "SELECT id,drive_file_id FROM gameplay_assets WHERE source_type='google_drive'"
            ).fetchall()
            if row["drive_file_id"] not in file_ids
        ]
        if stale:
            conn.executemany("DELETE FROM gameplay_assets WHERE id=?", [(item_id,) for item_id in stale])
    return [_metadata_to_asset(item) for item in items]


def sync_drive_videos_with_supabase() -> dict[str, Any]:
    """Sync Google Drive `Lapemint_Background_Library` <-> Supabase `cloud_parkour_videos` <-> SQLite.

    Preserves `is_active` flags managed in the dashboard and mirrors Drive additions/renames/deletions.
    """
    sb_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    sb_key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    sb_headers = {"apikey": sb_key, "Authorization": f"Bearer {sb_key}", "Content-Type": "application/json"}

    # 1. Read existing Supabase dashboard flags (is_active) if table exists
    sb_existing: dict[str, dict[str, Any]] = {}
    sb_table_ok = False
    if sb_url and sb_key:
        try:
            r = httpx.get(
                f"{sb_url}/rest/v1/cloud_parkour_videos?select=id,drive_file_id,title,is_active",
                headers=sb_headers,
                timeout=15.0,
            )
            if r.status_code == 200 and isinstance(r.json(), list):
                sb_table_ok = True
                for row in r.json():
                    sb_existing[str(row["drive_file_id"])] = row
        except Exception as exc:
            print(f"[google_drive] Supabase parkour read note: {exc}", flush=True)

    # 2. Fetch live files from Google Drive folder `Lapemint_Background_Library`
    try:
        items = _video_files()
    except Exception as exc:
        print(f"[google_drive] Drive sync failed: {exc}", flush=True)
        return {"ok": False, "error": str(exc), "count": 0, "active_count": 0}

    live_ids = {str(it["id"]) for it in items}
    active_count = 0
    synced = 0
    removed = 0

    for item in items:
        fid = str(item["id"])
        sb_prev = sb_existing.get(fid)
        asset = _metadata_to_asset(item)
        # Dashboard flag in Supabase takes precedence if table exists
        is_active = bool(sb_prev.get("is_active", True)) if sb_prev is not None else bool(asset.get("is_active", 1))
        if is_active:
            active_count += 1
        with get_conn() as conn:
            conn.execute("UPDATE gameplay_assets SET is_active = ? WHERE id = ?", (1 if is_active else 0, asset["id"]))

        if sb_table_ok:
            payload = {
                "id": asset["id"],
                "drive_file_id": fid,
                "title": asset["title"],
                "mime_type": str(item.get("mimeType") or "video/mp4"),
                "file_size_bytes": int(asset.get("file_size_bytes") or 0),
                "duration_sec": float(asset.get("duration_sec") or 0.0),
                "width": int(asset.get("width") or 0),
                "height": int(asset.get("height") or 0),
                "drive_md5_checksum": str(asset.get("drive_md5_checksum") or ""),
                "drive_modified_time": str(asset.get("drive_modified_time") or ""),
                "drive_web_view_link": str(asset.get("drive_web_view_link") or ""),
                "thumbnail_url": str(item.get("thumbnailLink") or ""),
                "is_active": is_active,
                "upload_status": "ready",
                "created_at": str(asset.get("created_at") or utc_now()),
                "updated_at": utc_now(),
            }
            try:
                httpx.post(
                    f"{sb_url}/rest/v1/cloud_parkour_videos?on_conflict=drive_file_id",
                    headers={**sb_headers, "Prefer": "resolution=merge-duplicates,return=minimal"},
                    json=payload,
                    timeout=15.0,
                )
            except Exception as exc:
                print(f"[google_drive] Supabase upsert failed for {fid}: {exc}", flush=True)
        synced += 1

    # 3. Clean stale deleted Drive files from SQLite & Supabase
    with get_conn() as conn:
        stale_local = [
            row["id"]
            for row in conn.execute("SELECT id, drive_file_id FROM gameplay_assets WHERE source_type='google_drive'").fetchall()
            if row["drive_file_id"] not in live_ids
        ]
        if stale_local:
            conn.executemany("DELETE FROM gameplay_assets WHERE id=?", [(x,) for x in stale_local])
            removed += len(stale_local)
    if sb_table_ok:
        for fid, prev in sb_existing.items():
            if fid not in live_ids:
                try:
                    httpx.delete(
                        f"{sb_url}/rest/v1/cloud_parkour_videos?id=eq.{prev['id']}",
                        headers=sb_headers,
                        timeout=15.0,
                    )
                except Exception:
                    pass

    print(
        f"[google_drive] Synced '{DRIVE_FOLDER_NAME}': {synced} Drive video(s), "
        f"{active_count} active, {removed} stale removed (supabase_table={sb_table_ok}).",
        flush=True,
    )
    return {"ok": True, "count": synced, "active_count": active_count, "removed": removed, "supabase_table": sb_table_ok}


def _cleanup_stale_drive_cache() -> None:
    cache_dir = TEMP_DIR / "drive-cache"
    if not cache_dir.exists():
        return
    import time

    now = time.time()
    for cached in cache_dir.iterdir():
        if not cached.is_file():
            continue
        max_age = 2 * 60 * 60 if cached.name.endswith(".part") else 7 * 24 * 60 * 60
        try:
            if now - cached.stat().st_mtime > max_age:
                cached.unlink()
        except FileNotFoundError:
            continue


def create_upload_session(name: str, size: int, mime_type: str, origin: str = "") -> dict[str, Any]:
    filename = Path(name).name
    extension = Path(filename).suffix.lower()
    if not filename or extension not in SUPPORTED_VIDEO_EXTS:
        raise ValueError("Choose a supported video file (.mp4, .mov, .mkv, .webm, or .avi).")
    if size <= 0:
        raise ValueError("The selected video file is empty.")
    actual_mime = mime_type if mime_type.startswith("video/") else mimetypes.guess_type(filename)[0]
    actual_mime = actual_mime or "application/octet-stream"

    matches = [
        item
        for item in _video_files()
        if item.get("name") == filename and int(item.get("size") or 0) == size
    ]
    if matches:
        existing = _metadata_to_asset(matches[0])
        return {"duplicate": True, "existing": existing}

    folder_id = _ensure_folder()
    req_headers = {
        **_headers(),
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Type": actual_mime,
        "X-Upload-Content-Length": str(size),
    }
    clean_origin = (origin or os.getenv("PUBLIC_BASE_URL", "")).strip().rstrip("/")
    if clean_origin:
        req_headers["Origin"] = clean_origin
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
        response = client.post(
            f"{DRIVE_UPLOAD_API}/files",
            headers=req_headers,
            params={"uploadType": "resumable", "fields": "id,name,size,mimeType,createdTime,webViewLink"},
            json={"name": filename, "mimeType": actual_mime, "parents": [folder_id]},
        )
    _raise_drive_error(response)
    session_url = response.headers.get("Location")
    if not session_url:
        raise RuntimeError("Google Drive did not return a resumable upload session.")
    _validate_upload_url(session_url)
    return {"duplicate": False, "upload_url": session_url}


def upload_session_status(session_url: str, total_size: int) -> dict[str, Any]:
    if total_size <= 0:
        raise ValueError("Invalid Google Drive upload session.")
    _validate_upload_url(session_url)
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
        response = client.put(
            session_url,
            headers={"Content-Range": f"bytes */{total_size}", "Content-Length": "0"},
            content=b"",
        )
    if response.status_code in (200, 201):
        return {"status": response.status_code, "offset": total_size, "file_id": response.json().get("id", "")}
    if response.status_code == 308:
        match = re.fullmatch(r"bytes=0-(\d+)", response.headers.get("Range", ""), re.IGNORECASE)
        return {"status": 308, "offset": int(match.group(1)) + 1 if match else 0}
    if response.status_code in (404, 410):
        raise RuntimeError("The Google Drive upload session expired. Start the upload again.")
    _raise_drive_error(response)
    raise RuntimeError(f"Unexpected upload status HTTP {response.status_code}.")


def complete_upload(file_id: str) -> dict[str, Any]:
    file_id = _validate_file_id(file_id)
    item = _drive_request(
        "GET",
        f"{DRIVE_API}/files/{file_id}",
        params={"fields": "id,name,size,mimeType,createdTime,modifiedTime,md5Checksum,webViewLink,parents,videoMediaMetadata"},
    ).json()
    if not item.get("mimeType", "").startswith("video/"):
        raise ValueError("The completed Google Drive file is not a video.")
    folder_id = _ensure_folder()
    if folder_id not in item.get("parents", []):
        raise ValueError("The uploaded video is not in the Lapemint background library.")
    return _metadata_to_asset(item)


def rename_gameplay_asset(gameplay_id: str, title: str) -> dict[str, Any]:
    clean_title = Path(title.strip()).name
    if not clean_title:
        raise ValueError("Video name cannot be empty.")
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone()
        if not row:
            raise ValueError("Gameplay video not found.")
        if row["source_type"] == "google_drive":
            file_id = row["drive_file_id"]
        else:
            file_id = ""
    if file_id:
        _validate_file_id(file_id)
        _drive_request("PATCH", f"{DRIVE_API}/files/{file_id}", json={"name": clean_title})
    with get_conn() as conn:
        conn.execute("UPDATE gameplay_assets SET title=? WHERE id=?", (clean_title, gameplay_id))
        return dict(conn.execute("SELECT * FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone())


def delete_gameplay_asset(gameplay_id: str) -> None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone()
        if not row:
            return
        file_id = row["drive_file_id"] if row["source_type"] == "google_drive" else ""
    if file_id:
        _validate_file_id(file_id)
        _drive_request("DELETE", f"{DRIVE_API}/files/{file_id}")
    with get_conn() as conn:
        conn.execute("DELETE FROM gameplay_assets WHERE id=?", (gameplay_id,))
    if file_id:
        cache_dir = TEMP_DIR / "drive-cache"
        prefix = hashlib.sha256(file_id.encode("utf-8")).hexdigest()[:24]
        for cached in cache_dir.glob(f"{prefix}_*"):
            cached.unlink(missing_ok=True)


def download_gameplay_video(asset: dict[str, Any]) -> Path:
    file_id = _validate_file_id(asset["drive_file_id"])
    expected_size = int(asset.get("file_size_bytes") or 0)
    suffix = Path(asset.get("title") or "background.mp4").suffix.lower()
    if suffix not in SUPPORTED_VIDEO_EXTS:
        suffix = ".mp4"
    cache_dir = TEMP_DIR / "drive-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    _cleanup_stale_drive_cache()
    file_prefix = hashlib.sha256(file_id.encode("utf-8")).hexdigest()[:24]
    revision_source = asset.get("drive_md5_checksum") or asset.get("drive_modified_time") or str(expected_size)
    revision = hashlib.sha256(str(revision_source).encode("utf-8")).hexdigest()[:8]
    destination = cache_dir / f"{file_prefix}_{revision}{suffix}"
    with _DOWNLOAD_LOCKS_GUARD:
        lock = _DOWNLOAD_LOCKS.setdefault(file_id, threading.Lock())
    with lock:
        if destination.exists() and (not expected_size or destination.stat().st_size == expected_size):
            os.utime(destination, None)
            return destination
        partial = destination.with_suffix(destination.suffix + ".part")
        try:
            with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
                with client.stream(
                    "GET",
                    f"{DRIVE_API}/files/{file_id}",
                    params={"alt": "media"},
                    headers=_headers(),
                ) as response:
                    _raise_drive_error(response)
                    with partial.open("wb") as target:
                        for chunk in response.iter_bytes(8 * 1024 * 1024):
                            target.write(chunk)
            actual_size = partial.stat().st_size
            if actual_size <= 0 or (expected_size and actual_size != expected_size):
                raise RuntimeError("Downloaded gameplay video size did not match Google Drive metadata.")
            partial.replace(destination)
        except Exception:
            partial.unlink(missing_ok=True)
            raise
    return destination


async def stream_gameplay_video(file_id: str, range_header: str | None) -> StreamingResponse:
    import asyncio

    file_id = _validate_file_id(file_id)
    auth_headers = await asyncio.to_thread(_headers)
    client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0))
    request = client.build_request(
        "GET",
        f"{DRIVE_API}/files/{file_id}",
        params={"alt": "media"},
        headers={**auth_headers, **({"Range": range_header} if range_header else {})},
    )
    response = await client.send(request, stream=True)
    try:
        _raise_drive_error(response)
    except Exception:
        await response.aclose()
        await client.aclose()
        raise

    forwarded = {
        name: response.headers[name]
        for name in ("content-length", "content-range", "accept-ranges")
        if name in response.headers
    }
    forwarded["Content-Type"] = response.headers.get("content-type", "video/mp4")

    async def content():
        try:
            async for chunk in response.aiter_bytes(1024 * 1024):
                yield chunk
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(content(), status_code=response.status_code, headers=forwarded)


def extract_drive_folder_id(folder_input: str) -> str | None:
    raw = folder_input.strip()
    m = re.search(r"drive\.google\.com/drive(?:/u/\d+)?/folders/([A-Za-z0-9_-]+)", raw)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{18,}", raw) and "/" not in raw and "\\" not in raw:
        return raw
    return None


def link_drive_folder(folder_input: str) -> list[dict[str, Any]]:
    folder_id = extract_drive_folder_id(folder_input)
    if not folder_id:
        raise ValueError("Invalid Google Drive folder URL or ID.")
    _access_token()
    files: list[dict[str, Any]] = []
    page_token = ""
    while True:
        params: dict[str, str] = {
            "q": f"'{folder_id}' in parents and trashed=false",
            "pageSize": "1000",
            "orderBy": "createdTime desc",
            "fields": "nextPageToken,files(id,name,size,mimeType,createdTime,modifiedTime,md5Checksum,webViewLink,videoMediaMetadata)",
        }
        if page_token:
            params["pageToken"] = page_token
        payload = _drive_request("GET", f"{DRIVE_API}/files", params=params).json()
        files.extend(
            item
            for item in payload.get("files", [])
            if item.get("mimeType", "").startswith("video/")
        )
        page_token = payload.get("nextPageToken", "")
        if not page_token:
            break
    if not files:
        raise ValueError(
            "No video files found in that Google Drive folder (or reconnect Google in Connectors to grant Drive folder read access)."
        )
    return [_metadata_to_asset(item) for item in files]


def set_selected_gameplay(gameplay_id: str | None) -> None:
    with get_conn() as conn:
        if gameplay_id is not None:
            exists = conn.execute("SELECT id FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone()
            if not exists:
                raise ValueError("Gameplay video not found.")
        conn.execute("UPDATE gameplay_assets SET is_active=?", (1 if gameplay_id is None else 0,))
        if gameplay_id is not None:
            conn.execute("UPDATE gameplay_assets SET is_active=1 WHERE id=?", (gameplay_id,))
