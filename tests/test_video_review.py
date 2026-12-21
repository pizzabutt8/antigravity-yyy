"""Comprehensive unit & integration tests for Lapemint Mandatory Video Review & Approval System.

All YouTube uploads are mocked — NO real video is published during testing.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import cloud_worker, db
from backend.services import cloud_scheduler


class VideoReviewWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.tmp_db = self.tmp_dir / "studio.db"
        self.db_patch = mock.patch.object(db, "DB_PATH", self.tmp_db)
        self.sb_patch = mock.patch.object(cloud_scheduler, "supabase_scheduler_available", return_value=False)
        self.sync_patch = mock.patch.object(cloud_worker, "sync_studio_state_to_supabase", return_value=None)
        self.restore_patch = mock.patch.object(cloud_worker, "restore_media_files_sync", return_value=None)
        self.db_patch.start()
        self.sb_patch.start()
        self.sync_patch.start()
        self.restore_patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self.restore_patch.stop()
        self.sync_patch.stop()
        self.sb_patch.stop()
        self.db_patch.stop()
        self._tmp.cleanup()

    def _seed_project(self, project_id: str = "proj_rev_1", title: str = "Herobrine Secret") -> Path:
        mp4 = self.tmp_dir / f"{project_id}.mp4"
        mp4.write_bytes(b"\x00" * 20_000)
        thumb = self.tmp_dir / f"{project_id}_thumb.jpg"
        thumb.write_bytes(b"\xff\xd8\xff" + b"\x00" * 500)
        now = db.utc_now()
        with db.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, title, topic, category, script_json, video_path, thumb_path, duration_sec, status, created_at, updated_at)
                VALUES (?, ?, ?, 'Minecraft Mysteries', ?, ?, ?, 24.5, 'gallery', ?, ?)
                """,
                (
                    project_id,
                    title,
                    title,
                    json.dumps({"title_hindi": f"{title} #Shorts", "description_hindi": "Test desc #shorts", "tags": ["minecraft", "shorts"]}),
                    str(mp4),
                    str(thumb),
                    now,
                    now,
                ),
            )
        return mp4

    def test_generation_places_video_in_pending_review_without_uploading(self) -> None:
        self._seed_project("proj_gen_1")
        job = cloud_scheduler.create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            category="Minecraft Mysteries",
            privacy_status="public",
            auto_publish=False,
        )

        async def fake_cycle(**kwargs):
            self.assertFalse(kwargs["auto_publish"], "Generation cycle must NEVER auto-publish")
            return {"project_id": "proj_gen_1", "status": "completed"}

        with mock.patch("backend.services.pipeline_runner.run_full_autonomous_cycle", side_effect=fake_cycle), \
             mock.patch("backend.services.cloud_image_packs.sync_cloud_image_packs_to_sqlite", return_value={"ok": True}), \
             mock.patch.object(cloud_worker, "upload_render_for_cloud_worker", return_value="renders/proj_gen_1.mp4"), \
             mock.patch.object(cloud_worker, "upload_thumbnail_for_cloud_worker", return_value="renders/proj_gen_1_thumb.jpg"), \
             mock.patch.object(cloud_worker, "upload_custom_video_to_youtube", new_callable=mock.AsyncMock) as mock_yt:
            summary = asyncio.run(cloud_worker.process_due_jobs(worker_id="w-gen", max_jobs=1))

        mock_yt.assert_not_called()
        self.assertEqual(summary["completed"], 1)
        stored = cloud_scheduler.get_job(job["id"])
        assert stored is not None
        self.assertEqual(stored["status"], "pending_review")
        self.assertEqual(stored["review_video_storage_key"], "renders/proj_gen_1.mp4")
        self.assertEqual(stored["thumbnail_storage_key"], "renders/proj_gen_1_thumb.jpg")
        self.assertAlmostEqual(stored["duration_sec"], 24.5, places=1)
        self.assertEqual(stored["youtube_video_id"], "")
        self.assertFalse(stored["auto_publish"])

        # Pending-review job must NEVER be claimed by a subsequent worker execution
        claimed_again = cloud_scheduler.claim_due_jobs(worker_id="w-gen-2", limit=5)
        self.assertEqual(claimed_again, [])

    def test_approve_creates_separate_upload_job_and_prevents_duplicates(self) -> None:
        self._seed_project("proj_app_1")
        rev = cloud_scheduler.create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            project_id="proj_app_1",
            title="Initial Title",
            review_video_storage_key="renders/proj_app_1.mp4",
            video_storage_key="renders/proj_app_1.mp4",
            status="pending_review",
            auto_publish=False,
        )

        res = cloud_scheduler.approve_review_job(
            rev["id"],
            title="Edited Approved Title #Shorts",
            description="Edited desc",
            tags=["shorts", "mc"],
            privacy_status="private",
        )
        self.assertEqual(res["review_job"]["status"], "approved")
        self.assertEqual(res["upload_job"]["job_type"], "review_upload")
        self.assertEqual(res["upload_job"]["idempotency_key"], f"review_upload:{rev['id']}")
        self.assertEqual(res["upload_job"]["title"], "Edited Approved Title #Shorts")
        self.assertEqual(res["upload_job"]["privacy_status"], "private")

        # Duplicate approval must be rejected
        with self.assertRaises(PermissionError):
            cloud_scheduler.approve_review_job(rev["id"])

        # Mocked YouTube upload executes ONLY the approved upload job
        async def fake_dl(_key, dest: Path):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\x00" * 20_000)
            return True

        mock_yt = mock.AsyncMock(return_value={
            "youtube_video_id": "YT_MOCK_123",
            "youtube_url": "https://www.youtube.com/shorts/YT_MOCK_123",
        })
        with mock.patch.object(cloud_worker, "download_render_for_cloud_worker", side_effect=lambda k, d: (d.parent.mkdir(parents=True, exist_ok=True), d.write_bytes(b"\x00" * 20_000), True)[2]), \
             mock.patch.object(cloud_worker, "upload_custom_video_to_youtube", mock_yt):
            summary = asyncio.run(cloud_worker.process_due_jobs(worker_id="w-pub", max_jobs=3))

        mock_yt.assert_awaited_once()
        self.assertEqual(summary["completed"], 1)
        up = cloud_scheduler.get_job(res["upload_job"]["id"])
        assert up is not None
        self.assertEqual(up["status"], "completed")
        self.assertEqual(up["youtube_video_id"], "YT_MOCK_123")
        self.assertIsNotNone(up["uploaded_at"])

        # Re-running upload worker does NOT upload again
        with mock.patch.object(cloud_worker, "upload_custom_video_to_youtube", mock_yt):
            summary2 = asyncio.run(cloud_worker.process_due_jobs(worker_id="w-pub-2", max_jobs=3))
        self.assertEqual(summary2["claimed"], 0)
        self.assertEqual(mock_yt.await_count, 1)

    def test_unapproved_and_rejected_jobs_never_upload(self) -> None:
        self._seed_project("proj_unapp")
        unapp = cloud_scheduler.create_scheduled_job(
            job_type="publish_project",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            project_id="proj_unapp",
            auto_publish=True,  # Forced False internally because approved_at is None
        )
        self.assertFalse(unapp["auto_publish"])
        self.assertEqual(cloud_scheduler.claim_due_jobs("w-sec", limit=5), [])

        rej = cloud_scheduler.create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            title="Bad Hook Video",
            review_video_storage_key="renders/proj_unapp.mp4",
            status="pending_review",
        )
        out = cloud_scheduler.reject_review_job(rej["id"], reason="Weak hook")
        self.assertEqual(out["rejected_job"]["status"], "rejected")
        self.assertIsNotNone(out["replacement_job"])

        # Attempting to approve a rejected job must fail
        with self.assertRaises(PermissionError):
            cloud_scheduler.approve_review_job(rej["id"])

        # Calling _execute_publish_job directly on a rejected job must raise PermissionError
        with mock.patch.object(cloud_worker, "upload_custom_video_to_youtube", new_callable=mock.AsyncMock) as mock_yt:
            with self.assertRaises(PermissionError):
                asyncio.run(cloud_worker._execute_publish_job(out["rejected_job"], "w-sec"))
            mock_yt.assert_not_called()

    def test_replacement_limit_pauses_at_three_rejections(self) -> None:
        job = cloud_scheduler.create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            title="Attempt 0",
            review_video_storage_key="renders/r0.mp4",
            status="pending_review",
            max_replacements=3,
        )
        # Rejection 1 -> replacement #1
        r1 = cloud_scheduler.reject_review_job(job["id"], "Reason 1")
        self.assertFalse(r1["limit_reached"])
        self.assertEqual(r1["replacement_count"], 1)
        rep1 = r1["replacement_job"]
        assert rep1 is not None
        self.assertIn("Attempt 0", rep1["previous_topics"][0])

        # Rejection 2 -> replacement #2
        cloud_scheduler.update_job(rep1["id"], status="pending_review", title="Attempt 1", review_video_storage_key="renders/r1.mp4")
        r2 = cloud_scheduler.reject_review_job(rep1["id"], "Reason 2")
        self.assertFalse(r2["limit_reached"])
        self.assertEqual(r2["replacement_count"], 2)
        rep2 = r2["replacement_job"]
        assert rep2 is not None

        # Rejection 3 -> PAUSE at review_limit_reached, NO 4th job!
        cloud_scheduler.update_job(rep2["id"], status="pending_review", title="Attempt 2", review_video_storage_key="renders/r2.mp4")
        r3 = cloud_scheduler.reject_review_job(rep2["id"], "Reason 3")
        self.assertTrue(r3["limit_reached"])
        self.assertEqual(r3["replacement_count"], 3)
        self.assertEqual(r3["rejected_job"]["status"], "review_limit_reached")
        self.assertIsNone(r3["replacement_job"])

    def test_failed_upload_retries_safely_without_marking_completed(self) -> None:
        self._seed_project("proj_retry")
        rev = cloud_scheduler.create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            project_id="proj_retry",
            title="Retry Test",
            review_video_storage_key="renders/proj_retry.mp4",
            status="pending_review",
        )
        approved = cloud_scheduler.approve_review_job(rev["id"])
        up_id = approved["upload_job"]["id"]

        with mock.patch.object(cloud_worker, "download_render_for_cloud_worker", side_effect=lambda k, d: (d.parent.mkdir(parents=True, exist_ok=True), d.write_bytes(b"\x00" * 20_000), True)[2]), \
             mock.patch.object(cloud_worker, "upload_custom_video_to_youtube", new=mock.AsyncMock(side_effect=RuntimeError("503 temporary backend error"))):
            summary = asyncio.run(cloud_worker.process_due_jobs(worker_id="w-fail", max_jobs=1))

        self.assertEqual(summary["retried"], 1)
        self.assertEqual(summary["completed"], 0)
        up = cloud_scheduler.get_job(up_id)
        assert up is not None
        self.assertEqual(up["status"], "retry_pending")
        self.assertEqual(up["youtube_video_id"], "")
        self.assertIsNotNone(up["next_retry_at"])

    def test_manual_generate_now_works_when_daily_automation_disabled_and_deduplicates(self) -> None:
        # Explicitly disable daily automation in schedule_config
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE schedule_config SET enabled = 0, auto_publish = 0 WHERE id = 'daily'"
            )
        self._seed_project("proj_manual_1", title="Manual Test Short")

        async def fake_cycle(**kwargs):
            self.assertFalse(kwargs["auto_publish"], "Manual generation must NEVER auto-publish")
            return {"project_id": "proj_manual_1", "status": "completed"}

        # First manual workflow_dispatch run creates & processes EXACTLY ONE job into pending_review
        with mock.patch("backend.services.pipeline_runner.run_full_autonomous_cycle", side_effect=fake_cycle), \
             mock.patch("backend.services.cloud_image_packs.sync_cloud_image_packs_to_sqlite", return_value={"ok": True}), \
             mock.patch.object(cloud_worker, "upload_render_for_cloud_worker", return_value="renders/proj_manual_1.mp4"), \
             mock.patch.object(cloud_worker, "upload_thumbnail_for_cloud_worker", return_value="renders/proj_manual_1_thumb.jpg"), \
             mock.patch.object(cloud_worker, "upload_custom_video_to_youtube", new_callable=mock.AsyncMock) as mock_yt:
            s1 = asyncio.run(
                cloud_worker.process_due_jobs(
                    worker_id="gha-manual-1",
                    max_jobs=1,
                    generate_now=True,
                    idempotency_key="manual:gha:999001",
                )
            )
            # Duplicate run with same workflow run ID must NOT create a second job or re-upload
            s2 = asyncio.run(
                cloud_worker.process_due_jobs(
                    worker_id="gha-manual-1-retry",
                    max_jobs=1,
                    generate_now=True,
                    idempotency_key="manual:gha:999001",
                )
            )

        mock_yt.assert_not_called()
        self.assertEqual(s1["mode"], "manual_generate")
        self.assertEqual(s1["claimed"], 1)
        self.assertEqual(s1["completed"], 1)
        self.assertEqual(s1["enqueued_manual"], s2["enqueued_manual"])
        self.assertEqual(s2["claimed"], 0)

        listed = cloud_scheduler.list_scheduled_jobs()
        self.assertEqual(len(listed["jobs"]), 1, "Duplicate workflow run must NOT create duplicate jobs")
        saved = listed["jobs"][0]
        self.assertEqual(saved["status"], "pending_review")
        self.assertEqual(saved["idempotency_key"], "manual:gha:999001")
        self.assertFalse(saved["auto_publish"])
        self.assertEqual(saved["youtube_video_id"], "")
        self.assertEqual(saved["review_video_storage_key"], "renders/proj_manual_1.mp4")

    def test_manual_generate_does_not_claim_unrelated_due_jobs(self) -> None:
        # Create an unrelated due job that should NOT be touched by manual --generate-now
        other = cloud_scheduler.create_scheduled_job(
            job_type="daily_short",
            scheduled_for_iso="2026-01-01T00:00:00Z",
            title="Unrelated Due Job",
            idempotency_key="daily_short:2026-01-01",
            auto_publish=False,
        )
        self._seed_project("proj_manual_only", title="Manual Only")

        async def fake_cycle(**kwargs):
            return {"project_id": "proj_manual_only", "status": "completed"}

        with mock.patch("backend.services.pipeline_runner.run_full_autonomous_cycle", side_effect=fake_cycle), \
             mock.patch("backend.services.cloud_image_packs.sync_cloud_image_packs_to_sqlite", return_value={"ok": True}), \
             mock.patch.object(cloud_worker, "upload_render_for_cloud_worker", return_value="renders/proj_manual_only.mp4"), \
             mock.patch.object(cloud_worker, "upload_thumbnail_for_cloud_worker", return_value=""):
            summary = asyncio.run(
                cloud_worker.process_due_jobs(
                    worker_id="gha-manual-isolated",
                    max_jobs=1,
                    generate_now=True,
                    idempotency_key="manual:gha:999002",
                )
            )

        self.assertEqual(summary["claimed"], 1)
        other_after = cloud_scheduler.get_job(other["id"])
        assert other_after is not None
        self.assertEqual(other_after["status"], "scheduled", "Unrelated job must stay untouched")
        manual_after = cloud_scheduler.get_job(summary["enqueued_manual"])
        assert manual_after is not None
        self.assertEqual(manual_after["status"], "pending_review")


if __name__ == "__main__":
    unittest.main()
