"""FastAPI Entrypoint for the Auto-Shorts AI Studio."""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
import secrets
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.config import DEFAULT_CATEGORIES, FRONTEND_DIST_DIR, GAMEPLAY_DIR, TEMP_DIR
from backend.db import (
    get_all_agent_skills_overview,
    get_conn,
    get_kairo_directives,
    get_setting,
    init_db,
    log_activity,
    set_setting,
    utc_now,
)
from backend.services.channel_analyzer import analyze_channel, get_channels_overview, research_next_topics
from backend.services.channel_strategist import analyze_channel_and_instruct_team
from backend.services.connectors import (
    CONNECTOR_TEMPLATES,
    add_custom_connector,
    auto_detect_environment,
    delete_custom_connector,
    elevenlabs_auth_action,
    elevenlabs_signout,
    import_youtube_oauth_client_json,
    initialize_connector_store,
    list_connectors,
    save_connector_credentials,
    scan_localhost_ports,
    test_connector,
    vidiq_auth_action,
    vidiq_signout,
    youtube_direct_auth_action,
    youtube_signout,
)
from backend.services.director_engine import reject_and_cleanup
from backend.services.supabase_backup import (
    restore_studio_state_from_supabase,
    start_studio_backup_loop,
    stop_studio_backup_loop,
)
from backend.services.hr_director import run_full_hr_studio_inspection
from backend.services.image_indexer import (
    analyze_unanalyzed_images,
    ingest_zip_or_uploads,
    list_images,
    list_packs_and_summary,
    retag_pack_minecraft_taxonomy,
    scan_folder_into_pack,
)
from backend.services.image_scout import scout_images_for_script, scout_minecraft_words
from backend.services.ai_gateway import (
    get_provider_settings,
    get_usage_history,
    invalidate_provider_cache,
    list_provider_models,
    test_provider,
    update_provider,
)
from backend.services.google_drive import (
    complete_upload,
    create_upload_session,
    delete_gameplay_asset,
    drive_status,
    extract_drive_folder_id,
    link_drive_folder,
    list_drive_gameplay_assets,
    rename_gameplay_asset,
    set_selected_gameplay,
    stream_gameplay_video,
    upload_session_status,
)
from backend.services.llm_router import active_model_summary
from backend.services.pipeline_runner import (
    cancel_all_tasks,
    launch_production_task,
    run_full_autonomous_cycle,
    run_production_stage,
    set_auto_continuous_mode,
    start_scheduler,
    sync_daily_scheduler,
    track_cycle_task,
)
from backend.services.post_editor import apply_final_video_speed
from backend.services.upload_strategist import (
    analyze_channel_audience_active_windows,
    atlas_publish_approved_project,
    prepare_upload_strategy,
)
from backend.services.vidiq_engine import (
    generate_vidiq_daily_ideas,
    get_vidiq_dashboard,
    research_vidiq_keywords,
)
from backend.services.video_editor import list_gameplay_assets, register_gameplay_video, scan_gameplay_folder
from backend.services.voice_engine import VOICE_PRESETS, generate_voice_preview, get_voice_settings_snapshot
from backend.services.youtube_publisher import (
    delete_youtube_video,
    exchange_youtube_oauth_manual,
    finish_youtube_oauth,
    list_my_youtube_videos_full,
    publish_project_to_youtube,
    start_youtube_loopback_oauth,
    start_youtube_oauth,
    update_youtube_video,
    upload_custom_video_to_youtube,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await asyncio.to_thread(restore_studio_state_from_supabase)
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE projects
            SET status = 'rejected',
                rejection_reason = 'Interrupted by server restart',
                stage_detail = 'Interrupted by server restart — please generate again.',
                updated_at = ?
            WHERE status IN ('scouting', 'voice', 'matching', 'editing')
            """,
            (utc_now(),),
        )
    initialize_connector_store()
    try:
        retag_pack_minecraft_taxonomy()
    except Exception:
        pass
    await auto_detect_environment()
    start_scheduler()
    start_studio_backup_loop()
    try:
        yield
    finally:
        await stop_studio_backup_loop()


app = FastAPI(title="Auto-Shorts AI Studio", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/healthz")
async def health_check():
    return {"status": "ok"}


@app.middleware("http")
async def require_app_auth(request: Request, call_next):
    auth_required = os.getenv("APP_AUTH_REQUIRED", "").lower() in {"1", "true", "yes"}
    if not auth_required or request.url.path == "/healthz":
        return await call_next(request)

    expected_username = os.getenv("APP_USERNAME", "")
    expected_password = os.getenv("APP_PASSWORD", "")
    if not expected_username or not expected_password:
        return PlainTextResponse("Application authentication is not configured.", status_code=503)

    authorization = request.headers.get("authorization", "")
    scheme, separator, encoded_credentials = authorization.partition(" ")
    if scheme.lower() != "basic" or not separator:
        encoded_credentials = ""

    try:
        credentials = base64.b64decode(encoded_credentials, validate=True).decode("utf-8")
        username, password = credentials.split(":", 1)
    except (ValueError, UnicodeDecodeError, binascii.Error):
        username, password = "", ""

    valid_username = secrets.compare_digest(username.encode(), expected_username.encode())
    valid_password = secrets.compare_digest(password.encode(), expected_password.encode())
    if not (valid_username and valid_password):
        return PlainTextResponse(
            "Authentication required.",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Auto-Shorts AI Studio"'},
        )

    return await call_next(request)


def _studio_snapshot() -> dict[str, Any]:
    with get_conn() as conn:
        agents = [dict(r) for r in conn.execute("SELECT * FROM agent_states").fetchall()]
        projects = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY updated_at DESC LIMIT 80").fetchall()]
        logs = [dict(r) for r in conn.execute("SELECT * FROM activity_logs ORDER BY id DESC LIMIT 40").fetchall()]
        sched_row = dict(conn.execute("SELECT * FROM schedule_config WHERE id = 'daily'").fetchone())

    parsed_projects = []
    for p in projects:
        p["script"] = json.loads(p.pop("script_json") or "{}")
        p["matched_beats"] = json.loads(p.pop("matched_beats_json") or "[]")
        p["word_timings"] = json.loads(p.pop("word_timings_json") or "[]")
        p["seo"] = json.loads(p.pop("seo_json", "{}") or "{}")
        parsed_projects.append(p)

    sched_row["categories"] = json.loads(sched_row.pop("categories_json") or "[]")
    return {
        "model_summary": active_model_summary(),
        "agents": agents,
        "projects": parsed_projects,
        "logs": logs,
        "schedule": sched_row,
        "settings": {
            "caption_script_mode": get_setting("caption_script_mode", "hinglish"),
            "manual_approval_gate": get_setting("manual_approval_gate", "0") == "1",
            "auto_continuous_mode": get_setting("auto_continuous_mode", "0") == "1",
            "auto_cleanup_rejected": get_setting("auto_cleanup_rejected", "1") == "1",
            "selected_category": get_setting("selected_category", "Minecraft Mysteries"),
            "active_categories": json.loads(get_setting("active_categories", json.dumps(DEFAULT_CATEGORIES))),
            "video_speed": float(get_setting("video_speed", "1.00") or 1.0),
        },
        "voice_config": get_voice_settings_snapshot(),
        "kairo_directives": get_kairo_directives(),
        "pack_summary": list_packs_and_summary(),
        "gameplay_count": len(list_gameplay_assets()),
    }


@app.get("/api/studio/state")
async def api_studio_state():
    return _studio_snapshot()


@app.get("/api/events")
async def api_events():
    """Server-Sent Events stream keeping the Virtual AI Office UI live at 1s resolution."""
    async def event_gen():
        while True:
            payload = json.dumps(_studio_snapshot(), ensure_ascii=False)
            yield f"data: {payload}\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


class SettingsUpdate(BaseModel):
    caption_script_mode: str | None = None
    manual_approval_gate: bool | None = None
    auto_cleanup_rejected: bool | None = None
    selected_category: str | None = None
    active_categories: list[str] | None = None
    voice_name: str | None = None
    voice_preset: str | None = None
    voice_pitch_semitones: float | None = None
    voice_speed: float | None = None
    video_speed: float | None = None


@app.post("/api/settings")
async def api_update_settings(body: SettingsUpdate):
    if body.caption_script_mode is not None:
        set_setting("caption_script_mode", body.caption_script_mode)
    if body.manual_approval_gate is not None:
        set_setting("manual_approval_gate", "1" if body.manual_approval_gate else "0")
    if body.auto_cleanup_rejected is not None:
        set_setting("auto_cleanup_rejected", "1" if body.auto_cleanup_rejected else "0")
    if body.selected_category is not None:
        set_setting("selected_category", body.selected_category)
    if body.active_categories is not None:
        set_setting("active_categories", json.dumps(body.active_categories))
    if body.voice_name is not None:
        set_setting("voice_name", body.voice_name)
        save_connector_credentials("elevenlabs", config_updates={"free_voice": body.voice_name})
    if body.voice_preset is not None:
        set_setting("voice_preset", body.voice_preset)
        if body.voice_preset in VOICE_PRESETS and body.voice_pitch_semitones is None and body.voice_speed is None:
            p_def = VOICE_PRESETS[body.voice_preset]
            set_setting("voice_pitch_semitones", str(p_def["pitch"]))
            set_setting("voice_speed", str(p_def["speed"]))
    if body.voice_pitch_semitones is not None:
        set_setting("voice_pitch_semitones", str(body.voice_pitch_semitones))
    if body.voice_speed is not None:
        set_setting("voice_speed", str(body.voice_speed))
    if body.video_speed is not None:
        clamped = max(0.75, min(1.60, round(float(body.video_speed), 2)))
        set_setting("video_speed", f"{clamped:.2f}")
    return _studio_snapshot()


@app.post("/api/voice/preview")
async def api_voice_preview():
    try:
        mp3_path = await generate_voice_preview()
        return FileResponse(mp3_path, media_type="audio/mpeg")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/scout-images")
async def api_scout_project_images(project_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT title, script_json FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    script_obj = json.loads(row["script_json"] or "{}")
    return await scout_images_for_script(project_id, row["title"], script_obj)


# --- Pipeline & Project Actions ---
class RunPipelineReq(BaseModel):
    category: str | None = None
    custom_topic: str = ""
    auto_publish: bool = False


@app.post("/api/pipeline/run")
async def api_run_pipeline(body: RunPipelineReq):
    from backend.services.llm_router import _pick_ai_connector
    if not _pick_ai_connector(require_vision=False):
        raise HTTPException(
            status_code=400,
            detail=(
                "No AI provider is ready. Open Connectors → Multi-provider AI Gateway, "
                "enable a provider with a saved API key, load its current model catalog, "
                "select a text model, and save the settings. If providers are cooling down, retry later."
            ),
        )
    t = asyncio.create_task(
        run_full_autonomous_cycle(
            category=body.category,
            custom_topic=body.custom_topic,
            auto_publish=body.auto_publish,
        )
    )
    track_cycle_task(t)
    return {"status": "started"}


@app.post("/api/pipeline/cancel-all")
async def api_cancel_all_tasks():
    return await cancel_all_tasks(turn_off_auto=True)


class AutoModeReq(BaseModel):
    enabled: bool


@app.post("/api/pipeline/auto-mode")
async def api_toggle_auto_mode(body: AutoModeReq):
    try:
        return await set_auto_continuous_mode(body.enabled)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/approve")
async def api_approve_project(project_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    status = row["status"]
    if status == "script_pending":
        with get_conn() as conn:
            conn.execute("UPDATE projects SET status = 'approved', updated_at = ? WHERE id = ?", (utc_now(), project_id))
        log_activity("Admin", f'Manually approved script "{row["title"]}"', project_id=project_id)
        launch_production_task(project_id)
        return {"status": "approved"}
    if status == "director_review":
        with get_conn() as conn:
            conn.execute("UPDATE projects SET status = 'gallery', updated_at = ? WHERE id = ?", (utc_now(), project_id))
        log_activity("Admin", f'Manually approved video "{row["title"]}" to Gallery', project_id=project_id)
        return {"status": "gallery"}
    return {"status": status}


class RejectReq(BaseModel):
    reason: str = "Rejected by Admin"


@app.post("/api/projects/{project_id}/reject")
async def api_reject_project(project_id: str, body: RejectReq):
    from backend.services.script_writer import record_max_rejection_analysis
    with get_conn() as conn:
        row = conn.execute("SELECT title, topic, status, category, script_json FROM projects WHERE id = ?", (project_id,)).fetchone()
    prev_status = row["status"] if row else ""
    prev_cat = row["category"] if row else None
    res = await reject_and_cleanup(project_id, body.reason, by_agent="Admin")
    if row and prev_status in ("script_pending", "researching", "approved"):
        try:
            await record_max_rejection_analysis(row["title"], row["topic"], body.reason, json.loads(row["script_json"] or "{}"))
        except Exception:
            pass
    # Only auto-create a fresh script if Auto Mode is ON; when Auto is OFF, script cancellation stops cleanly
    auto_on = get_setting("auto_continuous_mode", "0") == "1"
    if auto_on and prev_status in ("script_pending", "researching", "approved"):
        log_activity("System", "Script rejected while Auto ON — Nova & Echo automatically improvising a fresh script...")
        track_cycle_task(asyncio.create_task(run_full_autonomous_cycle(category=prev_cat)))
    elif not auto_on and prev_status in ("script_pending", "researching", "approved"):
        log_activity("System", "Script cancelled (Auto is OFF) — lessons saved for next run, employees stopped.")
    return res


class PublishReq(BaseModel):
    mode: str = "auto"  # auto | public | scheduled
    privacy_status: str = ""
    publish_at_iso: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    force_reanalyze: bool = False


class ProjectSpeedReq(BaseModel):
    speed: float = 1.0


@app.post("/api/projects/{project_id}/speed")
async def api_set_project_speed(project_id: str, body: ProjectSpeedReq):
    try:
        return await apply_final_video_speed(project_id, body.speed)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/atlas/audience-windows")
async def api_atlas_audience_windows(refresh: bool = False):
    try:
        return await analyze_channel_audience_active_windows(force_refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/atlas-analyze")
async def api_atlas_analyze_project(project_id: str):
    try:
        return await prepare_upload_strategy(project_id, force_audience_refresh=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/publish")
async def api_publish_project(project_id: str, body: PublishReq):
    try:
        eff_mode = (body.mode or "auto").strip().lower()
        if eff_mode == "auto" and body.privacy_status in ("public", "scheduled"):
            eff_mode = body.privacy_status
        return await atlas_publish_approved_project(
            project_id,
            mode=eff_mode,
            title=body.title,
            description=body.description,
            tags=body.tags,
            publish_at_iso=body.publish_at_iso,
            force_reanalyze=body.force_reanalyze,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- Media Serving for Gallery & Thumbnails ---
@app.get("/api/media/project/{project_id}/video")
async def api_project_video(project_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT video_path FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row or not row["video_path"] or not Path(row["video_path"]).exists():
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(row["video_path"], media_type="video/mp4")


@app.get("/api/media/project/{project_id}/thumb")
async def api_project_thumb(project_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT thumb_path FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row or not row["thumb_path"] or not Path(row["thumb_path"]).exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(row["thumb_path"], media_type="image/jpeg")


@app.get("/api/media/image/{image_id}")
async def api_image_preview(image_id: str, full: bool = False):
    with get_conn() as conn:
        row = conn.execute("SELECT thumb_path, file_path FROM image_assets WHERE id = ?", (image_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Image not found")
    thumb_cand = Path(row["thumb_path"]) if row["thumb_path"] else None
    orig_cand = Path(row["file_path"]) if row["file_path"] else None
    target = orig_cand if (full or not thumb_cand or not thumb_cand.exists()) else thumb_cand
    if target is None:
        raise HTTPException(status_code=404, detail="File missing on disk")
    if not target.exists() and orig_cand is not None:
        from backend.services.supabase_backup import ensure_local_file_from_supabase
        await asyncio.to_thread(ensure_local_file_from_supabase, orig_cand)
        target = orig_cand
    if not target.exists():
        raise HTTPException(status_code=404, detail="File missing on disk")
    return FileResponse(target)


@app.get("/api/media/gameplay/{gameplay_id}/thumb")
async def api_gameplay_thumb(gameplay_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT thumb_path FROM gameplay_assets WHERE id = ?", (gameplay_id,)).fetchone()
    if not row or not row["thumb_path"] or not Path(row["thumb_path"]).exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(row["thumb_path"], media_type="image/jpeg")


@app.get("/api/media/gameplay/{gameplay_id}/video")
async def api_gameplay_video(gameplay_id: str, request: Request):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM gameplay_assets WHERE id=?", (gameplay_id,)).fetchone()
    if not row or not row["file_path"]:
        raise HTTPException(status_code=404, detail="Gameplay video file not found")
    fp = Path(row["file_path"])
    if not fp.exists():
        from backend.services.supabase_backup import ensure_local_file_from_supabase
        await asyncio.to_thread(ensure_local_file_from_supabase, fp)
    if not fp.exists():
        raise HTTPException(status_code=404, detail="Gameplay video file not found")
    return FileResponse(fp, media_type="video/mp4")


# --- Connectors Hub (ChatGPT-Style) ---
@app.get("/api/connectors")
async def api_list_connectors():
    return {"connectors": list_connectors(), "templates": CONNECTOR_TEMPLATES}


@app.get("/api/ai/providers")
async def api_ai_providers():
    try:
        return get_provider_settings()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/ai/providers/{provider_id}/models")
async def api_ai_provider_models(provider_id: str):
    try:
        return {"models": await list_provider_models(provider_id, refresh=True)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class AIProviderUpdateReq(BaseModel):
    enabled: bool
    priority: int
    model: str = ""
    vision_model: str = ""
    api_key: str | None = None


@app.put("/api/ai/providers/{provider_id}")
async def api_ai_provider_update(provider_id: str, body: AIProviderUpdateReq):
    try:
        provider = update_provider(
            provider_id,
            enabled=body.enabled,
            priority=body.priority,
            model=body.model,
            vision_model=body.vision_model,
            api_key=body.api_key,
        )
        return {"provider": provider}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/ai/providers/{provider_id}/test")
async def api_ai_provider_test(provider_id: str):
    try:
        return await test_provider(provider_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/ai/usage")
async def api_ai_usage(days: int = Query(default=7, ge=1, le=90)):
    try:
        return get_usage_history(days)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/connectors/autodetect")
async def api_autodetect():
    return await auto_detect_environment()


class ConnectorUpdateReq(BaseModel):
    config: dict[str, Any] | None = None
    secrets: dict[str, str] | None = None


@app.post("/api/connectors/{connector_id}/save")
async def api_save_connector(connector_id: str, body: ConnectorUpdateReq):
    try:
        connector = save_connector_credentials(
            connector_id, config_updates=body.config, secret_updates=body.secrets
        )
        invalidate_provider_cache(connector_id)
        return connector
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connectors/{connector_id}/test")
async def api_test_connector(connector_id: str):
    try:
        result = await test_connector(connector_id)
        invalidate_provider_cache(connector_id)
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class AddCustomConnectorReq(BaseModel):
    name: str
    category: str = "custom"
    kind: str = "custom_http"
    description: str = ""
    config: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    capabilities: list[str] = ["custom"]


@app.post("/api/connectors/custom")
async def api_add_custom_connector(body: AddCustomConnectorReq):
    return add_custom_connector(
        name=body.name,
        category=body.category,
        kind=body.kind,
        description=body.description,
        config=body.config,
        secrets=body.secrets,
        capabilities=body.capabilities,
    )


@app.delete("/api/connectors/custom/{connector_id}")
async def api_delete_custom_connector(connector_id: str):
    delete_custom_connector(connector_id)
    return {"ok": True}


@app.get("/api/connectors/youtube/oauth/start")
async def api_yt_oauth_start():
    try:
        return {"auth_url": start_youtube_oauth()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/connectors/youtube/oauth/callback")
async def api_yt_oauth_callback(request: Request, state: str = Query("")):
    try:
        info = finish_youtube_oauth(state, str(request.url))
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;background:#0f172a;color:#f8fafc;padding:40px;'>"
            f"<h2>✅ Connected YouTube Channel: {info['channel_title']}</h2>"
            f"<p>You can close this tab and return to Auto-Shorts AI Studio.</p></body></html>"
        )
    except Exception as exc:
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;background:#0f172a;color:#fca5a5;padding:40px;'>"
            f"<h2>❌ OAuth Failed</h2><p>{exc}</p></body></html>",
            status_code=400,
        )


@app.post("/api/connectors/youtube/oauth/upload-json")
async def api_yt_oauth_upload_json(file: UploadFile = File(...)):
    try:
        raw = await file.read()
        return import_youtube_oauth_client_json(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class ExchangeOAuthReq(BaseModel):
    callback_url_or_code: str


@app.post("/api/connectors/youtube/oauth/exchange")
async def api_yt_oauth_exchange(body: ExchangeOAuthReq):
    try:
        info = exchange_youtube_oauth_manual(body.callback_url_or_code)
        try:
            await analyze_channel_and_instruct_team(force_rescan=True)
        except Exception:
            pass
        return {"ok": True, **info}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connectors/youtube/oauth/loopback")
async def api_yt_oauth_loopback():
    """1-click Desktop/Loopback Google Sign-In flow (no manual callback URI setup needed)."""
    try:
        info = await start_youtube_loopback_oauth()
        try:
            await analyze_channel_and_instruct_team(force_rescan=True)
        except Exception:
            pass
        return {"ok": True, **info}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class YouTubeDirectAuthReq(BaseModel):
    mode: str = "signup"
    email: str
    password: str
    channel_url: str = ""


@app.post("/api/connectors/youtube/auth")
async def api_yt_direct_auth(body: YouTubeDirectAuthReq):
    try:
        conn = youtube_direct_auth_action(
            mode=body.mode,
            email=body.email,
            password=body.password,
            channel_url=body.channel_url,
        )
        if body.channel_url.strip():
            try:
                await analyze_channel_and_instruct_team(force_rescan=True)
            except Exception:
                pass
        return {"ok": True, "connector": conn}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connectors/youtube/signout")
async def api_yt_signout():
    return {"ok": True, "connector": youtube_signout()}


@app.get("/api/youtube/videos")
async def api_yt_list_videos(max_results: int = 50):
    try:
        return await list_my_youtube_videos_full(max_results=max_results)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class EditYouTubeVideoReq(BaseModel):
    title: str = ""
    description: str = ""
    tags: list[str] = []
    privacy_status: str = "public"


@app.patch("/api/youtube/videos/{video_id}")
async def api_yt_edit_video(video_id: str, body: EditYouTubeVideoReq):
    try:
        return await update_youtube_video(video_id, body.title, body.description, body.tags, body.privacy_status)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/youtube/videos/{video_id}")
async def api_yt_delete_video(video_id: str):
    try:
        return await delete_youtube_video(video_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/kairo/directives")
async def api_kairo_directives():
    return {"directives": get_kairo_directives()}


@app.post("/api/kairo/analyze")
async def api_kairo_analyze():
    try:
        directives = await analyze_channel_and_instruct_team(force_rescan=True)
        return {"ok": True, "directives": directives}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/hr/overview")
async def api_hr_overview():
    return {"agents": get_all_agent_skills_overview()}


@app.post("/api/hr/inspect")
async def api_hr_inspect():
    try:
        return await run_full_hr_studio_inspection()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class VidiqAuthReq(BaseModel):
    mode: str = "signin"  # 'signin' | 'signup'
    email: str
    password: str
    channel_url: str = ""
    display_name: str = ""


@app.post("/api/connectors/vidiq/auth")
async def api_vidiq_auth(body: VidiqAuthReq):
    try:
        conn = vidiq_auth_action(
            mode=body.mode,
            email=body.email,
            password=body.password,
            channel_url=body.channel_url,
            display_name=body.display_name,
        )
        # Immediately analyze user's channel if provided
        if body.channel_url.strip():
            try:
                await analyze_channel("mine", body.channel_url.strip())
            except Exception:
                pass
        return {"ok": True, "connector": conn}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connectors/vidiq/signout")
async def api_vidiq_signout():
    return {"ok": True, "connector": vidiq_signout()}


class ElevenLabsAuthReq(BaseModel):
    mode: str = "signin"
    email: str
    password: str
    free_voice: str = "hi-IN-MadhurNeural"


@app.post("/api/connectors/elevenlabs/auth")
async def api_elevenlabs_auth(body: ElevenLabsAuthReq):
    try:
        conn = elevenlabs_auth_action(
            mode=body.mode,
            email=body.email,
            password=body.password,
            free_voice=body.free_voice,
        )
        return {"ok": True, "connector": conn}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/connectors/elevenlabs/signout")
async def api_elevenlabs_signout():
    return {"ok": True, "connector": elevenlabs_signout()}


@app.post("/api/connectors/localhost/scan")
async def api_scan_localhost():
    return {"services": await scan_localhost_ports()}


# --- VidIQ-Style Credit-Free Analytics, Keywords, Ideas & Direct Upload ---
@app.get("/api/vidiq/dashboard")
async def api_vidiq_dashboard():
    return get_vidiq_dashboard()


@app.get("/api/vidiq/keywords")
async def api_vidiq_keywords(q: str = Query(...)):
    try:
        return await research_vidiq_keywords(q)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/vidiq/daily-ideas")
async def api_vidiq_daily_ideas(body: ResearchTopicsReq):
    return {"ideas": await generate_vidiq_daily_ideas(category=body.category)}


@app.post("/api/vidiq/upload")
async def api_vidiq_direct_upload(
    file: UploadFile = File(...),
    title: str = Form(...),
    description: str = Form(""),
    tags: str = Form("shorts,hindi,minecraft"),
    privacy_status: str = Form("public"),
):
    tmp_path = TEMP_DIR / f"ytup_{uuid.uuid4().hex[:8]}_{Path(file.filename or 'video.mp4').name}"
    with open(tmp_path, "wb") as out:
        while chunk := await file.read(2 * 1024 * 1024):
            out.write(chunk)
    try:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        return await upload_custom_video_to_youtube(tmp_path, title, description, tag_list, privacy_status)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        tmp_path.unlink(missing_ok=True)


# --- Image Package (Hundreds of MB Support) ---
@app.get("/api/image-packs")
async def api_get_packs():
    return list_packs_and_summary()


@app.get("/api/image-packs/images")
async def api_get_images(
    pack_id: str = "",
    emotion: str = "",
    q: str = "",
    role: str = "",
    mc_category: str = "",
    limit: int = 120,
    offset: int = 0,
):
    return {"images": list_images(pack_id=pack_id, emotion=emotion, query=q, role=role, mc_category=mc_category, limit=limit, offset=offset)}


class IdentifyDownloadReq(BaseModel):
    text_or_words: str


@app.post("/api/image-packs/identify-download")
async def api_identify_download_mc(body: IdentifyDownloadReq):
    try:
        return await scout_minecraft_words(body.text_or_words)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class FolderLinkReq(BaseModel):
    folder_path: str
    pack_name: str = ""


@app.post("/api/image-packs/link-folder")
async def api_link_image_folder(body: FolderLinkReq):
    try:
        return await asyncio.to_thread(scan_folder_into_pack, body.folder_path, body.pack_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/image-packs/upload")
async def api_upload_image_pack(pack_name: str = Form("Uploaded Package"), files: list[UploadFile] = File(...)):
    stage_dir = TEMP_DIR / ("up_" + uuid.uuid4().hex[:8])
    stage_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for uf in files:
        fname = Path(uf.filename or "asset.bin").name
        dest = stage_dir / fname
        with open(dest, "wb") as out:
            while chunk := await uf.read(1024 * 1024):
                out.write(chunk)
        saved.append(dest)
    return await asyncio.to_thread(ingest_zip_or_uploads, saved, pack_name)


class AnalyzePackReq(BaseModel):
    pack_id: str = ""
    max_items: int = 120
    force_vision: bool = False


@app.post("/api/image-packs/analyze")
async def api_analyze_images(body: AnalyzePackReq):
    return await analyze_unanalyzed_images(pack_id=body.pack_id, max_items=body.max_items, force_vision=body.force_vision)


# --- Parkour Gameplay Assets ---
@app.get("/api/gameplay")
async def api_list_gameplay():
    return {"items": list_gameplay_assets()}


@app.post("/api/gameplay/upload")
async def api_upload_gameplay(file: UploadFile = File(...), title: str = Form("")):
    fname = Path(file.filename or "parkour.mp4").name
    dest = GAMEPLAY_DIR / f"{uuid.uuid4().hex[:6]}_{fname}"
    with open(dest, "wb") as out:
        while chunk := await file.read(2 * 1024 * 1024):
            out.write(chunk)
    return await asyncio.to_thread(register_gameplay_video, dest, title or Path(fname).stem, "upload")


@app.post("/api/gameplay/upload-chunk")
async def api_upload_gameplay_chunk(
    upload_id: str = Form(...),
    chunk_index: int = Form(...),
    file: UploadFile = File(...),
):
    if not re.fullmatch(r"[a-f0-9]{8,32}", upload_id) or chunk_index < 0 or chunk_index > 1000:
        raise HTTPException(status_code=400, detail="Invalid upload chunk metadata")
    chunk_dir = TEMP_DIR / "gp_uploads" / upload_id
    chunk_dir.mkdir(parents=True, exist_ok=True)
    part_path = chunk_dir / f"part_{chunk_index:04d}"
    with open(part_path, "wb") as out:
        while buf := await file.read(2 * 1024 * 1024):
            out.write(buf)
    return {"ok": True, "chunk_index": chunk_index}


class GameplayChunkFinishReq(BaseModel):
    upload_id: str
    filename: str
    total_chunks: int
    title: str = ""


@app.post("/api/gameplay/upload-finish")
async def api_upload_gameplay_finish(body: GameplayChunkFinishReq):
    if not re.fullmatch(r"[a-f0-9]{8,32}", body.upload_id) or body.total_chunks <= 0 or body.total_chunks > 1000:
        raise HTTPException(status_code=400, detail="Invalid upload finish metadata")
    chunk_dir = TEMP_DIR / "gp_uploads" / body.upload_id
    fname = Path(body.filename or "parkour.mp4").name
    dest = GAMEPLAY_DIR / f"{uuid.uuid4().hex[:6]}_{fname}"
    try:
        with open(dest, "wb") as out:
            for idx in range(body.total_chunks):
                part = chunk_dir / f"part_{idx:04d}"
                if not part.exists():
                    raise HTTPException(status_code=400, detail=f"Missing upload chunk {idx}")
                with open(part, "rb") as src:
                    shutil.copyfileobj(src, out, length=2 * 1024 * 1024)
        return await asyncio.to_thread(register_gameplay_video, dest, body.title or Path(fname).stem, "upload")
    finally:
        shutil.rmtree(chunk_dir, ignore_errors=True)


class GameplayUploadSessionReq(BaseModel):
    name: str
    size: int
    mime_type: str = "application/octet-stream"


@app.post("/api/gameplay/upload-session")
async def api_gameplay_upload_session(body: GameplayUploadSessionReq, request: Request):
    try:
        origin = request.headers.get("origin") or os.getenv("PUBLIC_BASE_URL", "")
        return await asyncio.to_thread(create_upload_session, body.name, body.size, body.mime_type, origin)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class GameplayUploadCompleteReq(BaseModel):
    file_id: str


class GameplayUploadStatusReq(BaseModel):
    upload_url: str
    size: int


@app.post("/api/gameplay/upload-status")
async def api_gameplay_upload_status(body: GameplayUploadStatusReq):
    try:
        return await asyncio.to_thread(upload_session_status, body.upload_url, body.size)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gameplay/upload-complete")
async def api_gameplay_upload_complete(body: GameplayUploadCompleteReq):
    try:
        return await asyncio.to_thread(complete_upload, body.file_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gameplay/link-folder")
async def api_link_gameplay_folder(body: FolderLinkReq):
    try:
        items = await asyncio.to_thread(scan_gameplay_folder, body.folder_path)
        if items:
            from backend.services.supabase_backup import trigger_async_backup
            trigger_async_backup()
        return {"added": len(items), "items": items}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class GameplayRenameReq(BaseModel):
    title: str


@app.patch("/api/gameplay/{gameplay_id}")
async def api_rename_gameplay(gameplay_id: str, body: GameplayRenameReq):
    try:
        res = await asyncio.to_thread(rename_gameplay_asset, gameplay_id, body.title)
        from backend.services.supabase_backup import trigger_async_backup
        trigger_async_backup()
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class GameplaySelectReq(BaseModel):
    gameplay_id: str | None = None


@app.post("/api/gameplay/select")
async def api_select_gameplay(body: GameplaySelectReq):
    try:
        await asyncio.to_thread(set_selected_gameplay, body.gameplay_id)
        from backend.services.supabase_backup import trigger_async_backup
        trigger_async_backup()
        return {"ok": True, "gameplay_id": body.gameplay_id}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/gameplay/{gameplay_id}")
async def api_delete_gameplay(gameplay_id: str):
    try:
        with get_conn() as conn:
            row = conn.execute("SELECT file_path FROM gameplay_assets WHERE id = ?", (gameplay_id,)).fetchone()
        await asyncio.to_thread(delete_gameplay_asset, gameplay_id)
        if row and row["file_path"]:
            fp = Path(row["file_path"])
            try:
                if fp.exists() and GAMEPLAY_DIR.resolve() in fp.resolve().parents:
                    fp.unlink(missing_ok=True)
            except Exception:
                pass
        from backend.services.supabase_backup import trigger_async_backup
        trigger_async_backup()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


# --- Channel Intelligence & Topic Research ---
@app.get("/api/channels")
async def api_channels():
    return get_channels_overview()


class ChannelAnalyzeReq(BaseModel):
    role: str  # 'mine' | 'example'
    url_or_handle: str = ""


@app.post("/api/channels/analyze")
async def api_analyze_channel(body: ChannelAnalyzeReq):
    try:
        if body.role == "mine" and body.url_or_handle:
            save_connector_credentials("youtube", config_updates={"channel_url": body.url_or_handle})
        return await analyze_channel(body.role, body.url_or_handle)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


class ResearchTopicsReq(BaseModel):
    category: str = "Minecraft Mysteries"
    count: int = 5


@app.post("/api/channels/research-topics")
async def api_research_topics(body: ResearchTopicsReq):
    try:
        return {"topics": await research_next_topics(category=body.category, count=body.count)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- Daily Auto-Publish Scheduler ---
@app.get("/api/schedule")
async def api_get_schedule():
    return sync_daily_scheduler()


class ScheduleUpdateReq(BaseModel):
    enabled: bool
    daily_time_local: str
    timezone: str = "Asia/Kolkata"
    privacy_status: str = "public"
    auto_approve_scripts: bool = True
    auto_publish: bool = False
    min_director_score: float = 6.5
    categories: list[str] = DEFAULT_CATEGORIES


@app.post("/api/schedule")
async def api_update_schedule(body: ScheduleUpdateReq):
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE schedule_config
            SET enabled = ?, daily_time_local = ?, timezone = ?, privacy_status = ?,
                auto_approve_scripts = ?, auto_publish = ?, min_director_score = ?, categories_json = ?, updated_at = ?
            WHERE id = 'daily'
            """,
            (
                1 if body.enabled else 0,
                body.daily_time_local,
                body.timezone,
                body.privacy_status,
                1 if body.auto_approve_scripts else 0,
                0,  # Mandatory video review: auto_publish is enforced OFF on scheduled config
                body.min_director_score,
                json.dumps(body.categories),
                utc_now(),
            ),
        )
    return sync_daily_scheduler()


