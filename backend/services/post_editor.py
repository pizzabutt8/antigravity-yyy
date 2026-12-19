"""Video Editor Agent (Vex): Smart End-Trimming, Smooth Visual FX, Transitions & Synced Sound Effects."""
from __future__ import annotations

import asyncio
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

from backend.config import FFMPEG_BIN, FFPROBE_BIN, RENDERS_DIR, TEMP_DIR
from backend.db import get_conn, get_kairo_directives, get_setting, log_activity, record_agent_memory, update_agent_state, utc_now


def _atempo_filter_expr(factor: float) -> str:
    """Build valid FFmpeg atempo chain supporting any factor cleanly."""
    f = max(0.5, min(2.0, float(factor or 1.0)))
    return f"atempo={f:.4f}"


def _ensure_studio_sfx() -> dict[str, Path]:
    """Synthesize clean multi-style YouTube Shorts SFX WAV assets once in temp/sfx."""
    sfx_dir = TEMP_DIR / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    sr = 44100

    def _write_wav(path: Path, samples: list[float]) -> None:
        if path.exists() and path.stat().st_size > 100:
            return
        frames = bytearray()
        for s in samples:
            clamped = max(-1.0, min(1.0, s))
            frames.extend(struct.pack("<h", int(clamped * 32767)))
        with wave.open(str(path), "w") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(frames))

    # 1. Crisp bubble POP for Main Character appearances / fast cuts
    pop_p = sfx_dir / "pop.wav"
    if not pop_p.exists():
        dur = 0.07
        _write_wav(
            pop_p,
            [
                math.sin(2.0 * math.pi * (460.0 + (1.0 - (i / sr) / dur) * 380.0) * (i / sr))
                * math.exp(-(i / sr) * 46.0)
                * 0.34
                for i in range(int(sr * dur))
            ],
        )

    # 2. Airy WHOOSH for rapid scene switches
    whoosh_p = sfx_dir / "whoosh.wav"
    if not whoosh_p.exists():
        rng = random.Random(42)
        dur = 0.16
        lp = 0.0
        out = []
        for i in range(int(sr * dur)):
            t = i / sr
            env = math.sin(math.pi * (t / dur)) ** 1.6
            noise = rng.uniform(-1.0, 1.0)
            alpha = 0.08 + 0.22 * math.sin(math.pi * (t / dur))
            lp = lp + alpha * (noise - lp)
            out.append(lp * env * 0.42)
        _write_wav(whoosh_p, out)

    # 3. Punchy BOOM sub-impact for shocked / scared / evil / plot-twist beats
    boom_p = sfx_dir / "boom.wav"
    if not boom_p.exists():
        dur = 0.36
        out = []
        phase = 0.0
        for i in range(int(sr * dur)):
            t = i / sr
            freq = 120.0 * math.exp(-t * 8.5) + 42.0
            phase += 2.0 * math.pi * freq / sr
            env = math.exp(-t * 7.5) * min(1.0, t / 0.008)
            thump = math.sin(phase) * env * 0.55
            out.append(thump)
        _write_wav(boom_p, out)

    # 4. Bright CHIME sparkle for discovery / cool / money / reveal beats
    chime_p = sfx_dir / "chime.wav"
    if not chime_p.exists():
        dur = 0.24
        out = []
        for i in range(int(sr * dur)):
            t = i / sr
            env = math.exp(-t * 12.0) * min(1.0, t / 0.006)
            sig = (0.6 * math.sin(2 * math.pi * 880 * t) + 0.4 * math.sin(2 * math.pi * 1318.5 * t)) * env * 0.26
            out.append(sig)
        _write_wav(chime_p, out)

    return {"pop": pop_p, "whoosh": whoosh_p, "boom": boom_p, "chime": chime_p}


