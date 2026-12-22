"""Parkour Background Gameplay Manager & FFmpeg 9:16 Video Compositor."""
from __future__ import annotations

import asyncio
import json
import math
import os
import random
import struct
import subprocess
import uuid
import wave
from pathlib import Path
from typing import Any

from backend.config import (
    FFMPEG_BIN,
    FFPROBE_BIN,
    GAMEPLAY_DIR,
    PYTHON_BIN,
    RENDERS_DIR,
    SUPPORTED_VIDEO_EXTS,
    TEMP_DIR,
    THUMB_CACHE_DIR,
)
from backend.db import get_conn, log_activity, utc_now


def probe_video(video_path: Path) -> dict[str, Any]:
    cmd = [
        FFPROBE_BIN,
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
        "-of", "json",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    data = json.loads(res.stdout or "{}")
    stream = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    fps_str = str(stream.get("r_frame_rate", "30/1"))
    try:
        num, den = fps_str.split("/")
        fps = round(float(num) / max(1.0, float(den)), 2)
    except Exception:
        fps = 30.0
    return {
        "width": int(stream.get("width") or 0),
        "height": int(stream.get("height") or 0),
        "fps": fps,
        "duration_sec": float(fmt.get("duration") or 0.0),
    }


def register_gameplay_video(video_path: Path, title: str = "", source_type: str = "upload") -> dict[str, Any]:
    """Probe and register a parkour background gameplay video and generate its preview thumbnail."""
    if not video_path.exists() or video_path.suffix.lower() not in SUPPORTED_VIDEO_EXTS:
        raise ValueError(f"Unsupported or missing video file: {video_path}")
    info = probe_video(video_path)
    gid = "gp_" + uuid.uuid4().hex[:10]
    thumb = THUMB_CACHE_DIR / f"{gid}.jpg"
    seek = min(3.0, max(0.2, info["duration_sec"] * 0.15))
    try:
        subprocess.run(
            [FFMPEG_BIN, "-y", "-ss", str(seek), "-i", str(video_path), "-vframes", "1", "-vf", "scale=360:-1", str(thumb)],
            capture_output=True,
            timeout=45,
        )
    except Exception:
        pass
    now = utc_now()
    with get_conn() as conn:
        # All uploaded gameplay videos remain active so the persistent rotation cycle uses every clip!
        conn.execute(
            """
            INSERT OR REPLACE INTO gameplay_assets
            (id, title, file_path, source_type, file_size_bytes, duration_sec, width, height, fps, thumb_path, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                gid,
                title or video_path.stem,
                str(video_path),
                source_type,
                video_path.stat().st_size,
                info["duration_sec"],
                info["width"],
                info["height"],
                info["fps"],
                str(thumb) if thumb.exists() else "",
                now,
            ),
        )
        row = conn.execute("SELECT * FROM gameplay_assets WHERE id = ?", (gid,)).fetchone()
    log_activity("System", f"Added parkour gameplay video '{title or video_path.name}' ({info['duration_sec']:.1f}s)")
    from backend.services.supabase_backup import trigger_async_backup
    trigger_async_backup()
    return dict(row)


def scan_gameplay_folder(folder_path: str) -> list[dict[str, Any]]:
    root = Path(folder_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Folder not found: {folder_path}")
    added = []
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in SUPPORTED_VIDEO_EXTS:
            with get_conn() as conn:
                exists = conn.execute("SELECT id FROM gameplay_assets WHERE file_path = ?", (str(p),)).fetchone()
            if not exists:
                added.append(register_gameplay_video(p, title=p.stem, source_type="folder"))
    return added


def list_gameplay_assets() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM gameplay_assets ORDER BY created_at DESC").fetchall()
        return [
            dict(r)
            for r in rows
            if r["source_type"] != "google_drive" and r["file_path"]
        ]


def _generate_pop_sfx(out_wav: Path) -> None:
    """Synthesize a crisp, subtle UI/card-swap pop sound effect using stdlib wave."""
    if out_wav.exists():
        return
    sr = 44100
    dur = 0.065
    n_samples = int(sr * dur)
    with wave.open(str(out_wav), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n_samples):
            t = i / sr
            freq = 420.0 + (1.0 - t / dur) * 340.0
            env = math.exp(-t * 48.0) * (1.0 - t / dur)
            sample = int(max(-1.0, min(1.0, math.sin(2.0 * math.pi * freq * t) * env * 0.28)) * 32767)
            frames.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(frames))


def _ensure_demo_parkour_fallback() -> Path:
    """Create a procedural colorful vertical fallback ONLY if no gameplay clip uploaded yet."""
    demo_path = GAMEPLAY_DIR / "_starter_parkour_loop.mp4"
    if demo_path.exists() and demo_path.stat().st_size > 1024:
        return demo_path
    demo_path.unlink(missing_ok=True)
    # Lightweight 360x640@15fps 6s loop (compose_parkour_short scales & -stream_loop -1 loops it)
    # so Render Free tier (0.1 vCPU) generates it in ~1-2s instead of timing out on 1080x1920 + boxblur.
    subprocess.run(
        [
            FFMPEG_BIN, "-y",
            "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=15:duration=6",
            "-vf", "eq=saturation=1.35:contrast=1.08",
            "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-crf", "28", "-pix_fmt", "yuv420p",
            str(demo_path),
        ],
        capture_output=True,
        check=True,
        timeout=120,
    )
    return demo_path


def _pick_gameplay_asset(
    *,
    include_google_drive: bool = False,
    exclude_ids: set[str] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    from backend.services.gameplay_rotation import select_next_gameplay_asset
    return select_next_gameplay_asset(
        include_google_drive=include_google_drive,
        exclude_ids=exclude_ids,
    )


async def compose_parkour_short(
    project_id: str,
    audio_path: Path,
    total_duration: float,
    matched_beats: list[dict[str, Any]],
    worker_name: str = "Mika",
    on_progress: Any = None,
    background_source: str = "auto",
) -> dict[str, Any]:
    """Compose 1080x1920 9:16 MP4 combining parkour gameplay, timed image overlays, Hindi captions & emojis."""
    work_dir = TEMP_DIR / project_id
    work_dir.mkdir(parents=True, exist_ok=True)

    low_mem = os.getenv("LOW_MEMORY_MODE") == "1"
    out_w, out_h = (540, 960) if low_mem else (1080, 1920)
    target_fps = 24 if low_mem else 30

    # Resolve explicit background source policy: cloud mode ALWAYS enforces google_drive exclusively!
    policy = (background_source or "auto").strip().lower()
    if policy == "auto":
        env_policy = os.getenv("BACKGROUND_SOURCE", "").strip().lower()
        if env_policy in ("google_drive", "local"):
            policy = env_policy
        elif os.getenv("GITHUB_ACTIONS") == "true":
            policy = "google_drive"
        else:
            policy = "local"

    from backend.services.gameplay_rotation import (
        commit_gameplay_used,
        peek_rotation_candidates,
        verify_video_file,
    )
    from backend.services.media_verifier import download_verified_image_from_supabase, resolve_local_media_path

    gp_path: Path | None = None
    gp_dur = 0.0
    gameplay_id = ""
    gameplay_drive_file_id = ""
    gameplay_title = ""
    gameplay_file_size = 0
    background_selected_at = ""
    background_download_verified = False
    background_render_verified = False
    rotation_meta: dict[str, Any] = {}
    cleanup_temp_gp = False
    tried_ids: set[str] = set()
    drive_errors: list[str] = []

    ordered_candidates, peek_meta = peek_rotation_candidates(
        source_policy=policy,
        include_google_drive=(policy == "google_drive"),
        exclude_ids=tried_ids,
    )
    print(
        f"[Mika] Background source policy='{policy}': {len(ordered_candidates)} eligible active video(s) "
        f"(cycle={peek_meta.get('cycle_number')}, backend={peek_meta.get('backend')}).",
        flush=True,
    )

    if policy == "google_drive" and not ordered_candidates:
        raise RuntimeError(
            "DRIVE-ONLY POLICY: No active videos found in Google Drive folder 'Lapemint_Background_Library'. "
            "Upload and activate at least one gameplay video in Parkour Library. Refusing to use any local/default fallback."
        )

    # Try candidates in shuffle-bag order; commit USED state ONLY after download & FFprobe succeed!
    for gp in ordered_candidates[:10]:
        cand_id = str(gp["id"])
        cand_drive_id = str(gp.get("drive_file_id") or "").strip()
        cand_title = str(gp.get("title") or cand_id)
        tried_ids.add(cand_id)
        if cand_drive_id:
            tried_ids.add(cand_drive_id)

        if policy == "google_drive":
            if gp.get("source_type") != "google_drive" or not cand_drive_id:
                drive_errors.append(f"{cand_title}: not a valid google_drive record")
                continue
            try:
                from backend.services.google_drive import download_gameplay_video_verified
                dl_res = await asyncio.to_thread(
                    download_gameplay_video_verified, gp, run_id=project_id, max_retries=2
                )
                gp_path = Path(dl_res["path"])
                gp_dur = float(dl_res["duration_sec"])
                gameplay_id = cand_id
                gameplay_drive_file_id = cand_drive_id
                gameplay_title = cand_title
                gameplay_file_size = int(dl_res["file_size_bytes"])
                background_download_verified = True
                background_selected_at = utc_now()
                cleanup_temp_gp = True
                rotation_meta = commit_gameplay_used(gp, source_policy="google_drive", include_google_drive=True)
                print(
                    f"[Mika] [DRIVE-ONLY] VERIFIED background selected: '{gameplay_title}' "
                    f"(drive_file_id={gameplay_drive_file_id}, size={gameplay_file_size} bytes, dur={gp_dur:.2f}s)",
                    flush=True,
                )
                break
            except Exception as exc:
                err_s = f"{cand_title} ({cand_drive_id}): {exc}"
                drive_errors.append(err_s)
                print(f"[Mika] [DRIVE-ONLY] Candidate failed, trying next Drive video: {err_s}", flush=True)
                log_activity(worker_name, f"Skipped failed Drive video '{cand_title}': {exc}", level="warn")
                continue
        else:
            cand = resolve_local_media_path(gp["file_path"], kind="gameplay")
            if not cand.exists():
                from backend.services.supabase_backup import ensure_local_file_from_supabase
                await asyncio.to_thread(ensure_local_file_from_supabase, cand)
            ok_v, probed_dur, v_err = await asyncio.to_thread(verify_video_file, cand)
            if ok_v:
                gp_path = cand
                gp_dur = probed_dur or float(gp.get("duration_sec") or 0.0)
                gameplay_id = cand_id
                gameplay_drive_file_id = cand_drive_id
                gameplay_title = cand_title
                gameplay_file_size = int(cand.stat().st_size)
                background_download_verified = True
                background_selected_at = utc_now()
                rotation_meta = commit_gameplay_used(gp, source_policy=policy, include_google_drive=False)
                break
            print(f"[Mika] Skipping invalid/corrupt gameplay {cand_id} ({v_err})", flush=True)
            log_activity(worker_name, f"Skipped invalid gameplay '{cand_title}' ({v_err})", level="warn")

    if gp_path is None:
        if policy == "google_drive":
            raise RuntimeError(
                "DRIVE-ONLY POLICY: All active Google Drive parkour videos failed download/FFprobe validation "
                f"({'; '.join(drive_errors[:4])}). Refusing to use any local/default fallback."
            )
        gp_path = await asyncio.to_thread(_ensure_demo_parkour_fallback)
        gp_dur = 6.0
        gameplay_id = "starter_demo"
        gameplay_title = gp_path.name
        gameplay_file_size = int(gp_path.stat().st_size) if gp_path.exists() else 0
        background_selected_at = utc_now()
        log_activity(worker_name, "No valid local gameplay available — using temporary starter loop", level="warn")

    # Verify & download EVERY selected image (both main card + main character cutout) before rendering
    all_img_paths: set[str] = set()
    for b in matched_beats:
        if b.get("image_path"):
            all_img_paths.add(str(b["image_path"]))
        if b.get("character_image_path"):
            all_img_paths.add(str(b["character_image_path"]))

    loaded_ok = 0
    failed_imgs: list[str] = []
    for mp in sorted(all_img_paths):
        resolved_mp = resolve_local_media_path(mp, kind="image")
        res = await asyncio.to_thread(download_verified_image_from_supabase, resolved_mp)
        if res.get("ok"):
            loaded_ok += 1
            if str(resolved_mp) != mp:
                for b in matched_beats:
                    if b.get("image_path") == mp:
                        b["image_path"] = str(resolved_mp)
                    if b.get("character_image_path") == mp:
                        b["character_image_path"] = str(resolved_mp)
        else:
            failed_imgs.append(f"{Path(mp).name} ({res.get('error')})")
    print(f"[Mika] Image verification: {loaded_ok}/{len(all_img_paths)} valid images ready for render.", flush=True)
    if failed_imgs:
        print(f"[Mika] Failed image downloads: {failed_imgs}", flush=True)
        # Clear broken paths so caption_renderer never crashes or draws corrupted assets
        bad_names = {x.split(" (", 1)[0] for x in failed_imgs}
        for b in matched_beats:
            if b.get("image_path") and Path(str(b["image_path"])).name in bad_names:
                b["image_path"] = ""
            if b.get("character_image_path") and Path(str(b["character_image_path"])).name in bad_names:
                b["character_image_path"] = ""

    # Persist validated visual_plan.json alongside render artifacts
    visual_plan_path = work_dir / "visual_plan.json"
    visual_plan = {
        "project_id": project_id,
        "background_video": {"id": gameplay_id, "title": gameplay_title, "path": str(gp_path), "rotation": rotation_meta},
        "images_verified": loaded_ok,
        "images_failed": failed_imgs,
        "scenes": [
            {
                "beat_index": idx,
                "narration": str(b.get("spoken_text_roman") or b.get("spoken_text") or b.get("caption_text") or ""),
                "start_sec": float(b.get("start_sec") or 0.0),
                "end_sec": float(b.get("end_sec") or 0.0),
                "selected_category": b.get("selected_category") or b.get("asset_role"),
                "script_or_meme_image": Path(str(b["image_path"])).name if b.get("image_path") else None,
                "main_character_image": Path(str(b["character_image_path"])).name if b.get("character_image_path") else None,
                "relevance_score": b.get("relevance_score", 0.0),
                "reason": b.get("selection_reason", ""),
            }
            for idx, b in enumerate(matched_beats)
        ],
    }
    visual_plan_path.write_text(json.dumps(visual_plan, ensure_ascii=False, indent=2), encoding="utf-8")

    if on_progress:
        await on_progress(15, "Rendering Hindi captions, emojis & image cards...")

    # 1. Render all transparent PNG overlay frames via standalone Qt subprocess (at target out_w x out_h)
    manifest = []
    for idx, b in enumerate(matched_beats):
        out_png = work_dir / f"beat_{idx:03d}.png"
        manifest.append({"beat": b, "out_png": str(out_png)})
    manifest_file = work_dir / "manifest.json"
    manifest_file.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    renderer_script = Path(__file__).resolve().parent / "caption_renderer.py"
    print(f"[Mika] Rendering {len(manifest)} beat PNGs at {out_w}x{out_h}...", flush=True)
    proc = await asyncio.to_thread(
        subprocess.run,
        [PYTHON_BIN, str(renderer_script), str(manifest_file), str(out_w), str(out_h)],
        capture_output=True,
        text=True,
        timeout=300 if low_mem else 120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Overlay renderer failed: {proc.stderr[:400]}")

    if on_progress:
        await on_progress(45, "Compositing parkour background & timed image overlays with FFmpeg...")

    # 2. Build FFmpeg concat overlay stream + fast-seek parkour background (low RAM/CPU for Render Free tier)
    out_mp4 = work_dir / f"{project_id}_base.mp4"
    out_thumb = RENDERS_DIR / f"{project_id}_thumb.jpg"

    start_offset = 0.0
    if gp_dur > total_duration + 2.0:
        start_offset = round(random.uniform(0.0, gp_dur - total_duration - 1.0), 2)

    # Write ffconcat manifest so FFmpeg composites ALL beats with a SINGLE overlay filter
    concat_file = work_dir / "overlays.ffconcat"
    concat_lines = ["ffconcat version 1.0"]
    for idx, b in enumerate(matched_beats):
        st = float(b.get("start_sec", 0.0))
        next_st = float(matched_beats[idx + 1].get("start_sec", total_duration)) if idx + 1 < len(matched_beats) else total_duration
        dur = max(0.05, next_st - st)
        png_path = Path(manifest[idx]["out_png"]).resolve().as_posix()
        concat_lines.append(f"file '{png_path}'")
        concat_lines.append(f"duration {dur:.3f}")
    if manifest:
        last_png = Path(manifest[-1]["out_png"]).resolve().as_posix()
        concat_lines.append(f"file '{last_png}'")
    concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    import gc
    from backend.services.supabase_backup import set_backup_paused

    gc.collect()
    set_backup_paused(True)
    bg_clip = work_dir / f"{project_id}_bg.mp4"
    try:
        # On Render Free tier (512 MB RAM), pre-scale/trim the raw parkour input in an isolated pass
        # so 1080p/4K H.264 decoder buffers are freed before loading the PNG overlay sequence.
        use_precut_bg = False
        if low_mem:
            pre_cmd = [FFMPEG_BIN, "-y", "-nostats", "-loglevel", "error", "-threads", "1"]
            if gp_dur > 0 and gp_dur < total_duration + 0.5:
                pre_cmd.extend(["-stream_loop", "-1"])
            elif start_offset > 0:
                pre_cmd.extend(["-ss", f"{start_offset:.2f}"])
            pre_cmd.extend([
                "-i", str(gp_path),
                "-t", f"{total_duration:.3f}",
                "-vf", f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},setsar=1,fps={target_fps}",
                "-filter_threads", "1",
                "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1",
                "-x264-params", "rc-lookahead=2:ref=1:bframes=0",
                "-crf", "24", "-pix_fmt", "yuv420p",
                str(bg_clip),
            ])
            print(f"[Mika] Step 1/2: Pre-scaling parkour clip ({out_w}x{out_h}@{target_fps}fps, gp={Path(gp_path).name})...", flush=True)
            pre_proc = await asyncio.to_thread(
                subprocess.run, pre_cmd, capture_output=True, text=True, timeout=300
            )
            if pre_proc.returncode == 0 and bg_clip.exists() and bg_clip.stat().st_size > 10_000:
                use_precut_bg = True
            else:
                bg_clip.unlink(missing_ok=True)
                print(f"[Mika] Pre-scale fallback to single-pass: {pre_proc.stderr[-200:]}", flush=True)
            gc.collect()

        cmd = [FFMPEG_BIN, "-y"]
        if low_mem:
            cmd.extend(["-nostats", "-loglevel", "error", "-filter_threads", "1", "-filter_complex_threads", "1", "-threads", "1"])

        if use_precut_bg:
            cmd.extend(["-i", str(bg_clip)])
        else:
            if gp_dur > 0 and gp_dur < total_duration + 0.5:
                cmd.extend(["-stream_loop", "-1"])
            elif start_offset > 0:
                cmd.extend(["-ss", f"{start_offset:.2f}"])
            cmd.extend(["-i", str(gp_path)])

        if low_mem:
            cmd.extend(["-threads", "1"])
        cmd.extend(["-i", str(audio_path)])  # input 1 = voiceover audio

        if low_mem:
            cmd.extend(["-threads", "1"])
        cmd.extend(["-f", "concat", "-safe", "0", "-i", str(concat_file)])  # input 2 = timed beat overlays

        if low_mem and use_precut_bg:
            filter_graph = (
                f"[0:v]setpts=PTS-STARTPTS[bg];"
                f"[2:v]fps={target_fps},format=rgba[ov];"
                f"[bg][ov]overlay=0:0:shortest=1:format=yuv420[vfinal];"
                f"[1:a]volume=1.12[aout]"
            )
        else:
            filter_graph = (
                f"[0:v]trim=duration={total_duration:.3f},setpts=PTS-STARTPTS,"
                f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},setsar=1,fps={target_fps},"
                f"eq=brightness=-0.03:contrast=1.05:saturation=1.10[bg];"
                f"[2:v]fps={target_fps},format=rgba[ov];"
                f"[bg][ov]overlay=0:0:shortest=1{'' if low_mem else ',vignette=angle=PI/7,fade=t=in:st=0:d=0.12'}[vfinal];"
                f"[1:a]volume=1.12[aout]"
            )

        cmd.extend([
            "-filter_complex", filter_graph,
            "-map", "[vfinal]",
            "-map", "[aout]",
            "-t", f"{total_duration:.3f}",
            "-c:v", "libx264",
            "-preset", "ultrafast" if low_mem else "superfast",
            "-threads", "1" if low_mem else "0",
            "-x264-params", "rc-lookahead=4:ref=1:bframes=0" if low_mem else "ref=2",
            "-maxrate", "1800k" if low_mem else "2500k",
            "-bufsize", "1200k" if low_mem else "2500k",
            "-g", "24",
            "-crf", "24" if low_mem else "20",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k" if low_mem else "192k",
            "-movflags", "+faststart",
            str(out_mp4),
        ])

        print(
            f"[Mika] Step 2/2: Compositing overlays ({out_w}x{out_h}@{target_fps}fps, "
            f"source={policy}, bg='{gameplay_title}', drive_id='{gameplay_drive_file_id}', "
            f"input='{Path(gp_path).name}', precut={use_precut_bg})...",
            flush=True,
        )
        ff_proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=480 if low_mem else 240
        )
        if ff_proc.returncode != 0 or not out_mp4.exists():
            raise RuntimeError(f"FFmpeg render failed: {ff_proc.stderr[-500:]}")

        # Verify rendered output MP4 via FFprobe (dimensions, codec, playable duration)
        ok_out, out_dur, out_err = await asyncio.to_thread(verify_video_file, out_mp4)
        if not ok_out:
            raise RuntimeError(f"Rendered MP4 failed FFprobe verification: {out_err}")
        background_render_verified = True
        print(
            f"[Mika] Render VERIFIED: source={policy}, bg='{gameplay_title}', "
            f"drive_id='{gameplay_drive_file_id}', out_dur={out_dur:.2f}s, out_size={out_mp4.stat().st_size} bytes.",
            flush=True,
        )
    finally:
        bg_clip.unlink(missing_ok=True)
        if cleanup_temp_gp and gp_path is not None:
            gp_path.unlink(missing_ok=True)
        set_backup_paused(False)

    if on_progress:
        await on_progress(90, "Generating Gallery preview thumbnail...")

    # 3. Extract thumbnail at ~1.5s
    thumb_t = min(1.5, max(0.1, total_duration * 0.25))
    await asyncio.to_thread(
        subprocess.run,
        [FFMPEG_BIN, "-y", "-ss", str(thumb_t), "-i", str(out_mp4), "-vframes", "1", "-vf", "scale=450:-1", str(out_thumb)],
        capture_output=True,
        timeout=20,
    )

    bg_meta = {
        "background_source": policy,
        "background_drive_file_id": gameplay_drive_file_id,
        "background_filename": gameplay_title,
        "background_file_size": gameplay_file_size,
        "background_selected_at": background_selected_at,
        "background_download_verified": background_download_verified,
        "background_render_verified": background_render_verified,
        "gameplay_id": gameplay_id,
        "rotation": rotation_meta,
    }
    try:
        (RENDERS_DIR / f"{project_id}_background.json").write_text(
            json.dumps(bg_meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass

    return {
        "video_path": str(out_mp4),
        "thumb_path": str(out_thumb) if out_thumb.exists() else "",
        "gameplay_id": gameplay_id,
        "gameplay_drive_file_id": gameplay_drive_file_id,
        "gameplay_title": gameplay_title,
        "background_source": policy,
        "background_drive_file_id": gameplay_drive_file_id,
        "background_filename": gameplay_title,
        "background_file_size": gameplay_file_size,
        "background_selected_at": background_selected_at,
        "background_download_verified": background_download_verified,
        "background_render_verified": background_render_verified,
        "duration_sec": total_duration,
    }
