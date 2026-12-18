"""Parkour Background Gameplay Manager & FFmpeg 9:16 Video Compositor."""
from __future__ import annotations

import asyncio
import json
import math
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
    subprocess.run(
        [FFMPEG_BIN, "-y", "-ss", str(seek), "-i", str(video_path), "-vframes", "1", "-vf", "scale=360:-1", str(thumb)],
        capture_output=True,
        timeout=25,
    )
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
        return [dict(r) for r in conn.execute("SELECT * FROM gameplay_assets ORDER BY created_at DESC").fetchall()]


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
    """Create a procedural colorful vertical 3D-like parkour corridor fallback ONLY if no gameplay clip uploaded yet."""
    demo_path = GAMEPLAY_DIR / "_starter_parkour_loop.mp4"
    if demo_path.exists():
        return demo_path
    # Clean fast moving gradient blocks fallback via FFmpeg testsrc2 cropped to 9:16
    subprocess.run(
        [
            FFMPEG_BIN, "-y",
            "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=20",
            "-vf", "eq=saturation=1.4:contrast=1.1,boxblur=2:1",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(demo_path),
        ],
        capture_output=True,
        timeout=45,
    )
    return demo_path


def _pick_gameplay_asset() -> dict[str, Any] | None:
    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM gameplay_assets WHERE is_active = 1").fetchall()
            if r.get("source_type") == "google_drive" or Path(r["file_path"]).exists()
        ]
    if not rows:
        return None
    return random.choice(rows)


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

    gp = _pick_gameplay_asset()
    if gp:
        if gp.get("source_type") == "google_drive":
            from backend.services.google_drive import download_gameplay_video

            gp_path = await asyncio.to_thread(download_gameplay_video, gp)
        else:
            gp_path = Path(gp["file_path"])
        gp_dur = float(gp.get("duration_sec") or 0.0)
        gameplay_id = gp["id"]
    else:
        gp_path = await asyncio.to_thread(_ensure_demo_parkour_fallback)
        gp_dur = 20.0
        gameplay_id = "starter_demo"
        log_activity(worker_name, "No parkour gameplay uploaded yet — using temporary starter loop", level="warn")

    if on_progress:
        await on_progress(15, "Rendering Hindi captions, emojis & image cards...")

    # 1. Render all transparent 1080x1920 PNG overlay frames via standalone Qt subprocess
    manifest = []
    for idx, b in enumerate(matched_beats):
        out_png = work_dir / f"beat_{idx:03d}.png"
        manifest.append({"beat": b, "out_png": str(out_png)})
    manifest_file = work_dir / "manifest.json"
    manifest_file.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    renderer_script = Path(__file__).resolve().parent / "caption_renderer.py"
    proc = await asyncio.to_thread(
        subprocess.run,
        [PYTHON_BIN, str(renderer_script), str(manifest_file)],
        capture_output=True,
        text=True,
        timeout=90,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Overlay renderer failed: {proc.stderr[:400]}")

    if on_progress:
        await on_progress(45, "Compositing parkour background & timed image overlays with FFmpeg...")

    # 2. Build FFmpeg filter_complex_script to composite parkour BG + all timed PNG overlays
    out_mp4 = work_dir / f"{project_id}_base.mp4"
    out_thumb = RENDERS_DIR / f"{project_id}_thumb.jpg"

    start_offset = 0.0
    if gp_dur > total_duration + 2.0:
        start_offset = round(random.uniform(0.0, gp_dur - total_duration - 1.0), 2)

    cmd = [FFMPEG_BIN, "-y", "-stream_loop", "-1", "-ss", str(start_offset), "-i", str(gp_path)]
    cmd.extend(["-i", str(audio_path)])  # input 1 = voiceover audio

    # Inputs 2..N+1 = beat PNG overlays
    for item in manifest:
        cmd.extend(["-i", item["out_png"]])

    filter_lines = [
        # Scale, crop, and grade gameplay cleanly to 1080x1920 9:16 so character cutouts & captions pop
        f"[0:v]trim=duration={total_duration:.3f},setpts=PTS-STARTPTS,"
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,"
        "eq=brightness=-0.04:contrast=1.05:saturation=1.10[bg]"
    ]

    cur_v = "[bg]"
    for idx, b in enumerate(matched_beats):
        inp = f"[{2 + idx}:v]"
        nxt = f"[v{idx}]"
        st = float(b.get("start_sec", 0.0))
        en = float(b.get("end_sec", st + 1.0))
        # Smooth 120ms upward spring-pop entry motion on every beat switch
        y_expr = f"if(lt(t-{st:.3f},0.12),round(34*(1-(t-{st:.3f})/0.12)*(1-(t-{st:.3f})/0.12)),0)"
        filter_lines.append(f"{cur_v}{inp}overlay=x=0:y='{y_expr}':enable='between(t,{st:.3f},{en:.3f})'{nxt}")
        cur_v = nxt

    # Bake crisp color grade, subtle vignette, and smooth fade-in in Pass 1 so Vex can fast-mux SFX/trim (-c:v copy)
    filter_lines.append(f"{cur_v}eq=contrast=1.04:saturation=1.08:brightness=0.01,vignette=angle=PI/7,fade=t=in:st=0:d=0.12[vfinal]")
    filter_lines.append("[1:a]volume=1.12[aout]")
    filter_graph = ";".join(filter_lines)

    cmd.extend([
        "-filter_complex", filter_graph,
        "-map", "[vfinal]",
        "-map", "[aout]",
        "-t", f"{total_duration:.3f}",
        "-c:v", "libx264",
        "-preset", "superfast",
        "-threads", "0",
        "-g", "15",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        str(out_mp4),
    ])

    ff_proc = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True, timeout=240)
    if ff_proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"FFmpeg render failed: {ff_proc.stderr[-500:]}")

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