def _probe_media_info(video_path: Path) -> dict[str, Any]:
    res = subprocess.run(
        [
            FFPROBE_BIN,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    data = json.loads(res.stdout or "{}")
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    return {"duration": dur, "streams": data.get("streams") or []}


def _detect_speech_end(audio_or_video: Path, fallback_dur: float) -> float:
    """Detect trailing silence so Vex trims dead air right after the final spoken word."""
    proc = subprocess.run(
        [
            FFMPEG_BIN,
            "-i",
            str(audio_or_video),
            "-af",
            "silencedetect=noise=-34dB:d=0.14",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=25,
    )
    stderr = proc.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", stderr)]
    if starts and (len(starts) > len(ends) or (ends and starts[-1] > ends[-1])):
        tail_silence_start = starts[-1]
        if tail_silence_start > max(3.0, fallback_dur * 0.45):
            return min(fallback_dur, round(tail_silence_start + 0.24, 3))
    return round(fallback_dur, 3)


def _choose_sfx_events(matched_beats: list[dict[str, Any]], trim_dur: float) -> list[tuple[str, int, float]]:
    """Select context-appropriate SFX type, delay_ms, and gain across beat transitions."""
    events: list[tuple[str, int, float]] = []
    if not matched_beats:
        return events

    # Opening hook punch
    events.append(("whoosh", 0, 0.28))

    for idx, b in enumerate(matched_beats[1:], start=1):
        st = float(b.get("start_sec", 0.0))
        if st <= 0.05 or st >= trim_dur - 0.15:
            continue
        emo = str(b.get("emotion", "curious")).lower()
        role = str(b.get("asset_role", "")).lower()
        ms = int(st * 1000)

        if emo in ("shocked", "scared", "evil", "angry"):
            events.append(("boom", ms, 0.34))
        elif emo in ("money", "cool") and idx % 2 == 0:
            events.append(("chime", ms, 0.24))
        elif role == "main_character":
            events.append(("pop", ms, 0.30))
        elif idx % 2 == 1:
            events.append(("whoosh", ms, 0.22))
        else:
            events.append(("pop", ms, 0.22))
        if len(events) >= 26:
            break
    return events


async def polish_video_with_vex(
    project_id: str,
    raw_video_path: Path,
    matched_beats: list[dict[str, Any]],
    expected_duration: float,
    on_progress: Any = None,
    video_speed: float | None = None,
) -> dict[str, Any]:
    """Vex analyzes the rendered cut, trims trailing dead air, applies FX, SFX & final video speed."""
    update_agent_state("Vex", status_text="Analyzing timeline & dead air...", badge_text="Analyzing", progress=18, target_zone="editor", carrying="video")
    log_activity("Vex", f'Video Editor Vex inspecting cut for project "{project_id}"', project_id=project_id)
    if on_progress:
        await on_progress(15, "Vex analyzing audio tail & cut pacing...")

    try:
        speed = float(video_speed if video_speed is not None else (get_setting("video_speed", "1.00") or 1.0))
    except Exception:
        speed = 1.0
    speed = max(0.75, min(1.60, round(speed, 2)))
    apply_speed = abs(speed - 1.0) >= 0.01

    info = await asyncio.to_thread(_probe_media_info, raw_video_path)
    raw_dur = max(1.0, info["duration"] or expected_duration)
    trim_dur = await asyncio.to_thread(_detect_speech_end, raw_video_path, raw_dur)
    trimmed_off = max(0.0, round(raw_dur - trim_dur, 2))
    out_dur = round(trim_dur / speed, 3) if apply_speed else trim_dur

    if on_progress:
        spd_lbl = f" @ {speed:.2f}x" if apply_speed else ""
        await on_progress(45, f"Vex trimming tail (-{trimmed_off:.2f}s) & syncing SFX{spd_lbl}...")
    update_agent_state("Vex", status_text=f"Editing FX, SFX{f' · {speed:.2f}x' if apply_speed else ''}...", badge_text="Editing FX", progress=55)

    sfx_files = await asyncio.to_thread(_ensure_studio_sfx)
    events = _choose_sfx_events(matched_beats, trim_dur)
    kairo = get_kairo_directives()
    if kairo.get("vex_editor_instruction"):
        log_activity("Vex", f"Vex improvising per Kairo coaching: {kairo['vex_editor_instruction'][:85]}", project_id=project_id)
    fade_out_dur = 0.14 if kairo.get("target_pacing") == "ultra_fast" else 0.18

    # Identify intense beat windows for subtle impact zoom-pulse / smoothness
    impact_windows = [
        (float(b.get("start_sec", 0.0)), min(trim_dur, float(b.get("start_sec", 0.0)) + 0.16))
        for b in matched_beats
        if str(b.get("emotion", "")).lower() in ("shocked", "scared", "angry") and float(b.get("start_sec", 0.0)) < trim_dur - 0.2
    ][:8]

    polished_tmp = RENDERS_DIR / f"{project_id}.mp4"
    polished_tmp.parent.mkdir(parents=True, exist_ok=True)
    out_thumb = RENDERS_DIR / f"{project_id}_thumb.jpg"

    is_render = bool(os.getenv("RENDER") or os.getenv("PUBLIC_BASE_URL"))
    cmd: list[str] = [FFMPEG_BIN, "-y"]
    if is_render:
        cmd.extend(["-nostats", "-loglevel", "error", "-filter_threads", "1", "-filter_complex_threads", "1", "-threads", "1"])
    cmd.extend(["-i", str(raw_video_path)])
    sfx_order = ["pop", "whoosh", "boom", "chime"]
    for idx_s, name in enumerate(sfx_order):
        cmd.extend(["-i", str(sfx_files[name])])
    sfx_input_idx = {name: 1 + idx_s for idx_s, name in enumerate(sfx_order)}

    # Fast-mux stream-copy when Mika/Rio already baked grade/vignette into *_base.mp4 AND speed == 1.00x
    fade_out_st = max(0.2, trim_dur - fade_out_dur)
    fast_copy_video = raw_video_path.name.endswith("_base.mp4") and not apply_speed
    filter_lines: list[str] = []
    if not fast_copy_video:
        if raw_video_path.name.endswith("_base.mp4"):
            v_filters = [
                f"trim=duration={trim_dur:.3f}",
                "setpts=PTS-STARTPTS",
                f"fade=t=out:st={fade_out_st:.3f}:d={fade_out_dur:.2f}",
            ]
        else:
            v_filters = [
                f"trim=duration={trim_dur:.3f}",
                "setpts=PTS-STARTPTS",
                "eq=contrast=1.04:saturation=1.08:brightness=0.01",
                "vignette=angle=PI/7",
                "fade=t=in:st=0:d=0.12",
                f"fade=t=out:st={fade_out_st:.3f}:d={fade_out_dur:.2f}",
            ]
        if apply_speed:
            v_filters.append(f"setpts=PTS/{speed:.4f}")
        filter_lines.append(f"[0:v]{','.join(v_filters)}[vout]")

    # Audio chain: crisp trimmed voiceover + dynamic SFX mix + fade-out + optional atempo speed + limiter
    filter_lines.append(f"[0:a]atrim=duration={trim_dur:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={fade_out_st:.3f}:d={fade_out_dur:.2f}[vbase]")

    by_sfx: dict[str, list[tuple[int, float]]] = {}
    for sfx_name, ms, gain in events:
        by_sfx.setdefault(sfx_name, []).append((ms, gain))

    delayed_labels: list[str] = []
    for sfx_name, evs in by_sfx.items():
        inp_i = sfx_input_idx[sfx_name]
        if len(evs) == 1:
            split_labels = [f"[s_{sfx_name}_0]"]
            filter_lines.append(f"[{inp_i}:a]anull{split_labels[0]}")
        else:
            split_labels = [f"[s_{sfx_name}_{k}]" for k in range(len(evs))]
            filter_lines.append(f"[{inp_i}:a]asplit={len(evs)}{''.join(split_labels)}")
        for k, (ms, gain) in enumerate(evs):
            d_lbl = f"[d_{sfx_name}_{k}]"
            filter_lines.append(f"{split_labels[k]}adelay={ms}|{ms},volume={gain:.2f}{d_lbl}")
            delayed_labels.append(d_lbl)

    speed_audio_suffix = f",{_atempo_filter_expr(speed)}" if apply_speed else ""
    if delayed_labels:
        all_a = "[vbase]" + "".join(delayed_labels)
        filter_lines.append(
            f"{all_a}amix=inputs={1 + len(delayed_labels)}:duration=first:dropout_transition=0:normalize=0"
            f"{speed_audio_suffix},alimiter=limit=0.95[aout]"
        )
    else:
        filter_lines.append(f"[vbase]anull{speed_audio_suffix},alimiter=limit=0.95[aout]")

    cmd.extend([
        "-filter_complex",
        ";".join(filter_lines),
        "-map",
        "0:v:0" if fast_copy_video else "[vout]",
        "-map",
        "[aout]",
        "-t",
        f"{out_dur:.3f}",
    ])
    if fast_copy_video:
        cmd.extend(["-c:v", "copy"])
    else:
        cmd.extend([
            "-c:v", "libx264",
            "-preset", "ultrafast" if is_render else "superfast",
            "-threads", "1" if is_render else "0",
            "-crf", "22" if is_render else "19",
            "-pix_fmt", "yuv420p",
        ])
    cmd.extend([
        "-c:a",
        "aac",
        "-b:a",
        "128k" if is_render else "192k",
        "-movflags",
        "+faststart",
        str(polished_tmp),
    ])
    try:
        from backend.services.supabase_backup import set_backup_paused
        set_backup_paused(True)
        ff_proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=420 if is_render else 180
        )
        ff_ok = ff_proc.returncode == 0
        ff_err = ff_proc.stderr[-180:]
    except Exception as exc:
        ff_ok = False
        ff_err = str(exc)[-180:]
    finally:
        from backend.services.supabase_backup import set_backup_paused
        set_backup_paused(False)

    final_mp4 = polished_tmp
    if ff_ok and final_mp4.exists() and final_mp4.stat().st_size > 10_000:
        final_dur = out_dur
        # Keep pristine master reference for lossless speed tweaks from Final Video Editor
        master_dir = TEMP_DIR / project_id
        master_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(final_mp4), str(master_dir / f"{project_id}_speed_master.mp4"))
        (master_dir / "master_speed.txt").write_text(f"{speed:.4f}", encoding="utf-8")
    else:
        final_mp4.unlink(missing_ok=True)
        shutil.copy2(str(raw_video_path), str(final_mp4))
        final_dur = raw_dur
        speed = 1.0
        log_activity("Vex", f"Polish fallback (kept base cut): {ff_err}", level="warn", project_id=project_id)

    if on_progress:
        await on_progress(90, "Vex updating crisp preview thumbnail...")

    thumb_t = min(1.2, max(0.15, final_dur * 0.18))
    await asyncio.to_thread(
        subprocess.run,
        [FFMPEG_BIN, "-y", "-ss", str(thumb_t), "-i", str(final_mp4), "-vframes", "1", "-vf", "scale=450:-1", str(out_thumb)],
        capture_output=True,
        timeout=20,
    )

    badge = f"{len(events)} SFX · {speed:.2f}x" if apply_speed else f"{len(events)} SFX · Trim"
    update_agent_state("Vex", status_text="Delivering polished Short to Omar", badge_text=badge, progress=100, target_zone="director", carrying="video")
    record_agent_memory(
        "Vex",
        "Post-FX & Video Speed",
        f"Delivered {final_dur:.1f}s Short at {speed:.2f}x speed with {len(events)} SFX and -{trimmed_off:.2f}s tail trim",
        win_text=f"Clean render ready at {speed:.2f}x speed",
        mastery_score=94.0,
        source="post_editor",
    )
    log_activity(
        "Vex",
        f'Vex polished Short ({final_dur:.2f}s @ {speed:.2f}x, -{trimmed_off:.2f}s dead air, {len(events)} SFX, {len(impact_windows)} impact moments)',
        project_id=project_id,
    )
    return {
        "video_path": str(final_mp4),
        "thumb_path": str(out_thumb) if out_thumb.exists() else "",
        "duration_sec": final_dur,
        "trimmed_sec": trimmed_off,
        "sfx_count": len(events),
        "video_speed": speed,
    }


async def apply_final_video_speed(project_id: str, target_speed: float) -> dict[str, Any]:
    """Adjust the rendered final MP4 playback speed cleanly so the speeded video becomes the YouTube upload artifact."""
    spd = max(0.75, min(1.60, round(float(target_speed or 1.0), 2)))
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise FileNotFoundError("Project not found")
    proj = dict(row)
    cur_video = Path(proj.get("video_path") or "")
    if not cur_video.exists():
        raise FileNotFoundError("Rendered final video file not found on disk.")

    master_dir = TEMP_DIR / project_id
    master_dir.mkdir(parents=True, exist_ok=True)
    master_mp4 = master_dir / f"{project_id}_speed_master.mp4"
    master_spd_file = master_dir / "master_speed.txt"

    if not master_mp4.exists():
        shutil.copy2(str(cur_video), str(master_mp4))
        base_spd = float(proj.get("video_speed") or 1.0)
        master_spd_file.write_text(f"{base_spd:.4f}", encoding="utf-8")
    else:
        try:
            base_spd = float(master_spd_file.read_text(encoding="utf-8").strip())
        except Exception:
            base_spd = 1.0

    rel_factor = max(0.5, min(2.0, spd / max(0.5, base_spd)))
    update_agent_state("Vex", status_text=f"Applying {spd:.2f}x final video speed...", badge_text=f"Speed {spd:.2f}x", progress=60, target_zone="editor", carrying="video")

    final_out = RENDERS_DIR / f"{project_id}.mp4"
    tmp_out = RENDERS_DIR / f"{project_id}_spd_tmp.mp4"

    if abs(rel_factor - 1.0) < 0.01:
        shutil.copy2(str(master_mp4), str(final_out))
    else:
        info = await asyncio.to_thread(_probe_media_info, master_mp4)
        has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams") or [])
        cmd = [FFMPEG_BIN, "-y", "-i", str(master_mp4)]
        if has_audio:
            cmd.extend([
                "-filter_complex",
                f"[0:v]setpts=PTS/{rel_factor:.4f}[vout];[0:a]{_atempo_filter_expr(rel_factor)}[aout]",
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-crf", "21", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp_out),
            ])
        else:
            cmd.extend([
                "-vf", f"setpts=PTS/{rel_factor:.4f}",
                "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", "-crf", "21", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(tmp_out),
            ])
        is_render = bool(os.getenv("RENDER") or os.getenv("PUBLIC_BASE_URL"))
        proc = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=420 if is_render else 180
        )
        if proc.returncode != 0 or not tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg video speed render failed: {proc.stderr[-300:]}")
        tmp_out.replace(final_out)

    new_info = await asyncio.to_thread(_probe_media_info, final_out)
    new_dur = round(float(new_info["duration"] or (float(proj.get("duration_sec") or 10.0) / rel_factor)), 2)

    out_thumb = RENDERS_DIR / f"{project_id}_thumb.jpg"
    thumb_t = min(1.2, max(0.15, new_dur * 0.18))
    await asyncio.to_thread(
        subprocess.run,
        [FFMPEG_BIN, "-y", "-ss", str(thumb_t), "-i", str(final_out), "-vframes", "1", "-vf", "scale=450:-1", str(out_thumb)],
        capture_output=True, timeout=20,
    )

    now = utc_now()
    with get_conn() as conn:
        conn.execute(
            "UPDATE projects SET video_path = ?, duration_sec = ?, video_speed = ?, updated_at = ? WHERE id = ?",
            (str(final_out), new_dur, spd, now, project_id),
        )
    update_agent_state("Vex", status_text="Waiting for video to trim & add FX/SFX", badge_text=f"Speed {spd:.2f}x ✓", progress=100, target_zone="editor", carrying="")
    log_activity("Vex", f'Updated final video speed to {spd:.2f}x ({new_dur:.2f}s) for YouTube upload', project_id=project_id)
    return {
        "ok": True,
        "project_id": project_id,
        "video_speed": spd,
        "duration_sec": new_dur,
        "video_path": str(final_out),
    }
