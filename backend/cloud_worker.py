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
    download_render_for_cloud_worker,
    enqueue_due_daily_job,
    is_permanent_upload_error,
    record_job_run,
    retry_backoff_seconds,
    update_job,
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
            "youtube_video_id": job["youtube_video_id"],
            "youtube_url": job.get("youtube_url") or f"https://www.youtube.com/shorts/{job['youtube_video_id']}",
            "message": "Duplicate upload prevented — video already published to YouTube.",
        }

    if not job.get("auto_publish"):
        raise RuntimeError("Job is not explicitly approved for automatic publishing (auto_publish=false).")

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
                "youtube_video_id": vid_id,
                "youtube_url": vid_url,
                "message": "Duplicate upload prevented — project already has youtube_video_id.",
            }

    update_job(job_id, status="processing")

    # Resolve video file: prefer downloaded Supabase Storage render, then local path, then project path
    tmp_video = TEMP_DIR / "cloud_jobs" / f"{job_id}.mp4"
    video_path: Path | None = None
    storage_key = str(job.get("video_storage_key") or "").strip()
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
        "youtube_video_id": res["youtube_video_id"],
        "youtube_url": res["youtube_url"],
        "message": f"Uploaded to YouTube ({privacy}) -> {res['youtube_url']}",
    }


async def _execute_daily_short_job(job: dict[str, Any], worker_id: str) -> dict[str, Any]:
    """Generate a full Short on the cloud worker and optionally auto-publish if explicitly enabled."""
    from backend.services.pipeline_runner import run_full_autonomous_cycle

    job_id = job["id"]
    update_job(job_id, status="processing")

    # Ensure media assets are restored locally before rendering
    await asyncio.to_thread(restore_media_files_sync)
    from backend.services.cloud_image_packs import sync_cloud_image_packs_to_sqlite
    await asyncio.to_thread(sync_cloud_image_packs_to_sqlite)

    category = str(job.get("category") or "Minecraft Mysteries")
    auto_pub = bool(job.get("auto_publish"))
    privacy = str(job.get("privacy_status") or "public").strip().lower()
    publish_mode = "public" if privacy == "public" else "auto"
    res = await run_full_autonomous_cycle(
        category=category,
        auto_publish=auto_pub,
        wait_for_completion=True,
        publish_mode=publish_mode,
    )
    project_id = str(res.get("project_id") or "")
    yt_id = ""
    yt_url = ""
    if project_id:
        with get_conn() as conn:
            row = conn.execute("SELECT youtube_video_id, youtube_url, status FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row:
            yt_id = str(row["youtube_video_id"] or "")
            yt_url = str(row["youtube_url"] or "")
    if project_id:
        update_job(job_id, project_id=project_id)
    if auto_pub and not yt_id:
        proj_status = row["status"] if row else res.get("status")
        raise RuntimeError(
            f"Daily Short pipeline finished without a YouTube upload (project={project_id}, status={proj_status})."
        )
    log_activity(
        "System",
        f"Cloud worker {worker_id} finished daily Short ({category}, project={project_id}, auto_publish={auto_pub})",
        project_id=project_id,
    )
    return {
        "youtube_video_id": yt_id,
        "youtube_url": yt_url,
        "message": f"Daily Short pipeline completed (project={project_id}, status={res.get('status')}).",
    }


async def process_due_jobs(worker_id: str, max_jobs: int = 3, dry_run: bool = False) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "worker_id": worker_id,
        "enqueued_daily": None,
        "claimed": 0,
        "completed": 0,
        "retried": 0,
        "failed": 0,
        "results": [],
    }

    enqueued = enqueue_due_daily_job(grace_hours=6)
    if enqueued:
        summary["enqueued_daily"] = enqueued["id"]

    if dry_run:
        await asyncio.to_thread(restore_media_files_sync)
        from backend.services.cloud_image_packs import sync_cloud_image_packs_to_sqlite
        pack_sync = await asyncio.to_thread(sync_cloud_image_packs_to_sqlite)
        summary["image_pack_sync"] = pack_sync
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
            if job["job_type"] == "publish_project":
                out = await _execute_publish_job(job, worker_id)
            elif job["job_type"] == "daily_short":
                out = await _execute_daily_short_job(job, worker_id)
            else:
                cancel_job(job_id)
                raise ValueError(f"Unknown job_type: {job['job_type']}")

            now = utc_now()
            update_job(
                job_id,
                status="completed",
                youtube_video_id=out.get("youtube_video_id", ""),
                youtube_url=out.get("youtube_url", ""),
                error_code="",
                last_error="",
                is_permanent_error=False,
                locked_by="",
                locked_at=None,
                lease_expires_at=None,
                completed_at=now,
            )
            record_job_run(
                job_id=job_id,
                worker_id=worker_id,
                attempt_number=attempt,
                status="completed",
                message=out.get("message", "Completed"),
                youtube_video_id=out.get("youtube_video_id", ""),
                started_at=started_at,
            )
            summary["completed"] += 1
            summary["results"].append({"job_id": job_id, "status": "completed", **out})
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
    args = parser.parse_args()

    # Bootstrap DB & encrypted connectors from Supabase before claiming jobs
    restore_studio_state_from_supabase()
    init_db()
    initialize_connector_store()

    worker_id = _make_worker_id(args.worker_id)
    asyncio.run(process_due_jobs(worker_id=worker_id, max_jobs=args.max_jobs, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
