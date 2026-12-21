"""Database-backed Cloud Scheduler & Job Queue (Supabase Postgres + SQLite fallback).

Supports independent cloud execution (e.g. GitHub Actions cron worker) even when the user's
laptop is switched off and Render Free web service is asleep.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from backend.db import get_conn, utc_now

DEFAULT_TIMEZONE = "Asia/Kolkata"
JOBS_TABLE = "cloud_scheduled_jobs"
RUNS_TABLE = "cloud_job_runs"
CONFIG_TABLE = "cloud_schedule_config"

VALID_STATUSES = (
    "scheduled",
    "queued",
    "processing",
    "pending_review",
    "approved",
    "uploading",
    "completed",
    "rejected",
    "review_limit_reached",
    "failed",
    "retry_pending",
    "cancelled",
)

VALID_JOB_TYPES = (
    "publish_project",
    "daily_short",
    "review_upload",
)

MAX_REVIEW_REPLACEMENTS = 3

PERMANENT_ERROR_MARKERS = (
    "upload blocked",
    "lacks explicit user approval",
    "was rejected and can never be uploaded",
    "invalid_grant",
    "token has been expired or revoked",
    "insufficient authentication scopes",
    "insufficientpermissions",
    "unauthorized",
    "quotaexceeded",
    "uploadlimitexceeded",
    "authorization is required",
    "no oauth",
    "client id and client secret",
    "rendered mp4 does not exist",
    "video file not found",
)


def safe_zoneinfo(tz_name: str | None) -> tuple[str, ZoneInfo]:
    clean = (tz_name or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    try:
        return clean, ZoneInfo(clean)
    except Exception:
        return DEFAULT_TIMEZONE, ZoneInfo(DEFAULT_TIMEZONE)


def parse_scheduled_time(raw_iso: str, tz_name: str = DEFAULT_TIMEZONE) -> tuple[str, str]:
    """Parse user date/time (local naive or ISO offset) into UTC ISO-8601 (`Z`) + resolved timezone name."""
    resolved_tz, tz = safe_zoneinfo(tz_name)
    text = (raw_iso or "").strip()
    if not text:
        raise ValueError("Scheduled date & time is required.")
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    dt_utc = dt.astimezone(timezone.utc)
    return dt_utc.isoformat().replace("+00:00", "Z"), resolved_tz


def compute_next_daily_run(
    daily_time_local: str,
    tz_name: str = DEFAULT_TIMEZONE,
    *,
    now_utc: datetime | None = None,
    include_missed_grace_hours: int = 0,
) -> tuple[datetime, str]:
    """Return (next_run_utc_dt, local_date_str YYYY-MM-DD) for a recurring daily HH:MM time."""
    _, tz = safe_zoneinfo(tz_name)
    ref_utc = now_utc or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)
    ref_local = ref_utc.astimezone(tz)

    hh, mm = [int(x) for x in (daily_time_local or "19:50").strip().split(":")[:2]]
    hh = max(0, min(23, hh))
    mm = max(0, min(59, mm))

    candidate_local = ref_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if candidate_local <= ref_local:
        missed_age = ref_local - candidate_local
        if include_missed_grace_hours > 0 and missed_age <= timedelta(hours=include_missed_grace_hours):
            return candidate_local.astimezone(timezone.utc), candidate_local.strftime("%Y-%m-%d")
        candidate_local = candidate_local + timedelta(days=1)
    return candidate_local.astimezone(timezone.utc), candidate_local.strftime("%Y-%m-%d")


def is_permanent_upload_error(exc_or_msg: Exception | str) -> tuple[bool, str]:
    """Classify upload/processing errors as permanent (stop retrying) vs transient (backoff retry)."""
    msg = str(exc_or_msg or "").lower()
    for marker in PERMANENT_ERROR_MARKERS:
        if marker in msg:
            if "quota" in marker:
                return True, "youtube_quota_exceeded"
            if "grant" in marker or "revoked" in marker or "unauthorized" in marker or "authorization" in marker:
                return True, "auth_required"
            if "scope" in marker or "permission" in marker:
                return True, "insufficient_scopes"
            if "not exist" in marker or "not found" in marker:
                return True, "video_missing"
            return True, "permanent_config_error"
    if "401" in msg or "invalid credentials" in msg:
        return True, "auth_401"
    if "403" in msg and ("forbidden" in msg or "quota" in msg or "uploadlimit" in msg):
        return True, "forbidden_403"
    if "429" in msg or "ratelimit" in msg or "rate limit" in msg:
        return False, "rate_limited"
    if "timeout" in msg or "timed out" in msg or "temporar" in msg or "502" in msg or "503" in msg or "504" in msg or "500" in msg:
        return False, "transient_network_or_server"
    return False, "retryable_error"


def retry_backoff_seconds(attempt_count: int) -> int:
    """Exponential backoff capped cleanly for scheduled uploads: 2m, 5m, 15m, 30m."""
    schedule = [120, 300, 900, 1800]
    idx = max(0, min(len(schedule) - 1, attempt_count - 1))
    return schedule[idx]


def _supabase_creds() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key or not url.startswith("https://"):
        return None
    return url, key


def _sb_headers(key: str, prefer: str = "") -> dict[str, str]:
    h = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if prefer:
        h["Prefer"] = prefer
    return h


def _sb_rest(
    method: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    payload: Any = None,
    prefer: str = "",
) -> Any:
    creds = _supabase_creds()
    if creds is None:
        raise RuntimeError("Supabase is not configured.")
    url, key = creds
    r = httpx.request(
        method,
        f"{url}/rest/v1/{path.lstrip('/')}",
        params=params,
        json=payload,
        headers=_sb_headers(key, prefer=prefer),
        timeout=20.0,
    )
    if r.is_error:
        raise RuntimeError(f"Supabase REST {method} {path} HTTP {r.status_code}: {r.text[:220]}")
    return r.json() if r.content else None


def supabase_scheduler_available() -> bool:
    if _supabase_creds() is None:
        return False
    try:
        _sb_rest("GET", JOBS_TABLE, params={"select": "id", "limit": "1"})
        return True
    except Exception:
        return False


def _normalize_job_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    raw_tags = out.get("tags_json") or "[]"
    try:
        out["tags"] = json.loads(raw_tags) if isinstance(raw_tags, str) else list(raw_tags)
    except Exception:
        out["tags"] = []
    raw_prev = out.get("previous_topics_json") or "[]"
    try:
        out["previous_topics"] = json.loads(raw_prev) if isinstance(raw_prev, str) else list(raw_prev)
    except Exception:
        out["previous_topics"] = []
    out["auto_publish"] = bool(out.get("auto_publish"))
    out["is_permanent_error"] = bool(out.get("is_permanent_error"))
    out["replacement_count"] = int(out.get("replacement_count") or 0)
    out["max_replacements"] = int(out.get("max_replacements") or MAX_REVIEW_REPLACEMENTS)
    out["duration_sec"] = float(out.get("duration_sec") or 0.0)
    return out


def sync_config_to_cloud(cfg: dict[str, Any]) -> bool:
    """Mirror recurring daily schedule settings to Supabase Postgres so external workers read live config."""
    if _supabase_creds() is None:
        return False
    payload = {
        "id": "daily",
        "enabled": bool(cfg.get("enabled")),
        "daily_time_local": str(cfg.get("daily_time_local") or "19:50"),
        "timezone": safe_zoneinfo(cfg.get("timezone"))[0],
        "privacy_status": str(cfg.get("privacy_status") or "public"),
        "auto_approve_scripts": bool(cfg.get("auto_approve_scripts", True)),
        "auto_publish": bool(cfg.get("auto_publish", False)),
        "min_director_score": float(cfg.get("min_director_score") or 7.0),
        "categories_json": json.dumps(cfg.get("categories") or ["Minecraft Mysteries"]),
        "last_run_at": cfg.get("last_run_at") or None,
        "next_run_at": cfg.get("next_run_at") or None,
        "updated_at": utc_now(),
    }
    try:
        _sb_rest(
            "POST",
            CONFIG_TABLE,
            payload=payload,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return True
    except Exception as exc:
        print(f"[cloud_scheduler] sync_config_to_cloud skipped: {exc}", flush=True)
        return False


def get_cloud_schedule_config() -> dict[str, Any] | None:
    if _supabase_creds() is not None:
        try:
            rows = _sb_rest("GET", CONFIG_TABLE, params={"select": "*", "id": "eq.daily", "limit": "1"})
            if rows:
                cfg = dict(rows[0])
                cfg["categories"] = json.loads(cfg.get("categories_json") or '["Minecraft Mysteries"]')
                return cfg
        except Exception:
            pass
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedule_config WHERE id = 'daily'").fetchone()
    if not row:
        return None
    cfg = dict(row)
    cfg["enabled"] = bool(cfg.get("enabled"))
    cfg["auto_publish"] = bool(cfg.get("auto_publish"))
    cfg["auto_approve_scripts"] = bool(cfg.get("auto_approve_scripts"))
    cfg["categories"] = json.loads(cfg.get("categories_json") or '["Minecraft Mysteries"]')
    return cfg


def create_scheduled_job(
    *,
    job_type: str,
    scheduled_for_iso: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    project_id: str = "",
    title: str = "",
    description: str = "",
    tags: list[str] | None = None,
    category: str = "Minecraft Mysteries",
    privacy_status: str = "public",
    auto_publish: bool = False,
    video_storage_key: str = "",
    review_video_storage_key: str = "",
    thumbnail_storage_key: str = "",
    duration_sec: float = 0.0,
    video_local_path: str = "",
    idempotency_key: str = "",
    max_attempts: int = 4,
    status: str = "scheduled",
    parent_job_id: str = "",
    replacement_count: int = 0,
    max_replacements: int = MAX_REVIEW_REPLACEMENTS,
    previous_topics: list[str] | None = None,
    approved_at: str | None = None,
    reviewed_at: str | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Create a persistent scheduled job (idempotent via unique idempotency_key)."""
    if job_type not in VALID_JOB_TYPES:
        raise ValueError(f"job_type must be one of {VALID_JOB_TYPES}.")
    if status not in VALID_STATUSES:
        raise ValueError(f"status must be one of {VALID_STATUSES}.")
    if privacy_status not in ("public", "unlisted", "private"):
        raise ValueError("privacy_status must be public, unlisted, or private.")
    if job_type in ("publish_project", "review_upload") and not (project_id or video_storage_key or review_video_storage_key):
        raise ValueError("project_id or video storage key is required for upload jobs.")
    # Mandatory approval guard: upload jobs cannot be auto-published without approved_at.
    if job_type in ("publish_project", "review_upload") and auto_publish and not approved_at:
        auto_publish = False

    sched_utc, resolved_tz = parse_scheduled_time(scheduled_for_iso, timezone_name)
    idem = (idempotency_key or "").strip() or (
        f"pub:{project_id}:{sched_utc}" if job_type in ("publish_project", "review_upload") else f"daily:{sched_utc[:10]}"
    )
    job_id = "job_" + uuid.uuid4().hex[:12]
    now = utc_now()
    tags_json = json.dumps([str(t).strip().lstrip("#") for t in (tags or []) if str(t).strip()][:20], ensure_ascii=False)
    prev_topics_json = json.dumps([str(t).strip() for t in (previous_topics or []) if str(t).strip()][:20], ensure_ascii=False)

    record = {
        "id": job_id,
        "idempotency_key": idem,
        "job_type": job_type,
        "project_id": project_id,
        "title": title[:95],
        "description": description[:4900],
        "tags_json": tags_json,
        "category": category or "Minecraft Mysteries",
        "privacy_status": privacy_status,
        "auto_publish": bool(auto_publish),
        "video_storage_key": video_storage_key,
        "review_video_storage_key": review_video_storage_key or video_storage_key,
        "thumbnail_storage_key": thumbnail_storage_key,
        "duration_sec": float(duration_sec or 0.0),
        "video_local_path": video_local_path,
        "timezone": resolved_tz,
        "scheduled_for": sched_utc,
        "status": status,
        "attempt_count": 0,
        "max_attempts": max(1, min(10, int(max_attempts))),
        "next_retry_at": None,
        "is_permanent_error": False,
        "error_code": "",
        "last_error": "",
        "rejection_reason": "",
        "replacement_count": max(0, int(replacement_count or 0)),
        "max_replacements": max(1, min(10, int(max_replacements or MAX_REVIEW_REPLACEMENTS))),
        "parent_job_id": parent_job_id,
        "previous_topics_json": prev_topics_json,
        "reviewed_at": reviewed_at,
        "approved_at": approved_at,
        "uploaded_at": None,
        "generated_at": generated_at,
        "youtube_video_id": "",
        "youtube_url": "",
        "locked_by": "",
        "locked_at": None,
        "lease_expires_at": None,
        "completed_at": None,
        "created_at": now,
        "updated_at": now,
    }

    if supabase_scheduler_available():
        existing = _sb_rest("GET", JOBS_TABLE, params={"select": "*", "idempotency_key": f"eq.{idem}", "limit": "1"})
        if existing:
            return _normalize_job_row(existing[0])
        rows = _sb_rest("POST", JOBS_TABLE, payload=record, prefer="return=representation")
        return _normalize_job_row(rows[0] if rows else record)

    with get_conn() as conn:
        existing_row = conn.execute(
            "SELECT * FROM cloud_scheduled_jobs WHERE idempotency_key = ?", (idem,)
        ).fetchone()
        if existing_row:
            return _normalize_job_row(dict(existing_row))
        conn.execute(
            """
            INSERT INTO cloud_scheduled_jobs (
                id, idempotency_key, job_type, project_id, title, description, tags_json,
                category, privacy_status, auto_publish, video_storage_key, review_video_storage_key,
                thumbnail_storage_key, duration_sec, video_local_path,
                timezone, scheduled_for, status, attempt_count, max_attempts, next_retry_at,
                is_permanent_error, error_code, last_error, rejection_reason,
                replacement_count, max_replacements, parent_job_id, previous_topics_json,
                reviewed_at, approved_at, uploaded_at, generated_at,
                youtube_video_id, youtube_url,
                locked_by, locked_at, lease_expires_at, completed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["id"], record["idempotency_key"], record["job_type"], record["project_id"],
                record["title"], record["description"], record["tags_json"], record["category"],
                record["privacy_status"], 1 if record["auto_publish"] else 0,
                record["video_storage_key"], record["review_video_storage_key"],
                record["thumbnail_storage_key"], record["duration_sec"],
                record["video_local_path"], record["timezone"],
                record["scheduled_for"], record["status"], record["attempt_count"], record["max_attempts"],
                record["next_retry_at"], 0, record["error_code"], record["last_error"],
                record["rejection_reason"], record["replacement_count"], record["max_replacements"],
                record["parent_job_id"], record["previous_topics_json"],
                record["reviewed_at"], record["approved_at"], record["uploaded_at"], record["generated_at"],
                record["youtube_video_id"], record["youtube_url"], record["locked_by"],
                record["locked_at"], record["lease_expires_at"], record["completed_at"],
                record["created_at"], record["updated_at"],
            ),
        )
    return _normalize_job_row(record)


def enqueue_due_daily_job(grace_hours: int = 6) -> dict[str, Any] | None:
    """Ensure today's recurring daily_short job exists in the persistent queue if schedule is enabled."""
    cfg = get_cloud_schedule_config()
    if not cfg or not cfg.get("enabled"):
        return None
    tz_name = safe_zoneinfo(cfg.get("timezone"))[0]
    next_dt_utc, local_date = compute_next_daily_run(
        str(cfg.get("daily_time_local") or "19:50"),
        tz_name,
        include_missed_grace_hours=grace_hours,
    )
    now_utc = datetime.now(timezone.utc)
    if next_dt_utc > now_utc + timedelta(minutes=5):
        return None
    cats = cfg.get("categories") or ["Minecraft Mysteries"]
    cat = cats[0] if isinstance(cats, list) and cats else "Minecraft Mysteries"
    return create_scheduled_job(
        job_type="daily_short",
        scheduled_for_iso=next_dt_utc.isoformat().replace("+00:00", "Z"),
        timezone_name=tz_name,
        title=f"Daily Short ({local_date})",
        category=cat,
        privacy_status=str(cfg.get("privacy_status") or "public"),
        # Mandatory human review: daily scheduled runs ALWAYS stop at pending_review.
        auto_publish=False,
        idempotency_key=f"daily_short:{local_date}",
    )


def enqueue_manual_generation_job(
    *,
    category: str = "",
    idempotency_key: str = "",
    timezone_name: str = DEFAULT_TIMEZONE,
    privacy_status: str = "",
) -> dict[str, Any]:
    """Create ONE immediate manual generation job (works even when daily automation is disabled).

    Mandatory review: ALWAYS sets auto_publish=False so the rendered Short stops at pending_review.
    """
    cfg = get_cloud_schedule_config() or {}
    resolved_tz = safe_zoneinfo(timezone_name or cfg.get("timezone"))[0]
    cats = cfg.get("categories") or ["Minecraft Mysteries"]
    chosen_cat = (category or "").strip() or (cats[0] if isinstance(cats, list) and cats else "Minecraft Mysteries")
    chosen_privacy = (privacy_status or cfg.get("privacy_status") or "public").strip().lower()
    if chosen_privacy not in ("public", "unlisted", "private"):
        chosen_privacy = "public"

    now_iso = utc_now()
    idem = (idempotency_key or "").strip() or f"manual:{uuid.uuid4().hex[:12]}"
    local_label = datetime.now(safe_zoneinfo(resolved_tz)[1]).strftime("%d %b %H:%M")
    return create_scheduled_job(
        job_type="daily_short",
        scheduled_for_iso=now_iso,
        timezone_name=resolved_tz,
        title=f"Manual Short ({local_label} IST)",
        category=chosen_cat,
        privacy_status=chosen_privacy,
        auto_publish=False,
        status="scheduled",
        idempotency_key=idem,
    )


def claim_job_by_id(job_id: str, worker_id: str, lease_seconds: int = 1800) -> dict[str, Any] | None:
    """Atomically claim ONE specific generation job so manual runs never touch unrelated jobs."""
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat().replace("+00:00", "Z")
    lease_iso = (now_dt + timedelta(seconds=max(60, lease_seconds))).isoformat().replace("+00:00", "Z")

    job = get_job(job_id)
    if not job:
        return None
    if job["status"] not in ("scheduled", "retry_pending"):
        return None
    if job.get("is_permanent_error") or int(job.get("attempt_count") or 0) >= int(job.get("max_attempts") or 4):
        return None
    next_attempt = int(job.get("attempt_count") or 0) + 1

    if supabase_scheduler_available():
        rows = _sb_rest(
            "PATCH",
            JOBS_TABLE,
            params={
                "id": f"eq.{job_id}",
                "status": "in.(scheduled,retry_pending)",
                "is_permanent_error": "eq.false",
            },
            payload={
                "status": "queued",
                "locked_by": worker_id,
                "locked_at": now_iso,
                "lease_expires_at": lease_iso,
                "attempt_count": next_attempt,
                "updated_at": now_iso,
            },
            prefer="return=representation",
        )
        return _normalize_job_row(rows[0]) if rows else None

    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE cloud_scheduled_jobs
            SET status = 'queued', locked_by = ?, locked_at = ?, lease_expires_at = ?,
                attempt_count = attempt_count + 1, updated_at = ?
            WHERE id = ? AND status IN ('scheduled', 'retry_pending')
              AND is_permanent_error = 0 AND attempt_count < max_attempts
            """,
            (worker_id, now_iso, lease_iso, now_iso, job_id),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute("SELECT * FROM cloud_scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
    return _normalize_job_row(dict(row)) if row else None


def list_scheduled_jobs(limit: int = 50) -> dict[str, Any]:
    lim = max(1, min(200, int(limit)))
    if supabase_scheduler_available():
        rows = _sb_rest(
            "GET",
            JOBS_TABLE,
            params={"select": "*", "order": "scheduled_for.desc", "limit": str(lim)},
        )
        runs = _sb_rest(
            "GET",
            RUNS_TABLE,
            params={"select": "*", "order": "started_at.desc", "limit": "50"},
        )
        return {
            "backend": "supabase_postgres",
            "timezone": DEFAULT_TIMEZONE,
            "jobs": [_normalize_job_row(r) for r in (rows or [])],
            "runs": list(runs or []),
        }

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM cloud_scheduled_jobs ORDER BY scheduled_for DESC LIMIT ?", (lim,)
        ).fetchall()
        runs = conn.execute(
            "SELECT * FROM cloud_job_runs ORDER BY started_at DESC LIMIT 50"
        ).fetchall()
    return {
        "backend": "local_sqlite",
        "timezone": DEFAULT_TIMEZONE,
        "jobs": [_normalize_job_row(dict(r)) for r in rows],
        "runs": [dict(r) for r in runs],
    }


def claim_due_jobs(worker_id: str, limit: int = 3, lease_seconds: int = 1800) -> list[dict[str, Any]]:
    """Atomically claim due jobs so concurrent workers never double-upload."""
    if supabase_scheduler_available():
        creds = _supabase_creds()
        assert creds is not None
        url, key = creds
        r = httpx.post(
            f"{url}/rest/v1/rpc/claim_due_cloud_jobs",
            headers=_sb_headers(key),
            json={"p_worker_id": worker_id, "p_limit": limit, "p_lease_seconds": lease_seconds},
            timeout=20.0,
        )
        if r.is_error:
            raise RuntimeError(f"claim_due_cloud_jobs HTTP {r.status_code}: {r.text[:200]}")
        return [_normalize_job_row(row) for row in (r.json() or [])]

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat().replace("+00:00", "Z")
    lease_iso = (now_dt + timedelta(seconds=max(60, lease_seconds))).isoformat().replace("+00:00", "Z")
    claimed: list[dict[str, Any]] = []
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT * FROM cloud_scheduled_jobs
            WHERE (
                (
                    job_type = 'daily_short'
                    AND (
                        (status = 'scheduled' AND scheduled_for <= ?)
                        OR (status = 'retry_pending' AND COALESCE(next_retry_at, scheduled_for) <= ?)
                        OR (status IN ('queued', 'processing') AND (lease_expires_at IS NULL OR lease_expires_at < ?))
                    )
                )
                OR (
                    job_type IN ('publish_project', 'review_upload')
                    AND approved_at IS NOT NULL
                    AND rejection_reason = ''
                    AND youtube_video_id = ''
                    AND (
                        (status IN ('approved', 'scheduled') AND scheduled_for <= ?)
                        OR (status = 'retry_pending' AND COALESCE(next_retry_at, scheduled_for) <= ?)
                        OR (status IN ('queued', 'processing', 'uploading') AND (lease_expires_at IS NULL OR lease_expires_at < ?))
                    )
                )
            )
            AND status NOT IN ('pending_review', 'rejected', 'review_limit_reached', 'completed', 'cancelled', 'failed')
            AND attempt_count < max_attempts
            AND is_permanent_error = 0
            ORDER BY
                CASE WHEN job_type IN ('publish_project', 'review_upload') THEN 0 ELSE 1 END ASC,
                scheduled_for ASC
            LIMIT ?
            """,
            (now_iso, now_iso, now_iso, now_iso, now_iso, now_iso, limit),
        ).fetchall()
        for row in rows:
            cur = conn.execute(
                """
                UPDATE cloud_scheduled_jobs
                SET status = 'queued', locked_by = ?, locked_at = ?, lease_expires_at = ?,
                    attempt_count = attempt_count + 1, updated_at = ?
                WHERE id = ? AND status = ?
                """,
                (worker_id, now_iso, lease_iso, now_iso, row["id"], row["status"]),
            )
            if cur.rowcount == 1:
                updated = conn.execute("SELECT * FROM cloud_scheduled_jobs WHERE id = ?", (row["id"],)).fetchone()
                if updated:
                    claimed.append(_normalize_job_row(dict(updated)))
    return claimed


