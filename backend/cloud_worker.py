"""Standalone Cloud Scheduler Worker for Lapemint Autonomous YouTube Automation.

Runs independently of any laptop or browser (for example on GitHub Actions cron every 10 minutes)
using Supabase Postgres as the persistent job queue + atomic SKIP LOCKED claiming.

Usage:
    python -m backend.cloud_worker [--worker-id ID] [--max-jobs 3] [--dry-run]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.config import RENDERS_DIR, TEMP_DIR
from backend.db import get_conn, init_db, log_activity, utc_now
from backend.services.cloud_scheduler import (
    cancel_job,
    claim_due_jobs,
    claim_job_by_id,
    download_render_for_cloud_worker,
    enqueue_due_daily_job,
    enqueue_manual_generation_job,
    is_permanent_upload_error,
    record_job_run,
    retry_backoff_seconds,
    update_job,
    upload_render_for_cloud_worker,
    upload_thumbnail_for_cloud_worker,
)
from backend.services.connectors import initialize_connector_store
from backend.services.supabase_backup import (
    restore_media_files_sync,
    restore_studio_state_from_supabase,
    sync_studio_state_to_supabase,
)
from backend.services.youtube_publisher import upload_custom_video_to_youtube


def _make_worker_id(explicit: str = "") -> str:
    if explicit.strip():
        return explicit.strip()[:80]
    gh_run = os.getenv("GITHUB_RUN_ID", "")
    host = socket.gethostname()[:20]
    if gh_run:
        return f"gha-{gh_run}-{uuid.uuid4().hex[:6]}"
    return f"worker-{host}-{uuid.uuid4().hex[:6]}"


async def _execute_publish_job(job: dict[str, Any], worker_id: str) -> dict[str, Any]:
    job_id = job["id"]
    # Duplicate-upload safeguard: if YouTube ID is already recorded on the job, complete immediately.
    if job.get("youtube_video_id"):
        return {
            "final_status": "completed",
            "youtube_video_id": job["youtube_video_id"],
            "youtube_url": job.get("youtube_url") or f"https://www.youtube.com/shorts/{job['youtube_video_id']}",
            "message": "Duplicate upload prevented — video already published to YouTube.",
        }

    # MANDATORY HUMAN APPROVAL GUARD: no upload may ever execute without explicit approval!
    if job.get("status") in ("pending_review", "rejected", "review_limit_reached", "cancelled"):
        raise PermissionError(f"Upload blocked: job {job_id} is in status '{job.get('status')}' and is not approved.")
    if job.get("rejection_reason"):
        raise PermissionError(f"Upload blocked: job {job_id} was rejected and can never be uploaded.")
    if not job.get("approved_at"):
        raise PermissionError(f"Upload blocked: job {job_id} lacks explicit user approval (approved_at missing).")

    project_id = str(job.get("project_id") or "")
    # Also check local/restored project record for an existing youtube_video_id
    proj_row = None
    if project_id:
        with get_conn() as conn:
            proj_row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if proj_row and proj_row["youtube_video_id"]:
            vid_id = proj_row["youtube_video_id"]
            vid_url = proj_row["youtube_url"] or f"https://www.youtube.com/shorts/{vid_id}"
            return {
                "final_status": "completed",
                "youtube_video_id": vid_id,
                "youtube_url": vid_url,
                "message": "Duplicate upload prevented — project already has youtube_video_id.",
            }

    update_job(job_id, status="processing")

    # Resolve video file: ALWAYS prefer exact approved MP4 in persistent Supabase Storage
    tmp_video = TEMP_DIR / "cloud_jobs" / f"{job_id}.mp4"
    video_path: Path | None = None
    storage_key = str(job.get("review_video_storage_key") or job.get("video_storage_key") or "").strip()
    if storage_key:
        ok = await asyncio.to_thread(download_render_for_cloud_worker, storage_key, tmp_video)
        if ok and tmp_video.exists() and tmp_video.stat().st_size > 10_000:
            video_path = tmp_video

    if video_path is None:
        for cand_str in (
            str(job.get("video_local_path") or ""),
            str(proj_row["video_path"]) if proj_row else "",
            str(RENDERS_DIR / f"{project_id}.mp4") if project_id else "",
        ):
            if cand_str and Path(cand_str).exists():
                video_path = Path(cand_str)
                break

    if video_path is None or not video_path.exists():
        raise FileNotFoundError(
            f"Video file not found for scheduled job {job_id} (project={project_id}, storage_key={storage_key})."
        )

    title = str(job.get("title") or "").strip() or (proj_row["title"] if proj_row else "Lapemint Short")
    desc = str(job.get("description") or "").strip()
    tags = job.get("tags") or []
    privacy = str(job.get("privacy_status") or "public")

    if proj_row and (not desc or not tags):
        try:
            sc = json.loads(proj_row["script_json"] or "{}")
            if not desc:
                desc = sc.get("description_hindi") or f"{title} #shorts"
            if not tags:
                tags = sc.get("tags") or ["shorts", "hindi", "minecraft"]
        except Exception:
            pass
    if not desc:
        desc = f"{title}\n\n#shorts #hindishorts"
    if not tags:
        tags = ["shorts", "hindi", "minecraft"]

    update_job(job_id, status="uploading")
    try:
        res = await upload_custom_video_to_youtube(
            video_path=video_path,
            title=title,
            description=desc,
            tags=tags,
            privacy_status=privacy,
            publish_at_iso=None,
        )
    finally:
        if tmp_video.exists():
            tmp_video.unlink(missing_ok=True)

    now = utc_now()
    if project_id and proj_row:
        with get_conn() as conn:
            conn.execute(
                """
                UPDATE projects
                SET youtube_video_id = ?, youtube_url = ?, publish_status = 'published',
                    published_at = ?, status = 'published', updated_at = ?
                WHERE id = ?
                """,
                (res["youtube_video_id"], res["youtube_url"], now, now, project_id),
            )
    log_activity(
        "Atlas",
        f'Cloud worker {worker_id} published scheduled Short "{title}" -> {res["youtube_url"]}',
        project_id=project_id,
    )
    return {
        "final_status": "completed",
        "uploaded_at": now,
        "youtube_video_id": res["youtube_video_id"],
        "youtube_url": res["youtube_url"],
        "message": f"Uploaded approved Short to YouTube ({privacy}) -> {res['youtube_url']}",
    }


async def _execute_daily_short_job(job: dict[str, Any], worker_id: str) -> dict[str, Any]:
    """Generate a full Short, persist MP4 to Supabase Storage, and place it in `pending_review`.

    MANDATORY APPROVAL: This function NEVER calls YouTube upload.
    """
    from backend.services.pipeline_runner import run_full_autonomous_cycle

    job_id = job["id"]
    update_job(job_id, status="processing", auto_publish=False)

    # Enforce EXCLUSIVE Google Drive background library for ALL cloud-generated Shorts
    os.environ["BACKGROUND_SOURCE"] = "google_drive"

    # Ensure media assets (including newly uploaded Supabase cloud image packs & Drive videos) are restored locally
    await asyncio.to_thread(restore_media_files_sync)
    from backend.services.media_verifier import repair_stale_media_paths_in_sqlite
    await asyncio.to_thread(repair_stale_media_paths_in_sqlite)
    from backend.services.cloud_image_packs import sync_cloud_image_packs_to_sqlite
    await asyncio.to_thread(sync_cloud_image_packs_to_sqlite)

    from backend.services.google_drive import sync_drive_videos_with_supabase
    drive_sync = await asyncio.to_thread(sync_drive_videos_with_supabase)
    print(f"[cloud_worker] Drive sync: {json.dumps(drive_sync)}", flush=True)
    if not drive_sync.get("ok"):
        raise RuntimeError(
            f"DRIVE-ONLY POLICY: Google Drive synchronization failed ({'; '.join(drive_sync.get('errors') or ['unknown'])}). "
            "Stopping generation — refusing to use any local/default background."
        )
    if int(drive_sync.get("active_count") or 0) < 1:
        raise RuntimeError(
            "DRIVE-ONLY POLICY: No active videos found in Google Drive folder 'Lapemint_Background_Library'. "
            "Upload and activate at least one gameplay video in Parkour Library before generating Shorts."
        )

    category = str(job.get("category") or "Minecraft Mysteries")
    avoid_topics = list(job.get("previous_topics") or [])
    res = await run_full_autonomous_cycle(
        category=category,
        auto_publish=False,
        wait_for_completion=True,
        avoid_topics=avoid_topics,
        strict_uploaded_only=True,
        background_source="google_drive",
    )
    project_id = str(res.get("project_id") or "")
    if not project_id:
        raise RuntimeError(f"Generation cycle did not return a project_id (status={res.get('status')}).")

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise RuntimeError(f"Generated project {project_id} not found in database.")
    proj = dict(row)
    if proj.get("status") == "rejected":
        raise RuntimeError(f"Generated project {project_id} failed/rejected: {proj.get('rejection_reason') or 'unknown'}")

    video_path = Path(str(proj.get("video_path") or "") or str(RENDERS_DIR / f"{project_id}.mp4"))
    if not video_path.exists() or video_path.stat().st_size < 10_000:
        raise FileNotFoundError(f"Rendered MP4 missing or empty for project {project_id}: {video_path}")

    # Upload rendered MP4 (+ optional thumbnail) to persistent Supabase Storage for web review
    storage_key = await asyncio.to_thread(upload_render_for_cloud_worker, project_id, video_path)
    if not storage_key:
        raise RuntimeError(f"Failed to upload rendered MP4 for project {project_id} to Supabase Storage.")

    thumb_key = ""
    thumb_path = Path(str(proj.get("thumb_path") or "") or str(RENDERS_DIR / f"{project_id}_thumb.jpg"))
    if thumb_path.exists() and thumb_path.stat().st_size > 100:
        thumb_key = await asyncio.to_thread(upload_thumbnail_for_cloud_worker, project_id, thumb_path)

    script_obj: dict[str, Any] = {}
    try:
        script_obj = json.loads(proj.get("script_json") or "{}")
    except Exception:
        script_obj = {}
    title = str(script_obj.get("title_hindi") or proj.get("title") or "Lapemint Short").strip()[:95]
    description = str(script_obj.get("description_hindi") or f"{title}\n\n#shorts #hindishorts").strip()[:4900]
    tags = script_obj.get("tags") or ["shorts", "hindi", "minecraft"]
    duration_sec = float(proj.get("duration_sec") or 0.0)
    gp_id = str(proj.get("gameplay_id") or "")
    gp_drive_id = ""
    gp_title = ""
    bg_meta: dict[str, Any] = {}
    bg_meta_path = RENDERS_DIR / f"{project_id}_background.json"
    if bg_meta_path.exists():
        try:
            bg_meta = json.loads(bg_meta_path.read_text(encoding="utf-8"))
        except Exception:
            bg_meta = {}
    if gp_id:
        with get_conn() as conn:
            gp_row = conn.execute(
                "SELECT title, drive_file_id, file_size_bytes FROM gameplay_assets WHERE id = ?", (gp_id,)
            ).fetchone()
        if gp_row:
            gp_title = str(gp_row["title"] or "")
            gp_drive_id = str(gp_row["drive_file_id"] or "")

    bg_source = str(bg_meta.get("background_source") or ("google_drive" if gp_drive_id else "unknown"))
    bg_drive_id = str(bg_meta.get("background_drive_file_id") or gp_drive_id)
    bg_filename = str(bg_meta.get("background_filename") or gp_title)
    bg_file_size = int(bg_meta.get("background_file_size") or 0)
    bg_selected_at = str(bg_meta.get("background_selected_at") or utc_now())
    bg_dl_verified = bool(bg_meta.get("background_download_verified", False))
    bg_render_verified = bool(bg_meta.get("background_render_verified", False))

    if bg_source != "google_drive" or not bg_drive_id or not bg_dl_verified or not bg_render_verified:
        raise RuntimeError(
            f"DRIVE-ONLY VERIFICATION FAILED for project {project_id}: "
            f"source={bg_source}, drive_file_id={bg_drive_id or 'MISSING'}, "
            f"download_verified={bg_dl_verified}, render_verified={bg_render_verified}."
        )
    now = utc_now()

    log_activity(
        "System",
        f"Cloud worker {worker_id} rendered Short '{title}' ({duration_sec:.1f}s, "
        f"source={bg_source}, bg='{bg_filename}', drive_id={bg_drive_id}) -> queued for mandatory VIDEO REVIEW",
        project_id=project_id,
    )
    return {
        "final_status": "pending_review",
        "project_id": project_id,
        "title": title,
        "description": description,
        "tags_json": json.dumps(tags, ensure_ascii=False),
        "duration_sec": duration_sec,
        "video_storage_key": storage_key,
        "review_video_storage_key": storage_key,
        "thumbnail_storage_key": thumb_key,
        "gameplay_id": gp_id,
        "gameplay_drive_file_id": bg_drive_id,
        "gameplay_title": bg_filename,
        "background_source": bg_source,
        "background_drive_file_id": bg_drive_id,
        "background_filename": bg_filename,
        "background_file_size": bg_file_size,
        "background_selected_at": bg_selected_at,
        "background_download_verified": bg_dl_verified,
        "background_render_verified": bg_render_verified,
        "generated_at": now,
        "auto_publish": False,
        "youtube_video_id": "",
        "youtube_url": "",
        "message": (
            f"Rendered Short ready for review (project={project_id}, source={bg_source}, "
            f"bg='{bg_filename}', drive_id={bg_drive_id}, storage={storage_key})."
        ),
    }


async def process_due_jobs(
    worker_id: str,
    max_jobs: int = 3,
    dry_run: bool = False,
    *,
    generate_now: bool = False,
    idempotency_key: str = "",
    category: str = "",
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "worker_id": worker_id,
        "mode": "manual_generate" if generate_now else "scheduled_queue",
        "enqueued_daily": None,
        "enqueued_manual": None,
        "claimed": 0,
        "completed": 0,
        "retried": 0,
        "failed": 0,
        "results": [],
    }

    manual_job: dict[str, Any] | None = None
    if generate_now:
        gh_run_id = os.getenv("GITHUB_RUN_ID", "").strip()
        manual_key = (idempotency_key or "").strip() or (
            f"manual:gha:{gh_run_id}" if gh_run_id else f"manual:local:{uuid.uuid4().hex[:12]}"
        )
        manual_job = enqueue_manual_generation_job(
            category=category,
            idempotency_key=manual_key,
        )
        summary["enqueued_manual"] = manual_job["id"]
        print(
            f"[cloud_worker] Manual generation job ready: id={manual_job['id']} "
            f"status={manual_job['status']} idempotency_key={manual_key}",
            flush=True,
        )
    else:
        enqueued = enqueue_due_daily_job(grace_hours=6)
        if enqueued:
            summary["enqueued_daily"] = enqueued["id"]

    if dry_run:
        await asyncio.to_thread(restore_media_files_sync)
        from backend.services.media_verifier import repair_stale_media_paths_in_sqlite
        summary["path_repair"] = await asyncio.to_thread(repair_stale_media_paths_in_sqlite)
        from backend.services.cloud_image_packs import sync_cloud_image_packs_to_sqlite
        pack_sync = await asyncio.to_thread(sync_cloud_image_packs_to_sqlite)
        summary["image_pack_sync"] = pack_sync
        try:
            from backend.services.google_drive import sync_drive_videos_with_supabase
            summary["google_drive_sync"] = await asyncio.to_thread(sync_drive_videos_with_supabase)
        except Exception as exc:
            summary["google_drive_sync"] = {"ok": False, "error": str(exc)}
        with get_conn() as conn:
            total_assets = conn.execute("SELECT COUNT(*) FROM image_assets").fetchone()[0]
            cloud_assets = conn.execute(
                "SELECT COUNT(*) FROM image_assets WHERE analysis_source = 'cloud_heuristic'"
            ).fetchone()[0]
            enabled_assets = conn.execute(
                """
                SELECT COUNT(*) FROM image_assets a
                LEFT JOIN image_packs p ON p.id = a.pack_id
                WHERE COALESCE(p.status, 'ready') != 'disabled'
                """
            ).fetchone()[0]
        summary["image_assets_total"] = total_assets
        summary["image_assets_cloud"] = cloud_assets
        summary["image_assets_enabled_for_render"] = enabled_assets
        print(f"[cloud_worker] dry-run complete: {json.dumps(summary)}", flush=True)
        return summary

    if generate_now and manual_job is not None:
        # Claim ONLY the single manual job created/resolved for this workflow_dispatch
        claimed_one = claim_job_by_id(manual_job["id"], worker_id=worker_id, lease_seconds=1800)
        jobs = [claimed_one] if claimed_one else []
    else:
        jobs = claim_due_jobs(worker_id=worker_id, limit=max_jobs, lease_seconds=1800)
    summary["claimed"] = len(jobs)
    if not jobs:
        print(f"[cloud_worker] ({worker_id}) No due scheduled jobs.", flush=True)
        return summary

    for job in jobs:
        job_id = job["id"]
        attempt = int(job.get("attempt_count") or 1)
        max_attempts = int(job.get("max_attempts") or 4)
        started_at = utc_now()
        try:
            if job["job_type"] in ("publish_project", "review_upload"):
                out = await _execute_publish_job(job, worker_id)
            elif job["job_type"] == "daily_short":
                out = await _execute_daily_short_job(job, worker_id)
            else:
                cancel_job(job_id)
                raise ValueError(f"Unknown job_type: {job['job_type']}")

            now = utc_now()
            final_status = str(out.get("final_status") or "completed")
            patch_fields: dict[str, Any] = {
                "status": final_status,
                "error_code": "",
                "last_error": "",
                "is_permanent_error": False,
                "locked_by": "",
                "locked_at": None,
                "lease_expires_at": None,
            }
            if final_status == "pending_review":
                patch_fields.update({
                    "project_id": out.get("project_id", ""),
                    "title": out.get("title", ""),
                    "description": out.get("description", ""),
                    "tags_json": out.get("tags_json", "[]"),
                    "duration_sec": float(out.get("duration_sec") or 0.0),
                    "video_storage_key": out.get("video_storage_key", ""),
                    "review_video_storage_key": out.get("review_video_storage_key", ""),
                    "thumbnail_storage_key": out.get("thumbnail_storage_key", ""),
                    "gameplay_id": out.get("gameplay_id", ""),
                    "gameplay_drive_file_id": out.get("gameplay_drive_file_id", ""),
                    "gameplay_title": out.get("gameplay_title", ""),
                    "background_source": out.get("background_source", ""),
                    "background_drive_file_id": out.get("background_drive_file_id", ""),
                    "background_filename": out.get("background_filename", ""),
                    "background_file_size": int(out.get("background_file_size") or 0),
                    "background_selected_at": out.get("background_selected_at") or None,
                    "background_download_verified": bool(out.get("background_download_verified", False)),
                    "background_render_verified": bool(out.get("background_render_verified", False)),
                    "generated_at": out.get("generated_at", now),
                    "auto_publish": False,
                })
            else:
                patch_fields.update({
                    "youtube_video_id": out.get("youtube_video_id", ""),
                    "youtube_url": out.get("youtube_url", ""),
                    "uploaded_at": out.get("uploaded_at", now),
                    "completed_at": now,
                })
            update_job(job_id, **patch_fields)
            record_job_run(
                job_id=job_id,
                worker_id=worker_id,
                attempt_number=attempt,
                status=final_status,
                message=out.get("message", "Completed"),
                youtube_video_id=out.get("youtube_video_id", ""),
                started_at=started_at,
            )
            summary["completed"] += 1
            summary["results"].append({"job_id": job_id, "status": final_status, **out})
        except Exception as exc:
            is_perm, err_code = is_permanent_upload_error(exc)
            err_msg = str(exc)[:900]
            if is_perm or attempt >= max_attempts:
                update_job(
                    job_id,
                    status="failed",
                    is_permanent_error=is_perm,
                    error_code=err_code,
                    last_error=err_msg,
                    locked_by="",
                    locked_at=None,
                    lease_expires_at=None,
                )
                record_job_run(
                    job_id=job_id,
                    worker_id=worker_id,
                    attempt_number=attempt,
                    status="failed",
                    message=err_msg,
                    error_code=err_code,
                    started_at=started_at,
                )
                log_activity("Atlas", f"Scheduled job {job_id} FAILED ({err_code}): {err_msg[:200]}", level="error")
                summary["failed"] += 1
                summary["results"].append({"job_id": job_id, "status": "failed", "error": err_msg})
            else:
                delay_s = retry_backoff_seconds(attempt)
                next_retry = (datetime.now(timezone.utc) + timedelta(seconds=delay_s)).isoformat().replace("+00:00", "Z")
                update_job(
                    job_id,
                    status="retry_pending",
                    next_retry_at=next_retry,
                    error_code=err_code,
                    last_error=err_msg,
                    locked_by="",
                    locked_at=None,
                    lease_expires_at=None,
                )
                record_job_run(
                    job_id=job_id,
                    worker_id=worker_id,
                    attempt_number=attempt,
                    status="retry_pending",
                    message=f"Retrying in {delay_s}s: {err_msg}",
                    error_code=err_code,
                    started_at=started_at,
                )
                summary["retried"] += 1
                summary["results"].append({"job_id": job_id, "status": "retry_pending", "next_retry_at": next_retry})

    await asyncio.to_thread(sync_studio_state_to_supabase, True)
    print(f"[cloud_worker] Summary: {json.dumps(summary)}", flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Lapemint Autonomous Cloud Worker")
    parser.add_argument("--worker-id", default="", help="Unique worker identifier")
    parser.add_argument("--max-jobs", type=int, default=3, help="Max due jobs per run")
    parser.add_argument("--dry-run", action="store_true", help="Enqueue check only without uploading")
    parser.add_argument(
        "--generate-now",
        action="store_true",
        help="Immediately create and process ONE manual Short generation job into pending_review (ignores daily enabled flag).",
    )
    parser.add_argument("--idempotency-key", default="", help="Optional unique key for manual generation job")
    parser.add_argument("--category", default="", help="Optional category override for manual generation")
    args = parser.parse_args()

    # Bootstrap DB & encrypted connectors from Supabase before claiming jobs
    restore_studio_state_from_supabase()
    init_db()
    initialize_connector_store()

    worker_id = _make_worker_id(args.worker_id)
    asyncio.run(
        process_due_jobs(
            worker_id=worker_id,
            max_jobs=1 if args.generate_now else args.max_jobs,
            dry_run=args.dry_run,
            generate_now=args.generate_now,
            idempotency_key=args.idempotency_key,
            category=args.category,
        )
    )


if __name__ == "__main__":
    main()
