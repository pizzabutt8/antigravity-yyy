"""Voiceover Engine: Expressive Emotion-Aware Hinglish Voices, Zero Long Pauses (<=0.25s), IPv4 Edge-TTS, Localhost TTS & ElevenLabs."""
from __future__ import annotations

import asyncio
import base64
import re
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

import aiohttp
import edge_tts
import httpx
from gtts import gTTS

from backend.config import AUDIO_DIR, FFMPEG_BIN, FFPROBE_BIN, TEMP_DIR
from backend.db import get_setting, log_activity
from backend.services.connectors import get_connector_with_secrets, list_connectors

# Force IPv4 on aiohttp TCPConnector so Windows Bing Speech WebSockets never hit IPv6 WinError 64
_ORIG_TCP_INIT = aiohttp.TCPConnector.__init__


def _ipv4_tcp_init(self: Any, *args: Any, **kwargs: Any) -> None:
    kwargs.setdefault("family", socket.AF_INET)
    return _ORIG_TCP_INIT(self, *args, **kwargs)


if getattr(aiohttp.TCPConnector.__init__, "__name__", "") != "_ipv4_tcp_init":
    aiohttp.TCPConnector.__init__ = _ipv4_tcp_init  # type: ignore[method-assign]


VOICE_CATALOG = [
    {"id": "hi-IN-MadhurNeural", "label": "Madhur (Male · Hinglish Natural)", "lang": "mixed"},
    {"id": "hi-IN-SwaraNeural", "label": "Swara (Female · Hinglish Crisp)", "lang": "mixed"},
    {"id": "en-IN-PrabhatNeural", "label": "Prabhat (Male · Indian English/Hinglish)", "lang": "roman"},
    {"id": "en-IN-NeerjaNeural", "label": "Neerja (Female · Indian English/Hinglish)", "lang": "roman"},
    {"id": "en-IN-NeerjaExpressiveNeural", "label": "Neerja Expressive (Female · Hype)", "lang": "roman"},
]

VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "normal": {"label": "Normal Storyteller", "pitch": 0.0, "speed": 1.06},
    "hype_catkin": {"label": "Fast Hype Creator (Catkin Pace)", "pitch": 0.7, "speed": 1.13},
    "deep_mystery": {"label": "Deep Mystery / Horror", "pitch": -2.6, "speed": 1.04},
    "energetic_youth": {"label": "Energetic Youth (High Pitch)", "pitch": 2.4, "speed": 1.14},
    "heavy_boss": {"label": "Heavy Deep Boss", "pitch": -4.2, "speed": 1.02},
    "funny_meme": {"label": "Funny High Meme", "pitch": 4.6, "speed": 1.16},
}

# Expressive delivery profiles per beat emotion arc: NEVER shifts pitch/voice identity between beats,
# expressing emotion cleanly through natural pacing (tempo) and vocal energy (volume).
EMOTION_TONE_FX: dict[str, dict[str, float]] = {
    "shocked": {"pitch_st": 0.0, "tempo": 1.06, "vol": 1.10},
    "angry": {"pitch_st": 0.0, "tempo": 1.07, "vol": 1.12},
    "evil": {"pitch_st": 0.0, "tempo": 0.96, "vol": 1.06},
    "scared": {"pitch_st": 0.0, "tempo": 1.05, "vol": 1.00},
    "crying": {"pitch_st": 0.0, "tempo": 0.95, "vol": 0.94},
    "sad": {"pitch_st": 0.0, "tempo": 0.95, "vol": 0.94},
    "pleading": {"pitch_st": 0.0, "tempo": 0.97, "vol": 0.98},
    "laughing": {"pitch_st": 0.0, "tempo": 1.07, "vol": 1.08},
    "funny": {"pitch_st": 0.0, "tempo": 1.06, "vol": 1.06},
    "cool": {"pitch_st": 0.0, "tempo": 1.03, "vol": 1.04},
    "money": {"pitch_st": 0.0, "tempo": 1.05, "vol": 1.07},
    "curious": {"pitch_st": 0.0, "tempo": 1.02, "vol": 1.02},
    "confused": {"pitch_st": 0.0, "tempo": 1.00, "vol": 1.00},
    "speechless": {"pitch_st": 0.0, "tempo": 0.96, "vol": 0.96},
    "mind_blown": {"pitch_st": 0.0, "tempo": 1.07, "vol": 1.10},
}