def update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return None
    fields["updated_at"] = utc_now()
    if supabase_scheduler_available():
        rows = _sb_rest(
            "PATCH",
            JOBS_TABLE,
            params={"id": f"eq.{job_id}"},
            payload=fields,
            prefer="return=representation",
        )
        return _normalize_job_row(rows[0]) if rows else None

    sql_fields = {k: (1 if isinstance(v, bool) and v else (0 if isinstance(v, bool) else v)) for k, v in fields.items()}
    sets = ", ".join(f"{k} = ?" for k in sql_fields)
    with get_conn() as conn:
        conn.execute(f"UPDATE cloud_scheduled_jobs SET {sets} WHERE id = ?", (*sql_fields.values(), job_id))
        row = conn.execute("SELECT * FROM cloud_scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
    return _normalize_job_row(dict(row)) if row else None


def record_job_run(
    job_id: str,
    worker_id: str,
    attempt_number: int,
    status: str,
    message: str = "",
    error_code: str = "",
    youtube_video_id: str = "",
    started_at: str | None = None,
) -> None:
    now = utc_now()
    payload = {
        "job_id": job_id,
        "worker_id": worker_id,
        "attempt_number": int(attempt_number),
        "status": status,
        "message": str(message or "")[:1000],
        "error_code": str(error_code or "")[:80],
        "youtube_video_id": str(youtube_video_id or "")[:64],
        "started_at": started_at or now,
        "finished_at": now,
    }
    if supabase_scheduler_available():
        try:
            _sb_rest("POST", RUNS_TABLE, payload=payload, prefer="return=minimal")
        except Exception as exc:
            print(f"[cloud_scheduler] record_job_run failed: {exc}", flush=True)
        return
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO cloud_job_runs
            (job_id, worker_id, attempt_number, status, message, error_code, youtube_video_id, started_at, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["job_id"], payload["worker_id"], payload["attempt_number"],
                payload["status"], payload["message"], payload["error_code"],
                payload["youtube_video_id"], payload["started_at"], payload["finished_at"],
            ),
        )


