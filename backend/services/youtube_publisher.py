"""YouTube Data API v3 OAuth 2.0 & Automated Daily Shorts Uploader."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

# Allow http://localhost OAuth callbacks and tolerant scope matching from Google Consent Screen
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from backend.db import get_conn, log_activity, utc_now
from backend.services.connectors import get_connector_with_secrets, save_connector_credentials

YT_SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive.readonly",
]

# Store temporary PKCE / OAuth flow state in memory for active auth sessions
_ACTIVE_FLOWS: dict[str, Flow] = {}
_LAST_FLOW_REDIRECT: str = "http://localhost:8000/api/connectors/youtube/oauth/callback"


def _youtube_oauth_redirect_uri(configured_uri: str) -> str:
    """Prefer the public deployment URL over a localhost URI saved on the connector."""
    public_base_url = (
        os.getenv("PUBLIC_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
    ).strip().rstrip("/")
    if not public_base_url:
        return configured_uri or _LAST_FLOW_REDIRECT

    from urllib.parse import urlsplit

    parsed = urlsplit(public_base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path or parsed.query or parsed.fragment:
        raise ValueError("PUBLIC_BASE_URL must be an origin such as https://example.onrender.com.")
    return f"{public_base_url}/api/connectors/youtube/oauth/callback"


def _build_google_creds(require_oauth: bool = True) -> Credentials | None:
    yt = get_connector_with_secrets("youtube")
    tok = (yt or {}).get("_secrets", {}).get("oauth_token_json")
    if not tok:
        if require_oauth:
            raise RuntimeError(
                "Full Google YouTube authorization is required for upload/edit/delete/private audience stats. "
                "Open Connectors -> YouTube and click 'Google Sign-In (Desktop / 1-Click)' or Web OAuth."
            )
        return None
    creds = Credentials.from_authorized_user_info(json.loads(tok))
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        save_connector_credentials("youtube", secret_updates={"oauth_token_json": creds.to_json()})
    return creds


def _finalize_creds(creds: Credentials) -> dict[str, Any]:
    youtube = build("youtube", "v3", credentials=creds)
    ch_resp = youtube.channels().list(part="snippet,statistics", mine=True).execute()
    items = ch_resp.get("items", [])
    ch_title = items[0]["snippet"]["title"] if items else "Connected Channel"
    ch_id = items[0]["id"] if items else ""
    ch_custom = items[0]["snippet"].get("customUrl", "") if items else ""
    ch_url = f"https://www.youtube.com/{ch_custom}" if ch_custom else (f"https://www.youtube.com/channel/{ch_id}" if ch_id else "")

    cfg_up: dict[str, Any] = {"channel_title": ch_title, "channel_id": ch_id}
    if ch_url:
        cfg_up["channel_url"] = ch_url

    save_connector_credentials(
        "youtube",
        config_updates=cfg_up,
        secret_updates={"oauth_token_json": creds.to_json()},
        status="connected",
        last_error="",
    )
    log_activity("System", f"Connected full YouTube Studio access: {ch_title}")
    return {"channel_title": ch_title, "channel_id": ch_id, "channel_url": ch_url}


def start_youtube_oauth() -> str:
    """Create Google OAuth authorization URL using stored Client ID & Secret."""
    global _LAST_FLOW_REDIRECT
    yt = get_connector_with_secrets("youtube")
    if not yt:
        raise ValueError("YouTube connector not found.")
    cfg = yt["config"]
    sec = yt["_secrets"]
    client_id = cfg.get("client_id", "").strip()
    client_secret = sec.get("client_secret", "").strip()
    redirect_uri = _youtube_oauth_redirect_uri((cfg.get("redirect_uri") or "").strip())
    if not client_id or not client_secret:
        raise ValueError("Enter your Google OAuth Client ID and Client Secret in the YouTube connector first.")

    client_config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }
    flow = Flow.from_client_config(client_config, scopes=YT_SCOPES, redirect_uri=redirect_uri)
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    _ACTIVE_FLOWS[state] = flow
    _LAST_FLOW_REDIRECT = redirect_uri
    return auth_url


def finish_youtube_oauth(state: str, full_callback_url: str) -> dict[str, Any]:
    """Exchange OAuth code for credentials and store encrypted refresh token."""
    flow = _ACTIVE_FLOWS.pop(state, None)
    if not flow:
        raise ValueError("OAuth session expired or invalid state. Please retry Google Sign-In.")
    # Ensure callback host matches registered redirect_uri (localhost vs 127.0.0.1)
    fixed_url = full_callback_url
    if "127.0.0.1:" in fixed_url and "localhost:" in (flow.redirect_uri or ""):
        fixed_url = fixed_url.replace("127.0.0.1:", "localhost:", 1)
    flow.fetch_token(authorization_response=fixed_url)
    return _finalize_creds(flow.credentials)


def exchange_youtube_oauth_manual(callback_url_or_code: str) -> dict[str, Any]:
    """Complete OAuth cleanly when the user pastes either the full callback URL (?code=...) or raw code."""
    import urllib.parse
    raw = callback_url_or_code.strip()
    if not raw:
        raise ValueError("Paste the redirected browser URL containing ?code=... or the authorization code.")

    yt = get_connector_with_secrets("youtube")
    cfg = (yt or {}).get("config", {})
    sec = (yt or {}).get("_secrets", {})
    client_id = cfg.get("client_id", "").strip()
    client_secret = sec.get("client_secret", "").strip()
    if not client_id or not client_secret:
        raise ValueError("Client ID and Client Secret are required.")

    if raw.startswith("http://") or raw.startswith("https://"):
        parsed = urllib.parse.urlparse(raw)
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [""])[0]
        state = (qs.get("state") or [""])[0]
        inferred_redirect = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if state and state in _ACTIVE_FLOWS:
            flow = _ACTIVE_FLOWS.pop(state)
            flow.fetch_token(authorization_response=raw)
            return _finalize_creds(flow.credentials)
    else:
        code = raw
        inferred_redirect = (cfg.get("redirect_uri") or _LAST_FLOW_REDIRECT).strip()

    if not code:
        raise ValueError("No OAuth 'code' found in the pasted URL.")

    client_config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [inferred_redirect],
        }
    }
    flow = Flow.from_client_config(client_config, scopes=YT_SCOPES, redirect_uri=inferred_redirect)
    flow.fetch_token(code=code)
    return _finalize_creds(flow.credentials)


def _run_loopback_oauth_sync() -> dict[str, Any]:
    """Run InstalledAppFlow on a local loopback port (Desktop OAuth clients or custom localhost port)."""
    import urllib.parse
    yt = get_connector_with_secrets("youtube")
    if not yt:
        raise ValueError("YouTube connector not found.")
    cfg = yt["config"]
    sec = yt["_secrets"]
    client_id = cfg.get("client_id", "").strip()
    client_secret = sec.get("client_secret", "").strip()
    client_type = cfg.get("client_type", "web")
    redir = (cfg.get("redirect_uri") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("Enter your Google OAuth Client ID & Secret (or import client_secret.json) first.")

    # Extract explicit custom loopback port if user configured e.g. http://localhost:8080/
    port = 0
    if redir:
        parsed = urllib.parse.urlparse(redir)
        if parsed.port and parsed.port != 8000:
            port = int(parsed.port)
    if client_type == "web" and port == 0:
        raise ValueError(
            "Your OAuth Client is set to 'Web Application' (which blocks random ports like :57039). "
            "Register http://localhost:8000/api/connectors/youtube/oauth/callback in Google Cloud Console and click 'Connect YouTube (Web OAuth)', "
            "OR create a 'Desktop app' OAuth Client ID instead."
        )

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }
    flow = InstalledAppFlow.from_client_config(client_config, scopes=YT_SCOPES)
    creds = flow.run_local_server(port=port, open_browser=True, timeout_seconds=180, prompt="consent")
    return _finalize_creds(creds)


async def start_youtube_loopback_oauth() -> dict[str, Any]:
    return await asyncio.to_thread(_run_loopback_oauth_sync)


def _upload_sync(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "public",
    publish_at_iso: str | None = None,
) -> dict[str, Any]:
    creds = _build_google_creds(require_oauth=True)

    youtube = build("youtube", "v3", credentials=creds)
    eff_privacy = "private" if publish_at_iso else (privacy_status if privacy_status in ("public", "unlisted", "private") else "public")
    status_obj: dict[str, Any] = {
        "privacyStatus": eff_privacy,
        "selfDeclaredMadeForKids": False,
    }
    if publish_at_iso:
        status_obj["publishAt"] = publish_at_iso

    desc_final = description.strip()
    if "#shorts" not in desc_final.lower():
        desc_final = f"{desc_final}\n\n#shorts #hindishorts".strip()

    clean_tags = [str(t).strip().lstrip("#") for t in (tags or []) if str(t).strip()][:20]
    body = {
        "snippet": {
            "title": title[:95],
            "description": desc_final[:4900],
            "tags": clean_tags,
            "categoryId": "20",  # Gaming
            "defaultLanguage": "hi",
            "defaultAudioLanguage": "hi",
        },
        "status": status_obj,
    }

    media = MediaFileUpload(str(video_path), chunksize=4 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        _status, response = req.next_chunk()

    vid_id = response["id"]
    return {
        "youtube_video_id": vid_id,
        "youtube_url": f"https://www.youtube.com/shorts/{vid_id}",
        "privacy_status": eff_privacy,
        "publish_at": publish_at_iso,
        "applied_title": title[:95],
        "applied_description": desc_final[:4900],
        "applied_tags": clean_tags,
    }


async def publish_project_to_youtube(
    project_id: str,
    privacy_status: str = "public",
    publish_at_iso: str | None = None,
    title_override: str | None = None,
    description_override: str | None = None,
    tags_override: list[str] | None = None,
    by_agent: str = "System",
) -> dict[str, Any]:
    """Upload a finished Gallery project to the connected YouTube channel."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise ValueError("Project not found")
    proj = dict(row)
    # Duplicate-upload prevention: never upload the same project twice if YouTube already confirmed it
    if proj.get("youtube_video_id"):
        existing_id = str(proj["youtube_video_id"])
        existing_url = str(proj.get("youtube_url") or f"https://www.youtube.com/shorts/{existing_id}")
        return {
            "youtube_video_id": existing_id,
            "youtube_url": existing_url,
            "privacy_status": privacy_status,
            "publish_at": proj.get("scheduled_for") or publish_at_iso,
            "duplicate_prevented": True,
        }
    video_path = Path(proj.get("video_path") or "")
    if not video_path.exists():
        raise FileNotFoundError("Rendered MP4 does not exist on disk.")

    script_obj = json.loads(proj.get("script_json") or "{}")
    title = (title_override or "").strip() or script_obj.get("title_hindi") or proj["title"]
    desc = (description_override or "").strip() or script_obj.get("description_hindi") or f"{title} #shorts"
    tags = tags_override if (tags_override and len(tags_override) > 0) else (script_obj.get("tags") or ["shorts", "hindi", "minecraft"])

    res = await asyncio.to_thread(_upload_sync, video_path, title, desc, tags, privacy_status, publish_at_iso)
    now = utc_now()
    p_status = "scheduled" if publish_at_iso else "published"
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE projects
            SET youtube_video_id = ?, youtube_url = ?, publish_status = ?,
                scheduled_for = ?, published_at = ?, status = 'published', updated_at = ?
            WHERE id = ?
            """,
            (res["youtube_video_id"], res["youtube_url"], p_status, publish_at_iso, now, now, project_id),
        )
    verb = f'Scheduled "{title}" for {publish_at_iso}' if publish_at_iso else f'Published "{title}" ({res.get("privacy_status", privacy_status)})'
    log_activity(by_agent, f'{verb} -> {res["youtube_url"]}', project_id=project_id)
    return res


async def upload_custom_video_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str],
    privacy_status: str = "public",
    publish_at_iso: str | None = None,
) -> dict[str, Any]:
    """Direct upload from the VidIQ Growth / Upload tab for any MP4."""
    if not video_path.exists():
        raise FileNotFoundError("Video file not found on disk.")
    res = await asyncio.to_thread(_upload_sync, video_path, title, description, tags, privacy_status, publish_at_iso)
    log_activity("System", f'Uploaded "{title}" to YouTube via Growth Studio: {res["youtube_url"]}')
    return res


def _list_videos_and_audience_sync(max_results: int = 50) -> dict[str, Any]:
    creds = _build_google_creds(require_oauth=False)
    if not creds:
        # Public fallback from stored channel analytics if handle/sign-up connected
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM channels WHERE role = 'mine' LIMIT 1").fetchone()
        if not row:
            return {"oauth_connected": False, "channel": None, "videos": [], "audience": {}}
        vids = json.loads(row["videos_json"] or "[]")
        summary = json.loads(row["analytics_summary_json"] or "{}")
        return {
            "oauth_connected": False,
            "channel": {
                "channel_id": row["channel_id"],
                "title": row["title"],
                "description": row["description"],
                "subscriber_count": row["subscriber_count"],
                "video_count": row["video_count"],
                "url_or_handle": row["url_or_handle"],
            },
            "videos": vids,
            "summary": summary,
            "audience": {},
        }

    youtube = build("youtube", "v3", credentials=creds)
    ch_resp = youtube.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
    items = ch_resp.get("items", [])
    if not items:
        return {"oauth_connected": True, "channel": None, "videos": [], "audience": {}}
    ch = items[0]
    uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    video_ids: list[str] = []
    next_tok = None
    while len(video_ids) < max_results:
        pl = youtube.playlistItems().list(part="contentDetails", playlistId=uploads_pl, maxResults=50, pageToken=next_tok).execute()
        for it in pl.get("items", []):
            video_ids.append(it["contentDetails"]["videoId"])
        next_tok = pl.get("nextPageToken")
        if not next_tok:
            break

    videos: list[dict[str, Any]] = []
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        v_resp = youtube.videos().list(part="snippet,statistics,status,contentDetails", id=",".join(batch)).execute()
        for v in v_resp.get("items", []):
            vs = v.get("statistics", {})
            vsn = v.get("snippet", {})
            vst = v.get("status", {})
            thumbs = vsn.get("thumbnails") or {}
            thumb_url = (thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
            videos.append({
                "video_id": v["id"],
                "title": vsn.get("title", ""),
                "description": vsn.get("description", ""),
                "tags": vsn.get("tags", []),
                "category_id": vsn.get("categoryId", "20"),
                "published_at": vsn.get("publishedAt", ""),
                "privacy_status": vst.get("privacyStatus", "public"),
                "views": int(vs.get("viewCount", 0)),
                "likes": int(vs.get("likeCount", 0)),
                "comments": int(vs.get("commentCount", 0)),
                "duration_iso": v.get("contentDetails", {}).get("duration", ""),
                "thumbnail": thumb_url,
                "url": f"https://www.youtube.com/watch?v={v['id']}",
            })

    audience: dict[str, Any] = {"countries": [], "demographics": []}
    try:
        yt_an = build("youtubeAnalytics", "v2", credentials=creds)
        vid_rep = yt_an.reports().query(
            ids="channel==MINE",
            startDate="2025-01-01",
            endDate="2027-12-31",
            metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained",
            dimensions="video",
            maxResults=100,
            sort="-views",
        ).execute()
        cols = [c["name"] for c in vid_rep.get("columnHeaders", [])]
        by_vid = {dict(zip(cols, r)).get("video"): dict(zip(cols, r)) for r in vid_rep.get("rows", [])}
        for v in videos:
            if v["video_id"] in by_vid:
                p = by_vid[v["video_id"]]
                v["avg_view_duration_sec"] = p.get("averageViewDuration", 0)
                v["avg_view_percentage"] = p.get("averageViewPercentage", 0)
                v["subscribers_gained"] = p.get("subscribersGained", 0)
                v["watch_minutes"] = p.get("estimatedMinutesWatched", 0)

        try:
            country_rep = yt_an.reports().query(
                ids="channel==MINE", startDate="2025-01-01", endDate="2027-12-31",
                metrics="views", dimensions="country", maxResults=8, sort="-views"
            ).execute()
            audience["countries"] = [{"country": r[0], "views": r[1]} for r in country_rep.get("rows", [])]
        except Exception:
            pass

        try:
            demo_rep = yt_an.reports().query(
                ids="channel==MINE", startDate="2025-01-01", endDate="2027-12-31",
                metrics="viewerPercentage", dimensions="ageGroup,gender", sort="-viewerPercentage"
            ).execute()
            audience["demographics"] = [{"age_group": r[0], "gender": r[1], "pct": r[2]} for r in demo_rep.get("rows", [])]
        except Exception:
            pass
    except Exception:
        pass

    return {
        "oauth_connected": True,
        "channel": {
            "channel_id": ch["id"],
            "title": ch["snippet"].get("title", ""),
            "description": ch["snippet"].get("description", ""),
            "subscriber_count": int(ch["statistics"].get("subscriberCount", 0)),
            "video_count": int(ch["statistics"].get("videoCount", 0)),
            "total_views": int(ch["statistics"].get("viewCount", 0)),
        },
        "videos": videos,
        "audience": audience,
    }


async def list_my_youtube_videos_full(max_results: int = 50) -> dict[str, Any]:
    return await asyncio.to_thread(_list_videos_and_audience_sync, max_results)


def _update_video_sync(video_id: str, title: str, description: str, tags: list[str], privacy_status: str) -> dict[str, Any]:
    creds = _build_google_creds(require_oauth=True)
    youtube = build("youtube", "v3", credentials=creds)
    cur = youtube.videos().list(part="snippet,status", id=video_id).execute()
    items = cur.get("items", [])
    if not items:
        raise ValueError(f"Video {video_id} not found on your channel.")
    v = items[0]
    snippet = v.get("snippet", {})
    status = v.get("status", {})
    if title.strip():
        snippet["title"] = title.strip()[:98]
    if description is not None:
        snippet["description"] = description[:4950]
    if tags is not None:
        snippet["tags"] = [t.strip() for t in tags if t.strip()][:20]
    if privacy_status in ("public", "unlisted", "private"):
        status["privacyStatus"] = privacy_status
    upd = youtube.videos().update(part="snippet,status", body={"id": video_id, "snippet": snippet, "status": status}).execute()
    log_activity("System", f'Edited YouTube video "{snippet.get("title", video_id)}" ({privacy_status})')
    return {"ok": True, "video_id": upd["id"], "title": upd["snippet"]["title"], "privacy_status": upd["status"]["privacyStatus"]}


async def update_youtube_video(video_id: str, title: str, description: str, tags: list[str], privacy_status: str) -> dict[str, Any]:
    return await asyncio.to_thread(_update_video_sync, video_id, title, description, tags, privacy_status)


def _delete_video_sync(video_id: str) -> dict[str, Any]:
    creds = _build_google_creds(require_oauth=True)
    youtube = build("youtube", "v3", credentials=creds)
    youtube.videos().delete(id=video_id).execute()
    log_activity("System", f"Deleted YouTube video {video_id}", level="warn")
    return {"ok": True, "deleted_id": video_id}


async def delete_youtube_video(video_id: str) -> dict[str, Any]:
    return await asyncio.to_thread(_delete_video_sync, video_id)

