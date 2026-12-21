"""Verification tests for Lapemint Cloud Scheduler, idempotency, locking, timezone & retries."""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend import db
from backend.cloud_worker import _execute_publish_job, process_due_jobs
from backend.services import cloud_scheduler as cs


class CloudSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        self._orig_sb_url = os.environ.pop("SUPABASE_URL", None)
        self._orig_sb_key = os.environ.pop("SUPABASE_SECRET_KEY", None)
        db.DB_PATH = Path(self._tmp.name) / "test_studio.db"
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        if self._orig_sb_url is not None:
            os.environ["SUPABASE_URL"] = self._orig_sb_url
        if self._orig_sb_key is not None:
            os.environ["SUPABASE_SECRET_KEY"] = self._orig_sb_key
        self._tmp.cleanup()

    def test_timezone_parse_ist(self) -> None:
        # 19:00 IST (UTC+5:30) == 13:30 UTC
        utc_iso, tz_name = cs.parse_scheduled_time("2026-12-21T19:00", "Asia/Kolkata")
        self.assertEqual(tz_name, "Asia/Kolkata")
        self.assertEqual(utc_iso, "2026-12-21T13:30:00Z")

    def test_daily_missed_run_grace_window(self) -> None:
        # 20:30 IST on Dec 20 (15:00 UTC), daily time is 19:00 IST -> missed by 90m -> recovered!
        now_utc = datetime(2026, 12, 20, 15, 0, 0, tzinfo=timezone.utc)
        next_dt, local_date = cs.compute_next_daily_run("19:00", "Asia/Kolkata", now_utc=now_utc, include_missed_grace_hours=6)
        self.assertEqual(local_date, "2026-12-20")
        self.assertEqual(next_dt.isoformat(), "2026-12-20T13:30:00+00:00")

        # Without grace window -> rolls to next day Dec 21
        next_dt2, local_date2 = cs.compute_next_daily_run("19:00", "Asia/Kolkata", now_utc=now_utc, include_missed_grace_hours=0)
        self.assertEqual(local_date2, "2026-12-21")
        self.assertEqual(next_dt2.isoformat(), "2026-12-21T13:30:00+00:00")

    def test_idempotency_and_persistence(self) -> None:
        j1 = cs.create_scheduled_job(
            job_type="publish_project",
            scheduled_for_iso="2026-12-21T19:00",
            timezone_name="Asia/Kolkata",
            project_id="proj_abc",
            title="Herobrine Seed",
            privacy_status="private",
            auto_publish=True,
        )
        j2 = cs.create_scheduled_job(
            job_type="publish_project",
            scheduled_for_iso="2026-12-21T19:00",
            timezone_name="Asia/Kolkata",
            project_id="proj_abc",
            title="Herobrine Seed",
            privacy_status="private",
            auto_publish=True,
        )
        self.assertEqual(j1["id"], j2["id"])

        # Re-initialize DB (simulates backend restart) and verify pending job survives
        db.init_db()
        listed = cs.list_scheduled_jobs()
        self.assertEqual(len(listed["jobs"]), 1)
        self.assertEqual(listed["jobs"][0]["status"], "scheduled")

    def test_atomic_claim_prevents_double_processing(self) -> None:
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat().replace("+00:00", "Z")
        job = cs.create_scheduled_job(
            job_type="publish_project",
            scheduled_for_iso=past_iso,
            timezone_name="UTC",
            project_id="proj_claim",
            title="Atomic Test",
            auto_publish=True,
            approved_at=past_iso,
            status="approved",
        )
        w1 = cs.claim_due_jobs("worker-1", limit=3)
        w2 = cs.claim_due_jobs("worker-2", limit=3)
        self.assertEqual([j["id"] for j in w1], [job["id"]])
        self.assertEqual(w2, [])

    def test_error_classification_and_backoff(self) -> None:
        self.assertTrue(cs.is_permanent_upload_error("invalid_grant: Token has been expired or revoked.")[0])
        self.assertTrue(cs.is_permanent_upload_error("YouTube quotaExceeded for project")[0])
        self.assertTrue(cs.is_permanent_upload_error(FileNotFoundError("Video file not found"))[0])
        self.assertFalse(cs.is_permanent_upload_error("HTTP 503 Service temporarily unavailable")[0])
        self.assertFalse(cs.is_permanent_upload_error("HTTP 429 rateLimitExceeded")[0])
        self.assertEqual(cs.retry_backoff_seconds(1), 120)
        self.assertEqual(cs.retry_backoff_seconds(2), 300)
        self.assertEqual(cs.retry_backoff_seconds(3), 900)

    def test_retry_and_cancel(self) -> None:
        j = cs.create_scheduled_job(
            job_type="publish_project",
            scheduled_for_iso="2026-12-25T19:00",
            timezone_name="Asia/Kolkata",
            project_id="proj_rc",
            title="Retry Cancel Test",
            auto_publish=True,
        )
        cancelled = cs.cancel_job(j["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        retried = cs.retry_job_now(j["id"])
        self.assertEqual(retried["status"], "scheduled")
        self.assertEqual(retried["attempt_count"], 0)

    def test_duplicate_upload_prevented_in_worker(self) -> None:
        job = {
            "id": "job_dup",
            "job_type": "publish_project",
            "project_id": "proj_dup",
            "auto_publish": True,
            "youtube_video_id": "YT123456",
            "youtube_url": "https://www.youtube.com/shorts/YT123456",
        }
        out = asyncio.run(_execute_publish_job(job, "test-worker"))
        self.assertEqual(out["youtube_video_id"], "YT123456")
        self.assertIn("Duplicate upload prevented", out["message"])

    def test_missing_video_marks_permanent_failure_not_infinite_retry(self) -> None:
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat().replace("+00:00", "Z")
        job = cs.create_scheduled_job(
            job_type="publish_project",
            scheduled_for_iso=past_iso,
            timezone_name="UTC",
            project_id="proj_missing",
            title="Missing MP4",
            auto_publish=True,
            approved_at=past_iso,
            status="approved",
        )
        summary = asyncio.run(process_due_jobs("test-worker", max_jobs=3))
        self.assertEqual(summary["failed"], 1)
        listed = cs.list_scheduled_jobs()
        saved = [j for j in listed["jobs"] if j["id"] == job["id"]][0]
        self.assertEqual(saved["status"], "failed")
        self.assertTrue(saved["is_permanent_error"])
        self.assertEqual(saved["error_code"], "video_missing")


if __name__ == "__main__":
    unittest.main()