def retry_job_now(job_id: str) -> dict[str, Any]:
    now = utc_now()
    updated = update_job(
        job_id,
        status="scheduled",
        scheduled_for=now,
        next_retry_at=None,
        is_permanent_error=False,
        error_code="",
        last_error="",
        locked_by="",
        locked_at=None,
        lease_expires_at=None,
        attempt_count=0,
    )
    if not updated:
        raise ValueError(f"Scheduled job {job_id} not found.")
    return updated


def cancel_job(job_id: str) -> dict[str, Any]:
    updated = update_job(
        job_id,
        status="cancelled",
        locked_by="",
        locked_at=None,
        lease_expires_at=None,
    )
    if not updated:
        raise ValueError(f"Scheduled job {job_id} not found.")
    return updated


def get_job(job_id: str) -> dict[str, Any] | None:
    if supabase_scheduler_available():
        rows = _sb_rest("GET", JOBS_TABLE, params={"select": "*", "id": f"eq.{job_id}", "limit": "1"})
        return _normalize_job_row(rows[0]) if rows else None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM cloud_scheduled_jobs WHERE id = ?", (job_id,)).fetchone()
    return _normalize_job_row(dict(row)) if row else None


def approve_review_job(
    job_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    privacy_status: str | None = None,
) -> dict[str, Any]:
    """Approve a pending_review job and atomically create ONE separate review_upload job."""
    job = get_job(job_id)
    if not job:
        raise ValueError(f"Review job {job_id} not found.")
    if job["status"] != "pending_review":
        raise PermissionError(f"Job {job_id} cannot be approved from status '{job['status']}'.")
    if job.get("rejection_reason"):
        raise PermissionError("Rejected videos cannot be approved or uploaded.")
    storage_key = str(job.get("review_video_storage_key") or job.get("video_storage_key") or "").strip()
    if not storage_key and not job.get("video_local_path"):
        raise ValueError("Rendered video storage key is missing for this review job.")

    now = utc_now()
    final_title = (title if title is not None else job.get("title") or "").strip()[:95]
    final_desc = (description if description is not None else job.get("description") or "").strip()[:4900]
    final_tags = tags if tags is not None else (job.get("tags") or [])
    final_privacy = (privacy_status or job.get("privacy_status") or "public").strip().lower()
    if final_privacy not in ("public", "unlisted", "private"):
        raise ValueError("privacy_status must be public, unlisted, or private.")

    # Conditional transition prevents duplicate approval race conditions
    if supabase_scheduler_available():
        rows = _sb_rest(
            "PATCH",
            JOBS_TABLE,
            params={"id": f"eq.{job_id}", "status": "eq.pending_review"},
            payload={
                "status": "approved",
                "title": final_title,
                "description": final_desc,
                "tags_json": json.dumps(final_tags, ensure_ascii=False),
                "privacy_status": final_privacy,
                "reviewed_at": now,
                "approved_at": now,
                "auto_publish": True,
                "updated_at": now,
            },
            prefer="return=representation",
        )
        if not rows:
            raise PermissionError(f"Job {job_id} was already reviewed or changed state.")
        approved_job = _normalize_job_row(rows[0])
    else:
        with get_conn() as conn:
            cur = conn.execute(
                """
                UPDATE cloud_scheduled_jobs
                SET status = 'approved', title = ?, description = ?, tags_json = ?,
                    privacy_status = ?, reviewed_at = ?, approved_at = ?, auto_publish = 1, updated_at = ?
                WHERE id = ? AND status = 'pending_review'
                """,
                (final_title, final_desc, json.dumps(final_tags, ensure_ascii=False), final_privacy, now, now, now, job_id),
            )
            if cur.rowcount != 1:
                raise PermissionError(f"Job {job_id} was already reviewed or changed state.")
        approved_job = get_job(job_id) or job

    upload_job = create_scheduled_job(
        job_type="review_upload",
        scheduled_for_iso=now,
        timezone_name=approved_job.get("timezone") or DEFAULT_TIMEZONE,
        project_id=approved_job.get("project_id") or "",
        title=final_title,
        description=final_desc,
        tags=final_tags,
        category=approved_job.get("category") or "Minecraft Mysteries",
        privacy_status=final_privacy,
        auto_publish=True,
        video_storage_key=storage_key,
        review_video_storage_key=storage_key,
        thumbnail_storage_key=approved_job.get("thumbnail_storage_key") or "",
        duration_sec=float(approved_job.get("duration_sec") or 0.0),
        video_local_path=approved_job.get("video_local_path") or "",
        status="approved",
        parent_job_id=job_id,
        approved_at=now,
        reviewed_at=now,
        generated_at=approved_job.get("generated_at"),
        idempotency_key=f"review_upload:{job_id}",
    )
    return {"review_job": approved_job, "upload_job": upload_job}


