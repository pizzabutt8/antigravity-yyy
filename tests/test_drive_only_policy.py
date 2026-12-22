"""Tests for Drive-only cloud background policy, deferred shuffle-bag commit & failure handling."""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backend.config as cfg
import backend.db as db_mod
import backend.services.gameplay_rotation as rot
import backend.services.video_editor as ve


class DriveOnlyPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.orig_db = db_mod.DB_PATH
        db_mod.DB_PATH = self.root / "test_drive.db"
        db_mod.init_db()
        self._env = patch.dict(os.environ, {"SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""}, clear=False)
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        db_mod.DB_PATH = self.orig_db
        self._tmp.cleanup()

    def _insert_gp(self, gid: str, title: str, *, source_type: str, drive_id: str = "", file_path: str = "", is_active: int = 1) -> None:
        with db_mod.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO gameplay_assets
                (id, title, file_path, source_type, drive_file_id, file_size_bytes, duration_sec, width, height, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1048576, 30.0, 1080, 1920, ?, ?)
                """,
                (gid, title, file_path or f"gdrive:{drive_id}", source_type, drive_id, is_active, db_mod.utc_now()),
            )

    def test_drive_only_excludes_local_and_inactive(self) -> None:
        self._insert_gp("gp_local_1", "Old Local 85432", source_type="upload", file_path=str(self.root / "old1.mp4"), is_active=1)
        self._insert_gp("gp_local_2", "Old Local 86128", source_type="upload", file_path=str(self.root / "old2.mp4"), is_active=1)
        self._insert_gp("gp_drive_off", "Deactivated Drive", source_type="google_drive", drive_id="drv_off", is_active=0)
        self._insert_gp("gp_drive_1", "Drive Parkour 1", source_type="google_drive", drive_id="drv_1", is_active=1)
        self._insert_gp("gp_drive_2", "Drive Parkour 2", source_type="google_drive", drive_id="drv_2", is_active=1)
        self._insert_gp("gp_drive_3", "Drive Parkour 3", source_type="google_drive", drive_id="drv_3", is_active=1)

        cands = rot.list_candidate_gameplay_assets(source_policy="google_drive")
        drive_ids = {c["drive_file_id"] for c in cands}
        self.assertEqual(drive_ids, {"drv_1", "drv_2", "drv_3"})

        # Full cycle must pick ONLY Drive videos with zero repeats
        picked = []
        for _ in range(3):
            asset, meta = rot.select_next_gameplay_asset(source_policy="google_drive")
            self.assertEqual(asset["source_type"], "google_drive")
            self.assertEqual(meta["cycle_number"], 1)
            picked.append(asset["drive_file_id"])
        self.assertEqual(set(picked), {"drv_1", "drv_2", "drv_3"})

        # Next cycle starts at 2 and must NOT immediately repeat the last Drive ID
        a4, m4 = rot.select_next_gameplay_asset(source_policy="google_drive")
        self.assertEqual(m4["cycle_number"], 2)
        self.assertNotEqual(a4["drive_file_id"], picked[-1])

    def test_rename_preserves_rotation_identity(self) -> None:
        self._insert_gp("gp_d1", "Original Name 1", source_type="google_drive", drive_id="drv_A", is_active=1)
        self._insert_gp("gp_d2", "Original Name 2", source_type="google_drive", drive_id="drv_B", is_active=1)

        a1, _ = rot.select_next_gameplay_asset(source_policy="google_drive")
        # Rename both in DB (same drive_file_id)
        with db_mod.get_conn() as conn:
            conn.execute("UPDATE gameplay_assets SET title = 'Renamed Clip' WHERE source_type='google_drive'")
        a2, m2 = rot.select_next_gameplay_asset(source_policy="google_drive")
        self.assertNotEqual(a1["drive_file_id"], a2["drive_file_id"])
        self.assertEqual(m2["cycle_number"], 1)
        self.assertEqual(m2["remaining_in_cycle"], 0)

    def test_peek_does_not_commit_until_download_succeeds(self) -> None:
        self._insert_gp("gp_d1", "Bad Clip", source_type="google_drive", drive_id="drv_bad", is_active=1)
        self._insert_gp("gp_d2", "Good Clip", source_type="google_drive", drive_id="drv_good", is_active=1)

        ordered, meta = rot.peek_rotation_candidates(source_policy="google_drive")
        self.assertEqual(len(ordered), 2)
        self.assertEqual(meta["used_ids"], [])

        # Commit only the second clip (simulating first failed download)
        good_clip = next(c for c in ordered if c["drive_file_id"] == "drv_good")
        cmeta = rot.commit_gameplay_used(good_clip, source_policy="google_drive")
        self.assertEqual(cmeta["selected_key"], "drv_good")
        self.assertEqual(cmeta["remaining_in_cycle"], 1)

    def test_single_drive_video_works_across_cycles(self) -> None:
        self._insert_gp("gp_only", "Solo Drive", source_type="google_drive", drive_id="drv_solo", is_active=1)
        a1, m1 = rot.select_next_gameplay_asset(source_policy="google_drive")
        a2, m2 = rot.select_next_gameplay_asset(source_policy="google_drive")
        self.assertEqual(a1["drive_file_id"], "drv_solo")
        self.assertEqual(a2["drive_file_id"], "drv_solo")
        self.assertEqual(m2["cycle_number"], m1["cycle_number"] + 1)

    def test_empty_drive_pool_fails_without_local_fallback(self) -> None:
        # Local clip exists, ZERO Drive clips exist -> MUST raise DRIVE-ONLY POLICY error!
        local_mp4 = self.root / "local.mp4"
        local_mp4.write_bytes(b"0" * 8192)
        self._insert_gp("gp_local", "Local Only", source_type="upload", file_path=str(local_mp4), is_active=1)
        audio = self.root / "a.wav"
        audio.write_bytes(b"RIFF" + b"0" * 100)

        with patch.object(ve, "TEMP_DIR", self.root / "temp"), patch.object(ve, "RENDERS_DIR", self.root / "renders"):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    ve.compose_parkour_short(
                        "proj_fail_empty",
                        audio,
                        5.0,
                        [],
                        background_source="google_drive",
                    )
                )
        self.assertIn("DRIVE-ONLY POLICY", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
