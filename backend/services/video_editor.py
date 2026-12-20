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
        inactive_count = conn.execute(
            "SELECT COUNT(*) FROM gameplay_assets WHERE is_active=0"
        ).fetchone()[0]
        conn.execute(
            """
            INSERT OR REPLACE INTO gameplay_assets
            (id, title, file_path, source_type, file_size_bytes, duration_sec, width, height, fps, thumb_path, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                0 if inactive_count else 1,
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


def _pick_gameplay_asset() -> dict[str, Any] | None:
    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM gameplay_assets WHERE is_active = 1").fetchall()
            if r["source_type"] != "google_drive" and r["file_path"]
        ]
    if not rows:
        return None
    # Prefer already-downloaded gameplay files, otherwise fall back to any restored DB entry (fetched on-demand)
    local_ready = [r for r in rows if Path(r["file_path"]).exists()]
    return random.choice(local_ready or rows)


async def compose_parkour_short(
    project_id: str,
    audio_path: Path,
    total_duration: float,
    matched_beats: list[dict[str, Any]],
    worker_name: str = "Mika",
    on_progress: Any = None,
) -> dict[str, Any]:
    """Compose 1080x1920 9:16 MP4 combining parkour gameplay, timed image overlays, Hindi captions & emojis."""
    work_dir = TEMP_DIR / project_id
    work_dir.mkdir(parents=True, exist_ok=True)

    is_render = bool(os.getenv("RENDER") or os.getenv("PUBLIC_BASE_URL"))
    out_w, out_h = (540, 960) if is_render else (1080, 1920)
    target_fps = 24 if is_render else 30

    gp = _pick_gameplay_asset()
    gp_path: Path | None = None
    cleanup_temp_gp = False
    if gp:
        cand = Path(gp["file_path"])
        if not cand.exists():
            from backend.services.supabase_backup import ensure_local_file_from_supabase
            await asyncio.to_thread(ensure_local_file_from_supabase, cand)
        if cand.exists():
            gp_path = cand
            gp_dur = float(gp.get("duration_sec") or 0.0)
            gameplay_id = gp["id"]
    if gp_path is None and os.getenv("GITHUB_ACTIONS") == "true":
        # On high-memory GitHub Actions runners (16 GB RAM, 14 GB SSD), optionally pull 1 clip from Drive
        try:
            with get_conn() as conn:
                d_row = conn.execute(
                    "SELECT * FROM gameplay_assets WHERE source_type = 'google_drive' AND is_active = 1 LIMIT 1"
                ).fetchone()
            if d_row:
                from backend.services.google_drive import download_gameplay_video
                gp_asset = dict(d_row)
                dl_path = await asyncio.to_thread(download_gameplay_video, gp_asset)
                if dl_path and dl_path.exists():
                    gp_path = dl_path
                    gp_dur = float(gp_asset.get("duration_sec") or 0.0)
                    gameplay_id = gp_asset["id"]
                    cleanup_temp_gp = True
        except Exception as exc:
            log_activity(worker_name, f"Drive clip unavailable on cloud worker: {exc}", level="warn")
    if gp_path is None:
        gp_path = await asyncio.to_thread(_ensure_demo_parkour_fallback)
        gp_dur = 6.0
        gameplay_id = "starter_demo"
        log_activity(worker_name, "No parkour gameplay uploaded yet — using temporary starter loop", level="warn")

    # Ensure any matched beat image that hasn't finished background restore yet is streamed locally first
    missing_imgs = {str(b.get("image_path") or "") for b in matched_beats if b.get("image_path") and not Path(str(b.get("image_path"))).exists()}
    if missing_imgs:
        from backend.services.supabase_backup import ensure_local_file_from_supabase
        for mp in missing_imgs:
            await asyncio.to_thread(ensure_local_file_from_supabase, Path(mp))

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
        timeout=300 if is_render else 120,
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
        if is_render:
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
        if is_render:
            cmd.extend(["-nostats", "-loglevel", "error", "-filter_threads", "1", "-filter_complex_threads", "1", "-threads", "1"])

        if use_precut_bg:
            cmd.extend(["-i", str(bg_clip)])
        else:
            if gp_dur > 0 and gp_dur < total_duration + 0.5:
                cmd.extend(["-stream_loop", "-1"])
            elif start_offset > 0:
                cmd.extend(["-ss", f"{start_offset:.2f}"])
            cmd.extend(["-i", str(gp_path)])

        if is_render:
            cmd.extend(["-threads", "1"])
        cmd.extend(["-i", str(audio_path)])  # input 1 = voiceover audio

        if is_render:
            cmd.extend(["-threads", "1"])
        cmd.extend(["-f", "concat", "-safe", "0", "-i", str(concat_file)])  # input 2 = timed beat overlays

        if is_render and use_precut_bg:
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
                f"[bg][ov]overlay=0:0:shortest=1{'' if is_render else ',vignette=angle=PI/7,fade=t=in:st=0:d=0.12'}[vfinal];"
                f"[1:a]volume=1.12[aout]"
            )

        cmd.extend([
            "-filter_complex", filter_graph,
            "-map", "[vfinal]",
            "-map", "[aout]",
            "-t", f"{total_duration:.3f}",
            "-c:v", "libx264",
            "-preset", "ultrafast" if is_render else "superfast",
            "-threads", "1" if is_render else "0",
            "-x264-params", "rc-lookahead=4:ref=1:bframes=0" if is_render else "ref=2",
            "-maxrate", "1800k" if is_render else "2500k",
            "-bufsize", "1200k" if is_render else "2500k",
            "-g", "24",
            "-crf", "24" if is_render else "20",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k" if is_render else "192k",
            "-movflags", "+faststart",
            str(out_mp4),
        ])

        print(f"[Mika] Step 2/2: Compositing overlays ({out_w}x{out_h}@{target_fps}fps, precut={use_precut_bg})...", flush=True)
        ff_proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=480 if is_render else 240
        )
        if ff_proc.returncode != 0 or not out_mp4.exists():
            raise RuntimeError(f"FFmpeg render failed: {ff_proc.stderr[-500:]}")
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

    return {
        "video_path": str(out_mp4),
        "thumb_path": str(out_thumb) if out_thumb.exists() else "",
        "gameplay_id": gameplay_id,
        "duration_sec": total_duration,
    }