def reject_review_job(job_id: str, reason: str = "") -> dict[str, Any]:
    """Reject a pending_review job and queue up to max_replacements automatic regenerations."""
    job = get_job(job_id)
    if not job:
        raise ValueError(f"Review job {job_id} not found.")
    if job["status"] != "pending_review":
        raise PermissionError(f"Job {job_id} cannot be rejected from status '{job['status']}'.")

    now = utc_now()
    clean_reason = str(reason or "").strip()[:500] or "Rejected during video review"
    next_count = int(job.get("replacement_count") or 0) + 1
    max_rep = int(job.get("max_replacements") or MAX_REVIEW_REPLACEMENTS)
    root_id = str(job.get("parent_job_id") or job_id)
    prev_topics = list(job.get("previous_topics") or [])
    if job.get("title"):
        prev_topics.append(f"{job['title']} (Rejected: {clean_reason[:120]})")
    prev_topics = prev_topics[-20:]

    limit_reached = next_count >= max_rep
    new_status = "review_limit_reached" if limit_reached else "rejected"

    if supabase_scheduler_available():
        rows = _sb_rest(
            "PATCH",
            JOBS_TABLE,
            params={"id": f"eq.{job_id}", "status": "eq.pending_review"},
            payload={
                "status": new_status,
                "rejection_reason": clean_reason,
                "replacement_count": next_count,
                "previous_topics_json": json.dumps(prev_topics, ensure_ascii=False),
                "reviewed_at": now,
                "approved_at": None,
                "auto_publish": False,
                "updated_at": now,
            },
            prefer="return=representation",
        )
        if not rows:
            raise PermissionError(f"Job {job_id} was already reviewed or changed state.")
        rejected_job = _normalize_job_row(rows[0])
    else:
        with get_conn() as conn:
            cur = conn.execute(
                """
                UPDATE cloud_scheduled_jobs
                SET status = ?, rejection_reason = ?, replacement_count = ?, previous_topics_json = ?,
                    reviewed_at = ?, approved_at = NULL, auto_publish = 0, updated_at = ?
                WHERE id = ? AND status = 'pending_review'
                """,
                (new_status, clean_reason, next_count, json.dumps(prev_topics, ensure_ascii=False), now, now, job_id),
            )
            if cur.rowcount != 1:
                raise PermissionError(f"Job {job_id} was already reviewed or changed state.")
        rejected_job = get_job(job_id) or job

    replacement_job = None
    if not limit_reached:
        replacement_job = create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso=now,
            timezone_name=rejected_job.get("timezone") or DEFAULT_TIMEZONE,
            title=f"Replacement #{next_count} ({rejected_job.get('category') or 'Short'})",
            category=rejected_job.get("category") or "Minecraft Mysteries",
            privacy_status=rejected_job.get("privacy_status") or "public",
            auto_publish=False,
            status="scheduled",
            parent_job_id=root_id,
            replacement_count=next_count,
            max_replacements=max_rep,
            previous_topics=prev_topics,
            idempotency_key=f"regen:{root_id}:{next_count}",
        )
    return {
        "rejected_job": rejected_job,
        "replacement_job": replacement_job,
        "limit_reached": limit_reached,
        "replacement_count": next_count,
        "max_replacements": max_rep,
    }