# --- Persistent Cloud Scheduled Uploads & Worker Queue ---
@app.get("/api/cloud-jobs")
async def api_list_cloud_jobs(limit: int = 50):
    from backend.services.cloud_scheduler import list_scheduled_jobs
    return await asyncio.to_thread(list_scheduled_jobs, limit)


class ScheduleProjectJobReq(BaseModel):
    project_id: str
    scheduled_for_local: str
    timezone: str = "Asia/Kolkata"
    privacy_status: str = "public"
    auto_publish: bool = False
    title: str = ""
    description: str = ""
    tags: list[str] = []


@app.post("/api/cloud-jobs/schedule-project")
async def api_schedule_project_job(body: ScheduleProjectJobReq):
    from backend.services.cloud_scheduler import create_scheduled_job, upload_render_for_cloud_worker

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (body.project_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    proj = dict(row)
    if proj.get("youtube_video_id"):
        raise HTTPException(status_code=409, detail="This project has already been published to YouTube.")

    video_path = Path(proj.get("video_path") or "")
    if not video_path.exists():
        raise HTTPException(status_code=400, detail="Rendered MP4 does not exist on disk yet for this project.")

    try:
        storage_key = await asyncio.to_thread(upload_render_for_cloud_worker, body.project_id, video_path)
    except Exception:
        storage_key = ""

    script_obj = {}
    try:
        script_obj = json.loads(proj.get("script_json") or "{}")
    except Exception:
        pass
    title = body.title.strip() or script_obj.get("title_hindi") or proj.get("title") or "Lapemint Short"
    desc = body.description.strip() or script_obj.get("description_hindi") or f"{title} #shorts"
    tags = body.tags if body.tags else (script_obj.get("tags") or ["shorts", "hindi", "minecraft"])

    try:
        job = await asyncio.to_thread(
            create_scheduled_job,
            job_type="publish_project",
            scheduled_for_iso=body.scheduled_for_local,
            timezone_name=body.timezone or "Asia/Kolkata",
            project_id=body.project_id,
            title=title,
            description=desc,
            tags=tags,
            category=proj.get("category") or "Minecraft Mysteries",
            privacy_status=body.privacy_status,
            # Mandatory approval: queued projects always wait in pending_review until explicitly approved.
            auto_publish=False,
            status="pending_review",
            video_storage_key=storage_key,
            review_video_storage_key=storage_key,
            video_local_path=str(video_path),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    with get_conn() as conn:
        conn.execute(
            "UPDATE projects SET publish_status = 'scheduled', scheduled_for = ?, updated_at = ? WHERE id = ?",
            (job["scheduled_for"], utc_now(), body.project_id),
        )
    log_activity("Atlas", f'Queued cloud upload "{title}" for {job["scheduled_for"]} ({job["timezone"]})', project_id=body.project_id)
    return job


@app.post("/api/cloud-jobs/{job_id}/retry")
async def api_retry_cloud_job(job_id: str):
    from backend.services.cloud_scheduler import retry_job_now
    try:
        return await asyncio.to_thread(retry_job_now, job_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/cloud-jobs/{job_id}/cancel")
async def api_cancel_cloud_job(job_id: str):
    from backend.services.cloud_scheduler import cancel_job
    try:
        return await asyncio.to_thread(cancel_job, job_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/cloud-jobs/run-due")
async def api_run_due_cloud_jobs():
    from backend.cloud_worker import _make_worker_id, process_due_jobs
    return await process_due_jobs(worker_id=_make_worker_id("api-manual"), max_jobs=3, dry_run=False)


# --- Serve Built React Frontend ---
if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")


@app.get("/{full_path:path}")
async def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    index_file = FRONTEND_DIST_DIR / "index.html"
    if index_file.exists():
        return FileResponse(
            index_file,
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )
    return HTMLResponse(
        "<h3>Frontend not built yet. Run <code>npm run build</code> inside <code>frontend/</code>.</h3>",
        status_code=503,
    )