def get_voice_settings_snapshot() -> dict[str, Any]:
    """Read current active voice configuration from DB + ElevenLabs connector."""
    el = get_connector_with_secrets("elevenlabs")
    el_cfg = (el or {}).get("config", {})
    voice_name = get_setting("voice_name", "") or el_cfg.get("free_voice") or "hi-IN-MadhurNeural"
    preset = get_setting("voice_preset", "normal")
    preset_defaults = VOICE_PRESETS.get(preset, VOICE_PRESETS["normal"])
    try:
        pitch = float(get_setting("voice_pitch_semitones", str(preset_defaults["pitch"])))
    except Exception:
        pitch = float(preset_defaults["pitch"])
    try:
        speed = float(get_setting("voice_speed", str(preset_defaults["speed"])))
    except Exception:
        speed = float(preset_defaults["speed"])
    return {
        "voice_name": voice_name,
        "voice_preset": preset,
        "pitch_semitones": pitch,
        "speed": speed,
        "catalog": VOICE_CATALOG,
        "presets": VOICE_PRESETS,
    }


def get_audio_duration(audio_path: Path) -> float:
    cmd = [
        FFPROBE_BIN,
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    try:
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def _detect_silence_spans(audio_path: Path, min_dur: float = 0.22, noise_db: str = "-38dB") -> tuple[float, list[tuple[float, float]]]:
    """Detect all silence spans longer than min_dur inside an audio track."""
    total = get_audio_duration(audio_path)
    if total <= 0.1:
        return total, []
    proc = subprocess.run(
        [FFMPEG_BIN, "-i", str(audio_path), "-af", f"silencedetect=noise={noise_db}:d={min_dur:.2f}", "-f", "null", "-"],
        capture_output=True, text=True, timeout=30,
    )
    stderr = proc.stderr or ""
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", stderr)]
    spans: list[tuple[float, float]] = []
    for idx, st in enumerate(starts):
        en = ends[idx] if idx < len(ends) else total
        if en > st:
            spans.append((st, min(total, en)))
    return total, spans


def _remap_timestamp(t: float, cut_spans: list[tuple[float, float]]) -> float:
    removed = 0.0
    for cs, ce in cut_spans:
        if t <= cs:
            break
        removed += min(t, ce) - cs
    return max(0.0, t - removed)


def _compact_voice_pauses(
    audio_path: Path,
    max_pause_sec: float = 0.22,
    keep_gap_sec: float = 0.14,
) -> tuple[float, list[tuple[float, float]]]:
    """
    Trim leading/trailing dead air and cap EVERY internal silence gap strictly <= max_pause_sec (~0.14s-0.22s, well below 0.9s).
    Returns (new_duration, removed_cut_spans) so beat/word timestamps stay 100% locked to the compacted audio.
    """
    total, raw_silences = _detect_silence_spans(audio_path, min_dur=max_pause_sec, noise_db="-38dB")
    if total <= 0.3 or not raw_silences:
        return total, []

    cut_spans: list[tuple[float, float]] = []
    lead_pad = 0.03
    tail_pad = 0.08
    half_pre = min(0.08, keep_gap_sec * 0.57)
    half_post = max(0.04, keep_gap_sec - half_pre)

    for s_st, s_en in raw_silences:
        dur = s_en - s_st
        if s_st <= 0.05:
            c_en = max(0.0, s_en - lead_pad)
            if c_en > 0.04:
                cut_spans.append((0.0, c_en))
        elif s_en >= total - 0.06:
            c_st = min(total, s_st + tail_pad)
            if total - c_st > 0.04:
                cut_spans.append((c_st, total))
        elif dur > max_pause_sec:
            c_st = s_st + half_pre
            c_en = s_en - half_post
            if c_en - c_st > 0.04:
                cut_spans.append((c_st, c_en))

    if not cut_spans:
        return total, []

    keep_spans: list[tuple[float, float]] = []
    cur = 0.0
    for cs, ce in sorted(cut_spans):
        cs = max(cur, cs)
        if cs - cur > 0.02:
            keep_spans.append((cur, cs))
        cur = max(cur, ce)
    if total - cur > 0.02:
        keep_spans.append((cur, total))

    if not keep_spans:
        return total, []

    filter_parts: list[str] = []
    labels: list[str] = []
    for k, (ks, ke) in enumerate(keep_spans):
        lbl = f"[k{k}]"
        filter_parts.append(f"[0:a]atrim=start={ks:.3f}:end={ke:.3f},asetpts=PTS-STARTPTS{lbl}")
        labels.append(lbl)
    if len(labels) == 1:
        filter_graph = filter_parts[0].replace("[k0]", "[aout]")
    else:
        filter_graph = ";".join(filter_parts) + f";{''.join(labels)}concat=n={len(labels)}:v=0:a=1[aout]"

    tmp_compact = audio_path.with_suffix(".compact.mp3")
    proc = subprocess.run(
        [
            FFMPEG_BIN, "-y", "-i", str(audio_path),
            "-filter_complex", filter_graph, "-map", "[aout]",
            "-c:a", "libmp3lame", "-b:a", "192k",
            str(tmp_compact),
        ],
        capture_output=True, text=True, timeout=45,
    )
    if proc.returncode == 0 and tmp_compact.exists() and tmp_compact.stat().st_size > 500:
        shutil.move(str(tmp_compact), str(audio_path))
        return get_audio_duration(audio_path), sorted(cut_spans)
    tmp_compact.unlink(missing_ok=True)
    return total, []


def _apply_voice_changer_fx(
    audio_path: Path,
    pitch_semitones: float,
    tempo_scale: float = 1.0,
) -> float:
    """Apply FFmpeg rubberband pitch-shifting + studio broadcast EQ/compression cleanly."""
    needs_pitch = abs(pitch_semitones) >= 0.1
    needs_tempo = abs(tempo_scale - 1.0) >= 0.02
    tmp_out = audio_path.with_suffix(".fx.mp3")

    filters = ["highpass=f=85", "acompressor=threshold=-18dB:ratio=3:attack=5:release=60"]
    if needs_pitch or needs_tempo:
        pitch_ratio = round(2.0 ** (max(-8.0, min(8.0, pitch_semitones)) / 12.0), 4)
        t_clamped = round(max(0.75, min(1.45, tempo_scale)), 3)
        filters.insert(0, f"rubberband=pitch={pitch_ratio}:tempo={t_clamped}")

    cmd = [
        FFMPEG_BIN, "-y", "-i", str(audio_path),
        "-af", ",".join(filters),
        "-c:a", "libmp3lame", "-b:a", "192k",
        str(tmp_out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if proc.returncode == 0 and tmp_out.exists() and tmp_out.stat().st_size > 500:
        shutil.move(str(tmp_out), str(audio_path))
    else:
        tmp_out.unlink(missing_ok=True)
    return get_audio_duration(audio_path)


def _apply_emotion_arc_prosody(
    audio_path: Path,
    aligned_beats: list[dict[str, Any]],
    base_pitch_semitones: float,
    base_tempo: float = 1.0,
) -> tuple[float, list[dict[str, Any]]]:
    """
    Apply expressive per-emotion pitch, pacing & energy dynamics smoothly across emotional arcs in 1 FFmpeg pass,
    rescaling beat timestamps proportionately so images/captions stay 100% locked!
    """
    total_dur = get_audio_duration(audio_path)
    if total_dur <= 0.4 or not aligned_beats:
        d = _apply_voice_changer_fx(audio_path, base_pitch_semitones, base_tempo)
        return d, aligned_beats

    # Group contiguous beats sharing the same expressive emotion profile
    groups: list[dict[str, Any]] = []
    for b in aligned_beats:
        emo = str(b.get("emotion", "curious")).lower().strip()
        if groups and groups[-1]["emotion"] == emo:
            groups[-1]["beats"].append(b)
        else:
            groups.append({"emotion": emo, "beats": [b]})

    # Merge tiny (<0.4s) isolated slivers into neighbor to keep prosody smooth
    merged: list[dict[str, Any]] = []
    for g in groups:
        g_dur = max(0.0, float(g["beats"][-1]["end_sec"]) - float(g["beats"][0]["start_sec"]))
        if merged and g_dur < 0.45:
            merged[-1]["beats"].extend(g["beats"])
        else:
            merged.append(g)

    if len(merged) <= 1:
        emo = merged[0]["emotion"] if merged else "curious"
        fx = EMOTION_TONE_FX.get(emo, {"pitch_st": 0.0, "tempo": 1.0, "vol": 1.0})
        eff_pitch = base_pitch_semitones
        eff_tempo = base_tempo * fx["tempo"]
        new_dur = _apply_voice_changer_fx(audio_path, eff_pitch, eff_tempo)
        scale = new_dur / max(0.1, total_dur)
        rescaled = []
        for b in aligned_beats:
            nb = dict(b)
            nb["start_sec"] = round(float(b["start_sec"]) * scale, 3)
            nb["end_sec"] = round(float(b["end_sec"]) * scale, 3)
            rescaled.append(nb)
        return new_dur, rescaled

    filter_parts: list[str] = []
    arc_labels: list[str] = []
    arc_meta: list[tuple[list[dict[str, Any]], float, float, float]] = []

    for gi, g in enumerate(merged):
        st = 0.0 if gi == 0 else float(g["beats"][0]["start_sec"])
        en = total_dur if gi == len(merged) - 1 else float(g["beats"][-1]["end_sec"])
        old_d = max(0.15, en - st)
        fx = EMOTION_TONE_FX.get(g["emotion"], {"pitch_st": 0.0, "tempo": 1.0, "vol": 1.0})
        # Lock voice pitch consistently across every emotion arc so the speaker never changes voice mid-script
        eff_pitch = max(-8.0, min(8.0, base_pitch_semitones))
        eff_tempo = max(0.85, min(1.38, base_tempo * fx["tempo"]))
        p_ratio = round(2.0 ** (eff_pitch / 12.0), 4)
        lbl = f"[arc{gi}]"
        chain = f"[0:a]atrim=start={st:.3f}:end={en:.3f},asetpts=PTS-STARTPTS"
        if abs(eff_pitch) >= 0.1:
            chain += f",rubberband=pitch={p_ratio}:tempo={eff_tempo:.3f}"
        elif abs(eff_tempo - 1.0) >= 0.01:
            chain += f",atempo={eff_tempo:.3f}"
        if abs(fx["vol"] - 1.0) >= 0.02:
            chain += f",volume={fx['vol']:.2f}"
        chain += lbl
        filter_parts.append(chain)
        arc_labels.append(lbl)
        arc_meta.append((g["beats"], st, old_d, eff_tempo))

    filter_graph = (
        ";".join(filter_parts)
        + f";{''.join(arc_labels)}concat=n={len(arc_labels)}:v=0:a=1,"
        "highpass=f=85,acompressor=threshold=-18dB:ratio=3:attack=5:release=60[aout]"
    )
    tmp_fx = audio_path.with_suffix(".emo.mp3")
    proc = subprocess.run(
        [
            FFMPEG_BIN, "-y", "-i", str(audio_path),
            "-filter_complex", filter_graph, "-map", "[aout]",
            "-c:a", "libmp3lame", "-b:a", "192k",
            str(tmp_fx),
        ],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0 or not tmp_fx.exists() or tmp_fx.stat().st_size < 500:
        tmp_fx.unlink(missing_ok=True)
        d = _apply_voice_changer_fx(audio_path, base_pitch_semitones, base_tempo)
        return d, aligned_beats

    shutil.move(str(tmp_fx), str(audio_path))
    final_dur = get_audio_duration(audio_path)

    # Compute exact time offsets for every beat inside each tempo-adjusted arc
    est_arc_durs = [old_d / max(0.5, t_fac) for _, _, old_d, t_fac in arc_meta]
    est_total = max(0.1, sum(est_arc_durs))
    norm_factor = final_dur / est_total

    rescaled_beats: list[dict[str, Any]] = []
    cur_t = 0.0
    for (g_beats, orig_st, old_d, t_fac), est_d in zip(arc_meta, est_arc_durs):
        actual_arc_d = est_d * norm_factor
        local_scale = actual_arc_d / max(0.05, old_d)
        for b in g_beats:
            nb = dict(b)
            rel_s = max(0.0, float(b["start_sec"]) - orig_st)
            rel_e = max(rel_s + 0.05, float(b["end_sec"]) - orig_st)
            nb["start_sec"] = round(cur_t + rel_s * local_scale, 3)
            nb["end_sec"] = round(cur_t + rel_e * local_scale, 3)
            rescaled_beats.append(nb)
        cur_t += actual_arc_d

    if rescaled_beats:
        rescaled_beats[-1]["end_sec"] = round(final_dur, 3)
    return final_dur, rescaled_beats


def _align_beats_from_chars(
    beats: list[dict[str, Any]],
    chars: list[str],
    starts: list[float],
    ends: list[float],
    total_duration: float,
    text_key: str = "spoken_text",
) -> list[dict[str, Any]]:
    """Map character-level timestamps accurately to each script beat."""
    if not beats:
        return []
    if not chars or len(chars) != len(starts) or len(chars) != len(ends):
        weights = [max(1, len(b.get(text_key) or b.get("spoken_text", ""))) for b in beats]
        total_w = sum(weights)
        cur = 0.0
        aligned = []
        for b, w in zip(beats, weights):
            dur = (w / total_w) * max(total_duration, 1.0)
            nb = dict(b)
            nb["start_sec"] = round(cur, 3)
            nb["end_sec"] = round(cur + dur, 3)
            aligned.append(nb)
            cur += dur
        return aligned

    stream: list[tuple[str, float, float]] = []
    for ch, st, en in zip(chars, starts, ends):
        if not ch.isspace():
            stream.append((ch.lower(), float(st), float(en)))

    cursor = 0
    n_stream = len(stream)
    aligned = []
    prev_end = 0.0

    for idx, b in enumerate(beats):
        target = "".join(ch.lower() for ch in (b.get(text_key) or b.get("spoken_text", "")) if not ch.isspace())
        if not target or cursor >= n_stream:
            est_dur = max(0.35, (total_duration - prev_end) / max(1, len(beats) - idx))
            nb = dict(b)
            nb["start_sec"] = round(prev_end, 3)
            nb["end_sec"] = round(min(total_duration, prev_end + est_dur), 3)
            prev_end = nb["end_sec"]
            aligned.append(nb)
            continue

        start_idx = cursor
        matched_end_idx = cursor
        ti = 0
        si = cursor
        while ti < len(target) and si < n_stream:
            if stream[si][0] == target[ti]:
                if ti == 0:
                    start_idx = si
                matched_end_idx = si
                ti += 1
                si += 1
            else:
                look = next((k for k in range(si + 1, min(si + 7, n_stream)) if stream[k][0] == target[ti]), None)
                if look is not None:
                    if ti == 0:
                        start_idx = look
                    matched_end_idx = look
                    si = look + 1
                    ti += 1
                else:
                    ti += 1

        beat_start = prev_end if idx > 0 else max(0.0, stream[start_idx][1] - 0.04)
        beat_end = stream[matched_end_idx][2] if matched_end_idx < n_stream else total_duration
        if beat_end <= beat_start + 0.12:
            beat_end = min(total_duration, beat_start + max(0.45, len(target) * 0.052))
        if idx == len(beats) - 1:
            beat_end = max(beat_end, total_duration)

        cursor = min(n_stream, matched_end_idx + 1)
        prev_end = beat_end
        nb = dict(b)
        nb["start_sec"] = round(beat_start, 3)
        nb["end_sec"] = round(beat_end, 3)
        aligned.append(nb)

    return aligned


def _clean_segment_for_flow(seg: str, is_last_beat: bool) -> str:
    """Keep speech continuous across beats by stripping artificial mid-clause periods/dandas."""
    s = re.sub(r"\.{2,}", " ", seg).replace("—", " ").strip()
    if not s:
        return ""
    if not is_last_beat and s[-1] in (".", "।", ";"):
        s = s[:-1].strip()
    return s


def _pick_spoken_text(beats: list[dict[str, Any]], voice_name: str) -> tuple[str, str]:
    """Join script beats into one continuous fluent Hinglish speech string without choppy breaks."""
    use_roman = voice_name.startswith("en-IN")
    key = "spoken_text_roman" if use_roman else "spoken_text"
    parts = []
    for idx, b in enumerate(beats):
        raw = (b.get(key) or b.get("spoken_text") or "").strip()
        seg = _clean_segment_for_flow(raw, is_last_beat=(idx == len(beats) - 1))
        if seg:
            parts.append(seg)
    return " ".join(parts).strip(), key


async def _synthesize_localhost_tts(full_text: str, out_mp3: Path, beats: list[dict[str, Any]], pitch: float, speed: float) -> dict[str, Any] | None:
    candidates = []
    lh = get_connector_with_secrets("localhost_api")
    if lh and lh["status"] == "connected" and lh["config"].get("service_type") == "tts_localhost":
        candidates.append(lh)
    for c in list_connectors():
        if c["status"] == "connected" and c["kind"] == "tts_localhost" and c["id"] != "localhost_api":
            full_c = get_connector_with_secrets(c["id"])
            if full_c:
                candidates.append(full_c)
    if not candidates:
        return None

    conn = candidates[0]
    cfg = conn["config"]
    sec = conn["_secrets"]
    base_url = cfg.get("base_url", "").rstrip("/")
    tts_path = cfg.get("tts_path", "/audio/speech")
    headers: dict[str, str] = {"Content-Type": "application/json"}
    token = sec.get("api_key") or sec.get("bearer_token", "")
    if token:
        headers[cfg.get("auth_header", "Authorization")] = f"{cfg.get('auth_prefix', 'Bearer ')}{token}"

    payload = {
        "model": cfg.get("text_model") or "kokoro",
        "input": full_text,
        "voice": cfg.get("tts_voice") or "af_heart",
        "response_format": "mp3",
    }
    async with httpx.AsyncClient(timeout=90.0) as client:
        r = await client.post(f"{base_url}{tts_path}", headers=headers, json=payload)
        if r.status_code != 200 or len(r.content) < 500:
            raise RuntimeError(f"Localhost TTS error ({r.status_code}): {r.text[:200]}")
        out_mp3.write_bytes(r.content)

    dur, _ = await asyncio.to_thread(_compact_voice_pauses, out_mp3, 0.22, 0.14)
    aligned = _align_beats_from_chars(beats, [], [], [], dur)
    total_dur, aligned = await asyncio.to_thread(_apply_emotion_arc_prosody, out_mp3, aligned, pitch, speed)
    return {
        "provider": f"localhost_tts ({base_url})",
        "audio_path": str(out_mp3),
        "duration_sec": total_dur,
        "aligned_beats": aligned,
    }


async def synthesize_voiceover(
    project_id: str,
    script_obj: dict[str, Any],
    allow_fallback_tts: bool = True,
) -> dict[str, Any]:
    """Generate continuous expressive Hinglish voiceover (pauses strictly <= 0.25s + emotion tone dynamics)."""
    beats = script_obj.get("beats", [])
    out_mp3 = AUDIO_DIR / f"{project_id}.mp3"

    v_cfg = get_voice_settings_snapshot()
    voice_name = v_cfg["voice_name"]
    pitch = float(v_cfg["pitch_semitones"])
    speed = float(v_cfg["speed"])

    full_text, text_key = _pick_spoken_text(beats, voice_name)

    # 1. Localhost TTS server if connected (fall back cleanly to ElevenLabs / Edge TTS on error)
    try:
        lh_res = await _synthesize_localhost_tts(full_text, out_mp3, beats, pitch, speed)
        if lh_res:
            return lh_res
    except Exception as exc:
        log_activity("Mika", f"Custom/Localhost TTS unavailable ({str(exc)[:120]}); falling back to ElevenLabs / Free Voice.")

    el = get_connector_with_secrets("elevenlabs")
    el_key = (el or {}).get("_secrets", {}).get("api_key", "")
    el_cfg = (el or {}).get("config", {})
    el_mode = el_cfg.get("voice_mode", "free_signin")

    # 2. Official ElevenLabs API (/with-timestamps) when user provides an API key
    if el_key and el_mode != "free_signin":
        voice_id = el_cfg.get("voice_id") or "pNInz6obpgDQGcFmaJgB"
        model_id = el_cfg.get("model_id") or "eleven_multilingual_v2"
        stability = float(el_cfg.get("stability", 0.36))
        similarity = float(el_cfg.get("similarity_boost", 0.78))

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps"
        payload = {
            "text": full_text,
            "model_id": model_id,
            "voice_settings": {
                "stability": min(stability, 0.35),
                "similarity_boost": max(similarity, 0.80),
                "style": 0.78,
                "use_speaker_boost": True,
            },
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            r = await client.post(
                url,
                headers={"xi-api-key": el_key, "Content-Type": "application/json"},
                json=payload,
            )
            if r.status_code != 200:
                raise RuntimeError(f"ElevenLabs TTS failed ({r.status_code}): {r.text[:300]}")
            data = r.json()
            audio_b64 = data.get("audio_base64")
            if not audio_b64:
                raise RuntimeError("ElevenLabs did not return audio_base64.")
            out_mp3.write_bytes(base64.b64decode(audio_b64))

            align = data.get("alignment") or data.get("normalized_alignment") or {}
            chars = align.get("characters", [])
            starts = [float(s) for s in align.get("character_start_times_seconds", [])]
            ends = [float(e) for e in align.get("character_end_times_seconds", [])]

            comp_dur, cut_spans = await asyncio.to_thread(_compact_voice_pauses, out_mp3, 0.22, 0.14)
            if cut_spans and chars:
                starts = [_remap_timestamp(s, cut_spans) for s in starts]
                ends = [_remap_timestamp(e, cut_spans) for e in ends]
            aligned = _align_beats_from_chars(beats, chars, starts, ends, comp_dur, text_key=text_key)
            total_dur, aligned = await asyncio.to_thread(_apply_emotion_arc_prosody, out_mp3, aligned, pitch, speed)
            return {
                "provider": "elevenlabs",
                "audio_path": str(out_mp3),
                "duration_sec": total_dur,
                "aligned_beats": aligned,
            }

    if not allow_fallback_tts and not el_cfg.get("account_email"):
        raise RuntimeError("Sign In to ElevenLabs & Hindi Voice Studio (or add an API key) in Connectors.")

    # 3. Single-Socket Edge-TTS Neural Hinglish Voice (IPv4 + WordBoundary) -> Pause Compaction (<=0.22s) -> Emotion Arc FX
    rate_pct = int(round((speed - 1.0) * 100))
    rate_str = f"{rate_pct:+d}%"
    word_events: list[tuple[str, float, float]] = []
    edge_ok = False
    for _ in range(2):
        try:
            communicate = edge_tts.Communicate(
                full_text,
                voice_name,
                rate=rate_str,
                boundary="WordBoundary",
            )
            word_events = []
            with open(out_mp3, "wb") as f:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        st = chunk["offset"] / 10_000_000.0
                        dur = chunk["duration"] / 10_000_000.0
                        word_events.append((chunk.get("text", ""), st, st + dur))
            if out_mp3.exists() and out_mp3.stat().st_size > 500:
                edge_ok = True
                break
        except Exception:
            await asyncio.sleep(0.5)

    if edge_ok:
        # Compact ALL silences > 0.22s down to ~140ms BEFORE applying per-emotion prosody
        comp_dur, cut_spans = await asyncio.to_thread(_compact_voice_pauses, out_mp3, 0.22, 0.14)
        chars, starts, ends = [], [], []
        for w, st, en in word_events:
            if not w:
                continue
            r_st = _remap_timestamp(st, cut_spans)
            r_en = max(r_st + 0.02, _remap_timestamp(en, cut_spans))
            step = max(0.01, (r_en - r_st) / len(w))
            for i, ch in enumerate(w):
                chars.append(ch)
                starts.append(r_st + i * step)
                ends.append(r_st + (i + 1) * step)
        aligned_raw = _align_beats_from_chars(beats, chars, starts, ends, comp_dur, text_key=text_key)

        # Apply expressive per-emotion pitch/tempo dynamics across arcs, keeping beat alignment exact
        total_dur, aligned_beats = await asyncio.to_thread(_apply_emotion_arc_prosody, out_mp3, aligned_raw, pitch, 1.0)
        log_activity("Mika", f"Voiceover ready ({total_dur:.1f}s continuous expressive Hinglish via {voice_name})")
        return {
            "provider": f"hinglish_expressive ({voice_name}, pitch={pitch:+.1f})",
            "audio_path": str(out_mp3),
            "duration_sec": total_dur,
            "aligned_beats": aligned_beats,
        }

    # Backup gTTS Hinglish (Indian English co.in for Roman Hinglish)
    roman_text = " ".join(
        _clean_segment_for_flow((b.get("spoken_text_roman") or b.get("spoken_text") or "").strip(), i == len(beats) - 1)
        for i, b in enumerate(beats)
    ).strip()
    await asyncio.to_thread(lambda: gTTS(text=roman_text, lang="en", tld="co.in", slow=False).save(str(out_mp3)))
    comp_dur, _ = await asyncio.to_thread(_compact_voice_pauses, out_mp3, 0.22, 0.14)
    aligned = _align_beats_from_chars(beats, [], [], [], comp_dur, text_key="spoken_text_roman")
    total_dur, aligned = await asyncio.to_thread(_apply_emotion_arc_prosody, out_mp3, aligned, pitch, speed)
    return {
        "provider": "gtts_hinglish_backup",
        "audio_path": str(out_mp3),
        "duration_sec": total_dur,
        "aligned_beats": aligned,
    }


async def generate_voice_preview() -> Path:
    """Generate a quick expressive Hinglish Voice Changer preview clip."""
    sample_script = {
        "beats": [
            {
                "spoken_text": "Guys kya aapko pata hai ki Minecraft mein Ghast hamesha rota kyun hai?!",
                "spoken_text_roman": "Guys kya aapko pata hai ki Minecraft mein Ghast hamesha rota kyun hai?!",
                "emotion": "curious",
            },
            {
                "spoken_text": "Sach toh ye hai ki ye secret sunke aap shocked ho jaoge!",
                "spoken_text_roman": "Sach toh ye hai ki ye secret sunke aap shocked ho jaoge!",
                "emotion": "shocked",
            },
        ]
    }
    res = await synthesize_voiceover("_voice_preview", sample_script, allow_fallback_tts=True)
    preview_path = TEMP_DIR / "voice_preview.mp3"
    shutil.copy2(res["audio_path"], preview_path)
    return preview_path