def upload_render_for_cloud_worker(project_id: str, video_path: Path) -> str:
    """Upload a finished MP4 to Supabase Storage `renders/<project_id>.mp4` (chunked >16 MB) for cloud upload."""
    creds = _supabase_creds()
    if creds is None or not video_path.exists():
        return ""
    from backend.services.supabase_backup import _ensure_bucket, _upload_one_file

    url, key = creds
    _ensure_bucket(url, key)
    rel = f"{project_id}.mp4"
    st = video_path.stat()
    with httpx.Client(timeout=180.0) as client:
        ok = _upload_one_file(client, url, key, video_path, "renders", rel, st.st_size, int(st.st_mtime))
    return f"renders/{rel}" if ok else ""


def upload_thumbnail_for_cloud_worker(project_id: str, thumb_path: Path) -> str:
    """Upload a thumbnail JPG to Supabase Storage `renders/<project_id>_thumb.jpg`."""
    creds = _supabase_creds()
    if creds is None or not thumb_path.exists():
        return ""
    from backend.services.supabase_backup import _ensure_bucket, _upload_one_file

    url, key = creds
    _ensure_bucket(url, key)
    rel = f"{project_id}_thumb.jpg"
    st = thumb_path.stat()
    with httpx.Client(timeout=60.0) as client:
        ok = _upload_one_file(client, url, key, thumb_path, "renders", rel, st.st_size, int(st.st_mtime))
    return f"renders/{rel}" if ok else ""


def download_render_for_cloud_worker(video_storage_key: str, dest_path: Path) -> bool:
    """Stream a rendered MP4 (single or chunked) from Supabase Storage to `dest_path`."""
    creds = _supabase_creds()
    if creds is None or not video_storage_key:
        return False
    from backend.services.supabase_backup import _restore_manifest_entry, _restore_single_remote_entry

    url, key = creds
    rel = video_storage_key.removeprefix("renders/").lstrip("/")
    root_dir = dest_path.parent
    root_dir.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=180.0) as client:
        if _restore_manifest_entry(client, url, key, root_dir, "renders", f"renders/{rel}.manifest.json"):
            candidate = root_dir / rel
            if candidate.exists() and candidate != dest_path:
                candidate.replace(dest_path)
            return dest_path.exists()
        if _restore_single_remote_entry(client, url, key, root_dir, "renders", f"renders/{rel}", 0):
            candidate = root_dir / rel
            if candidate.exists() and candidate != dest_path:
                candidate.replace(dest_path)
            return dest_path.exists()
    return dest_path.exists()
