"""Unit tests for Lapemint media pipeline fixes:
1. Persistent background gameplay shuffle-bag rotation & corrupt-clip skipping.
2. Verified image downloading (PIL decode, alpha transparency detection, retry & corrupt-cache cleanup).
3. Strict 3-category semantic visual matching (script_related, main_character, meme) with Hinglish synonyms.
4. Selective meme gating & mandatory consistent main character overlay.
5. Visual plan JSON validation.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

import backend.db as db_mod
from backend.services.gameplay_rotation import select_next_gameplay_asset
from backend.services.media_verifier import download_verified_image_from_supabase, verify_image_file
from backend.services.visual_matcher import (
    MIN_MEME_RELEVANCE,
    MIN_SCRIPT_RELEVANCE,
    match_images_to_beats,
    validate_and_save_visual_plan,
)


def _make_png(path: Path, color: tuple[int, int, int, int] = (20, 180, 120, 255), size: tuple[int, int] = (240, 240)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA", size, color)
    draw = ImageDraw.Draw(im)
    draw.rectangle([size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4], fill=(255, 220, 80, 255))
    im.save(path, format="PNG")
    return path


def _png_bytes(color: tuple[int, int, int, int] = (60, 120, 220, 255)) -> bytes:
    buf = io.BytesIO()
    im = Image.new("RGBA", (180, 180), color)
    im.save(buf, format="PNG")
    return buf.getvalue()


class MediaPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.orig_db_path = db_mod.DB_PATH
        db_mod.DB_PATH = self.root / "test_studio.db"
        db_mod.init_db()
        # Disable live Supabase REST calls inside unit tests
        self._env_patch = patch.dict(os.environ, {"SUPABASE_URL": "", "SUPABASE_SECRET_KEY": ""}, clear=False)
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        db_mod.DB_PATH = self.orig_db_path
        self._tmp.cleanup()

    def _insert_gameplay(self, gid: str, title: str, file_path: str, is_active: int = 0) -> None:
        now = db_mod.utc_now()
        with db_mod.get_conn() as conn:
            conn.execute(
                """
                INSERT INTO gameplay_assets (id, title, file_path, duration_sec, width, height, file_size_bytes, is_active, created_at)
                VALUES (?, ?, ?, 10.0, 1080, 1920, 1048576, ?, ?)
                """,
                (gid, title, file_path, is_active, now),
            )

    def _insert_image_asset(
        self,
        iid: str,
        file_name: str,
        file_path: Path,
        *,
        asset_role: str,
        caption: str,
        keywords: list[str],
        emotions: list[str],
        is_transparent: int = 0,
        pack_id: str = "pack_1",
        pack_status: str = "ready",
    ) -> None:
        now = db_mod.utc_now()
        with db_mod.get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO image_packs (id, name, source_type, folder_path, total_images, analyzed_images, status, created_at, updated_at) VALUES (?, ?, 'upload', ?, 0, 0, ?, ?, ?)",
                (pack_id, pack_id, str(self.root), pack_status, now, now),
            )
            conn.execute(
                """
                INSERT INTO image_assets (
                    id, pack_id, file_path, file_name, file_hash, thumb_path, caption, emotions_json,
                    keywords_json, energy, asset_role, is_transparent, analyzed, analysis_source,
                    usage_count, last_used_at, created_at
                ) VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, 'high', ?, ?, 1, 'vision_ai', 0, '', ?)
                """,
                (
                    iid,
                    pack_id,
                    str(file_path),
                    file_name,
                    f"hash_{iid}",
                    caption,
                    json.dumps(emotions),
                    json.dumps(keywords),
                    asset_role,
                    is_transparent,
                    now,
                ),
            )

    def test_gameplay_rotation_no_repeats_and_new_cycle(self) -> None:
        self._insert_gameplay("gp_1", "Parkour Emerald", str(self.root / "e.mp4"), is_active=1)
        self._insert_gameplay("gp_2", "Parkour Crimson", str(self.root / "c.mp4"), is_active=1)
        self._insert_gameplay("gp_3", "Parkour Cobalt", str(self.root / "b.mp4"), is_active=1)
        self._insert_gameplay("gp_off", "Deactivated Clip", str(self.root / "off.mp4"), is_active=0)

        cycle1 = []
        for _ in range(3):
            asset, meta = select_next_gameplay_asset()
            self.assertIsNotNone(asset)
            self.assertEqual(meta["cycle_number"], 1)
            cycle1.append(asset["id"])

        # All 3 active clips must be selected before repeating; deactivated clip MUST be excluded!
        self.assertEqual(set(cycle1), {"gp_1", "gp_2", "gp_3"})
        self.assertNotIn("gp_off", cycle1)

        # Next selection starts cycle 2 and must NOT immediately repeat last clip from cycle 1
        asset_c2, meta_c2 = select_next_gameplay_asset()
        self.assertIsNotNone(asset_c2)
        self.assertEqual(meta_c2["cycle_number"], 2)
        self.assertNotEqual(asset_c2["id"], cycle1[-1])
        self.assertNotEqual(asset_c2["id"], "gp_off")

    def test_gameplay_rotation_single_clip_and_exclude(self) -> None:
        self._insert_gameplay("gp_only", "Only Clip", str(self.root / "only.mp4"), is_active=1)
        a1, m1 = select_next_gameplay_asset()
        a2, m2 = select_next_gameplay_asset()
        self.assertEqual(a1["id"], "gp_only")
        self.assertEqual(a2["id"], "gp_only")
        self.assertEqual(m2["cycle_number"], m1["cycle_number"] + 1)

        none_asset, _ = select_next_gameplay_asset(exclude_ids={"gp_only"})
        self.assertIsNone(none_asset)

    def test_verify_image_and_transparency(self) -> None:
        opaque = _make_png(self.root / "opaque.png", (10, 120, 200, 255))
        ok, w, h, is_trans, err = verify_image_file(opaque)
        self.assertTrue(ok, err)
        self.assertEqual((w, h), (240, 240))
        self.assertFalse(is_trans)

        transparent = _make_png(self.root / "hero.png", (0, 0, 0, 0))
        ok2, _w2, _h2, is_trans2, err2 = verify_image_file(transparent)
        self.assertTrue(ok2, err2)
        self.assertTrue(is_trans2)

        corrupt = self.root / "corrupt.png"
        corrupt.write_bytes(b"not a valid png" * 10)
        ok3, _, _, _, err3 = verify_image_file(corrupt)
        self.assertFalse(ok3)
        self.assertIn("corrupt_image", err3)

    def test_download_verified_image_retries_and_cleans_corrupt_cache(self) -> None:
        dest = self.root / "image_pack" / "cloud_packs" / "p1" / "castle.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"broken_cache_bytes" * 8)

        valid_bytes = _png_bytes()
        calls = {"n": 0}

        class _FakeStreamCtx:
            def __init__(self, status: int, data: bytes) -> None:
                self.status_code = status
                self.is_error = status >= 400
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def iter_bytes(self, _chunk: int):
                if self._data:
                    yield self._data

        class _FakeClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def stream(self, _method: str, _url: str, headers=None):
                calls["n"] += 1
                if calls["n"] == 1:
                    return _FakeStreamCtx(503, b"")
                return _FakeStreamCtx(200, valid_bytes)

        with patch.dict(os.environ, {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SECRET_KEY": "secret"}), \
             patch("backend.services.media_verifier.httpx.Client", _FakeClient), \
             patch("backend.services.media_verifier.time.sleep", lambda _s: None):
            res = download_verified_image_from_supabase(dest, "image_pack/cloud_packs/p1/castle.png", retries=3)

        self.assertTrue(res["ok"], res)
        self.assertTrue(res["downloaded"])
        self.assertEqual(calls["n"], 2)
        ok, _, _, _, _ = verify_image_file(dest)
        self.assertTrue(ok)

    def test_strict_semantic_matching_and_plan_validation(self) -> None:
        tower = _make_png(self.root / "mysterious_tower.png", (90, 60, 140, 255))
        room = _make_png(self.root / "secret_room.png", (40, 90, 130, 255))
        banana_cat = _make_png(self.root / "random_banana_cat.png", (250, 230, 40, 255))
        hero_shocked = _make_png(self.root / "hero_shocked.png", (0, 0, 0, 0))
        hero_curious = _make_png(self.root / "hero_curious.png", (0, 0, 0, 0))
        meme_bruh = _make_png(self.root / "bruh_funny_meme.png", (220, 60, 60, 255))

        self._insert_image_asset(
            "img_tower", "mysterious_tower.png", tower,
            asset_role="minecraft_scene", caption="A dark mysterious tower at night",
            keywords=["tower", "mystery", "dark", "castle"], emotions=["curious", "scared"],
        )
        self._insert_image_asset(
            "img_room", "secret_room.png", room,
            asset_role="minecraft_scene", caption="Hidden secret underground room",
            keywords=["secret", "room", "chamber", "hidden"], emotions=["shocked", "curious"],
        )
        self._insert_image_asset(
            "img_cat", "random_banana_cat.png", banana_cat,
            asset_role="minecraft_entity", caption="Cute banana cat animal floating",
            keywords=["banana", "cat", "animal", "pet"], emotions=["curious", "cool"],
        )
        self._insert_image_asset(
            "img_hero_s", "hero_shocked.png", hero_shocked,
            asset_role="main_character", caption="Main character shocked reaction cutout",
            keywords=["hero", "character", "shocked"], emotions=["shocked", "scared"], is_transparent=1,
        )
        self._insert_image_asset(
            "img_hero_c", "hero_curious.png", hero_curious,
            asset_role="main_character", caption="Main character curious thinking pose",
            keywords=["hero", "character", "curious"], emotions=["curious", "confused"], is_transparent=1,
        )
        self._insert_image_asset(
            "img_meme", "bruh_funny_meme.png", meme_bruh,
            asset_role="meme_reaction", caption="Funny bruh reaction meme",
            keywords=["bruh", "funny", "lol", "meme"], emotions=["funny", "laughing", "speechless"],
        )

        beats = [
            {"spoken_text_roman": "Ek mysterious tower ke andar ek secret room mila!", "caption_text": "MYSTERIOUS TOWER", "emotion": "curious", "start_sec": 0.0, "end_sec": 2.0},
            {"spoken_text_roman": "Us kamre ka raaz bahut ajeeb tha", "caption_text": "SECRET ROOM", "emotion": "shocked", "start_sec": 2.0, "end_sec": 4.0},
            {"spoken_text_roman": "Aur sab kuch achanak shaant ho gaya", "caption_text": "SHAANT HO GAYA", "emotion": "neutral", "start_sec": 4.0, "end_sec": 6.0},
            {"spoken_text_roman": "Bruh ye kya funny plot twist tha lol", "caption_text": "PLOT TWIST LOL", "emotion": "funny", "start_sec": 6.0, "end_sec": 8.0},
        ]
        plan_path = self.root / "visual_plan.json"
        matched = asyncio.run(
            match_images_to_beats(
                beats,
                use_llm_refine=False,
                plan_output_path=plan_path,
                background_video="gp_1.mp4",
            )
        )

        self.assertEqual(len(matched), 4)
        # Beat 0 matches tower or secret room — NEVER banana cat
        self.assertEqual(matched[0]["selected_category"], "script_related")
        self.assertIn(matched[0]["image_name"], ("mysterious_tower.png", "secret_room.png"))
        self.assertGreaterEqual(matched[0]["relevance_score"], MIN_SCRIPT_RELEVANCE)

        # Beat 1 matches the remaining tower/room image via Hinglish synonyms (kamre -> room, raaz -> secret)
        self.assertEqual(matched[1]["selected_category"], "script_related")
        self.assertNotEqual(matched[1]["image_name"], "random_banana_cat.png")
        self.assertNotEqual(matched[1]["image_name"], matched[0]["image_name"])

        # Beat 2 has NO matching image -> rejects random_banana_cat.png and keeps main_character cleanly
        self.assertEqual(matched[2]["selected_category"], "main_character")
        self.assertEqual(matched[2]["image_path"], "")

        # Beat 3 is a punchline/reaction -> selectively picks meme
        self.assertEqual(matched[3]["selected_category"], "meme")
        self.assertEqual(matched[3]["image_name"], "bruh_funny_meme.png")
        self.assertGreaterEqual(matched[3]["relevance_score"], MIN_MEME_RELEVANCE)

        # Main character must be present consistently on EVERY beat
        for b in matched:
            self.assertTrue(b["character_image_path"], f"Missing main character on beat {b['beat_index']}")
            self.assertTrue(b["character_is_transparent"])

        # Visual plan JSON saved and passes validation
        self.assertTrue(plan_path.exists())
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertTrue(plan["validation"]["ok"], plan["validation"]["issues"])
        self.assertEqual(plan["counts"]["with_main_character_overlay"], 4)
        self.assertGreaterEqual(plan["counts"]["rejected_low_relevance"], 1)

        # Sanity: validate_and_save_visual_plan catches bad threshold
        bad = validate_and_save_visual_plan({"scenes": [{"beat_index": 0, "selected_category": "script_related", "relevance_score": 1.0}]})
        self.assertFalse(bad["validation"]["ok"])

    def test_cross_os_stale_path_repair_and_emotion_only_meme(self) -> None:
        import backend.services.media_verifier as mv_mod

        fake_img_dir = self.root / "runtime_image_pack"
        fake_gp_dir = self.root / "runtime_gameplay"
        fake_img_dir.mkdir(parents=True, exist_ok=True)
        fake_gp_dir.mkdir(parents=True, exist_ok=True)

        char_file = _make_png(fake_img_dir / "characters" / "avatar_pose_01.png", (0, 0, 0, 0))
        meme_file = _make_png(fake_img_dir / "memes" / "img_99.png", (200, 40, 40, 255))
        gp_file = fake_gp_dir / "parkour_01.mp4"
        gp_file.write_bytes(b"0" * 8192)

        # Store STALE Windows and Render absolute paths in SQLite (exactly like live studio.db!)
        self._insert_image_asset(
            "img_stale_char", "avatar_pose_01.png",
            Path(r"C:\Users\old_pc\lapemint\data\image_pack\characters\avatar_pose_01.png"),
            asset_role="other",  # Also verify 'other' inside /characters/ is rescued!
            caption="Asset image", keywords=["asset"], emotions=["shocked"], is_transparent=1,
        )
        self._insert_image_asset(
            "img_stale_meme", "img_99.png",
            Path("/opt/render/project/src/data/image_pack/memes/img_99.png"),
            asset_role="other",  # Also verify 'other' inside /memes/ is rescued!
            caption="Reaction asset", keywords=["img"], emotions=["shocked"], is_transparent=0,
        )
        self._insert_gameplay("gp_stale", "Render Clip", "/opt/render/project/src/data/gameplay/parkour_01.mp4", is_active=1)

        with patch.object(mv_mod, "IMAGE_PACK_DIR", fake_img_dir), \
             patch.object(mv_mod, "GAMEPLAY_DIR", fake_gp_dir):
            rep = mv_mod.repair_stale_media_paths_in_sqlite()
            self.assertEqual(rep["images_ok"], 2)
            self.assertEqual(rep["images_remapped"], 2)
            self.assertEqual(rep["gameplay_ok"], 1)
            self.assertEqual(rep["gameplay_remapped"], 1)

            beats = [
                {"spoken_text_roman": "Shuru mein ek normal intro tha", "caption_text": "INTRO", "emotion": "curious", "start_sec": 0.0, "end_sec": 1.5},
                {"spoken_text_roman": "Aur bhai mera dimag ghoom gaya!", "caption_text": "OH NO!", "emotion": "shocked", "start_sec": 1.5, "end_sec": 3.0},
            ]
            matched = asyncio.run(match_images_to_beats(beats, use_llm_refine=False))
            # Rescued main character must appear on EVERY beat
            for b in matched:
                self.assertEqual(b["character_image_path"], str(char_file))
            # Emotion-only meme (no filename keywords) must now pass MIN_MEME_RELEVANCE on the shocked beat!
            self.assertEqual(matched[1]["selected_category"], "meme")
            self.assertEqual(matched[1]["image_path"], str(meme_file))
            self.assertGreaterEqual(matched[1]["relevance_score"], MIN_MEME_RELEVANCE)


if __name__ == "__main__":
    unittest.main()
