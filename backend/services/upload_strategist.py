"""Atlas: Dedicated YouTube Publisher, SEO Strategist & Audience Active-Time Scheduler."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any
from zoneinfo import ZoneInfo

from backend.db import (
    get_conn,
    get_kairo_directives,
    get_setting,
    log_activity,
    record_agent_memory,
    set_setting,
    update_agent_state,
    utc_now,
)
from backend.services.connectors import get_connector_with_secrets
from backend.services.hr_director import get_expert_prompt_brief, roam_and_audit_employee
from backend.services.llm_router import generate_json
from backend.services.minecraft_taxonomy import extract_minecraft_subjects
from backend.services.youtube_publisher import list_my_youtube_videos_full, publish_project_to_youtube

ATLAS_WINDOWS_KEY = "atlas_audience_windows_json"

# Baseline prime-time viewing weights by local hour (especially strong for Minecraft Shorts viewers)
_COUNTRY_PRIME_HOURS: dict[str, dict[int, float]] = {
    "IN": {
        11: 0.55, 12: 0.72, 13: 0.78, 14: 0.74, 15: 0.70,
        16: 0.84, 17: 0.92, 18: 0.98, 19: 1.00, 20: 0.96, 21: 0.88, 22: 0.76, 23: 0.52,
    },
    "US": {
        11: 0.58, 12: 0.70, 13: 0.72, 14: 0.75, 15: 0.86,
        16: 0.94, 17: 0.98, 18: 1.00, 19: 0.95, 20: 0.90, 21: 0.82, 22: 0.65,
    },
    "DEFAULT": {
        12: 0.72, 13: 0.75, 14: 0.72, 15: 0.74,
        16: 0.85, 17: 0.92, 18: 0.98, 19: 1.00, 20: 0.95, 21: 0.86, 22: 0.72,
    },
}


def _safe_zoneinfo(tz_name: str | None) -> tuple[str, ZoneInfo]:
    name = (tz_name or "").strip() or "Asia/Kolkata"
    try:
        return name, ZoneInfo(name)
    except Exception:
        return "Asia/Kolkata", ZoneInfo("Asia/Kolkata")


def _fmt_hour_range(start_hr: int, end_hr: int) -> str:
    def _h(h: int) -> str:
        h = h % 24
        ampm = "AM" if h < 12 else "PM"
        h12 = 12 if (h % 12 == 0) else (h % 12)
        return f"{h12:02d}:00 {ampm}"

    return f"{_h(start_hr)} - {_h(end_hr)}"


def _parse_video_hour_local(video: dict[str, Any], tz: ZoneInfo) -> int | None:
    for key in ("published_at", "publishedAt"):
        raw = str(video.get(key) or "").strip()
        if raw and ("T" in raw or ":" in raw):
            try:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(tz).hour
            except Exception:
                pass
    return None


def _ensure_future_utc_iso(candidate_iso: str | None, min_lead_minutes: int = 22) -> str:
    now_utc = datetime.now(timezone.utc)
    min_dt = now_utc + timedelta(minutes=min_lead_minutes)
    if candidate_iso:
        try:
            dt = datetime.fromisoformat(str(candidate_iso).strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt_utc = dt.astimezone(timezone.utc)
            if dt_utc >= min_dt:
                return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    fallback_dt = (now_utc + timedelta(minutes=max(30, min_lead_minutes))).replace(second=0, microsecond=0)
    return fallback_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_cached_audience_windows() -> dict[str, Any] | None:
    raw = get_setting(ATLAS_WINDOWS_KEY, "")
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not data.get("peak_windows"):
            return None
        # Re-evaluate live clock status on every read using cached best hours!
        tz_name, tz = _safe_zoneinfo(data.get("timezone"))
        now_local = datetime.now(tz)
        best_hours = [int(h) for h in (data.get("best_hours") or [18, 19, 20, 17, 21])]
        hourly_scores = data.get("hourly_scores") or {}
        cur_hr = now_local.hour
        top_hours = set(best_hours[:5])
        is_active = (cur_hr in top_hours) or (
            float(hourly_scores.get(str(cur_hr), 0)) >= 0.78 and 9 <= cur_hr <= 23
        )
        next_utc_iso, next_local_label = _compute_next_peak_slot(now_local, tz, best_hours)
        data["timezone"] = tz_name
        data["current_local_time"] = now_local.strftime("%I:%M %p %Z")
        data["is_audience_active_now"] = bool(is_active)
        data["recommended_mode"] = "public" if is_active else "scheduled"
        data["next_peak_utc_iso"] = next_utc_iso
        data["next_peak_local_label"] = next_local_label
        data["active_reason"] = (
            f"Audience is ACTIVE right now ({now_local.strftime('%I:%M %p')}) inside peak Shorts window -> Public upload recommended."
            if is_active
            else f"Current hour ({now_local.strftime('%I:%M %p')}) is off-peak -> Schedule at {next_local_label} for maximum initial push."
        )
        return data
    except Exception:
        return None


def _compute_next_peak_slot(now_local: datetime, tz: ZoneInfo, best_hours: list[int]) -> tuple[str, str]:
    """Find the earliest future peak hour slot >= 25 minutes from now."""
    min_local = now_local + timedelta(minutes=25)
    sorted_best = [int(h) % 24 for h in (best_hours or [19, 18, 20, 17, 13])]
    candidates: list[datetime] = []

    for day_offset in (0, 1):
        day_base = (now_local + timedelta(days=day_offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        for rank, hr in enumerate(sorted_best[:5]):
            # Prefer :00 or :15 near top rank so upload goes live right as prime hour begins
            minute = 15 if rank == 0 else 0
            slot = day_base.replace(hour=hr, minute=minute)
            if slot >= min_local:
                candidates.append((rank, slot))

    if candidates:
        # Pick earliest chronological window among top peak slots; prefer today if close, otherwise rank-0 tomorrow
        candidates.sort(key=lambda item: (item[1].date(), item[0], item[1]))
        chosen = candidates[0][1]
    else:
        chosen = (min_local + timedelta(minutes=15)).replace(second=0, microsecond=0)

    chosen_utc = chosen.astimezone(timezone.utc)
    return chosen_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), chosen.strftime("%d %b, %I:%M %p %Z")


async def analyze_channel_audience_active_windows(force_refresh: bool = False) -> dict[str, Any]:
    """Analyze channel upload performance hours, viewer geography & local time to detect peak active windows."""
    if not force_refresh:
        cached = get_cached_audience_windows()
        if cached:
            ts_raw = str(cached.get("analyzed_at") or "")
            try:
                dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc) - dt).total_seconds() < 1200:
                    return cached
            except Exception:
                pass

    with get_conn() as conn:
        sched = conn.execute("SELECT timezone FROM schedule_config WHERE id = 'daily'").fetchone()
        mine_row = conn.execute("SELECT title, videos_json, analytics_summary_json FROM channels WHERE role = 'mine' LIMIT 1").fetchone()
        ex_row = conn.execute("SELECT videos_json FROM channels WHERE role = 'example' LIMIT 1").fetchone()

    tz_name, tz = _safe_zoneinfo(sched["timezone"] if sched else "Asia/Kolkata")
    videos: list[dict[str, Any]] = []
    audience_data: dict[str, Any] = {}
    ch_title = (mine_row["title"] if mine_row else "") or "My YouTube Channel"

    yt = get_connector_with_secrets("youtube")
    has_oauth = bool(yt and yt["_secrets"].get("oauth_token_json"))
    if has_oauth:
        try:
            bundle = await list_my_youtube_videos_full(max_results=50)
            if bundle.get("videos"):
                videos = list(bundle["videos"])
            if bundle.get("audience"):
                audience_data = dict(bundle["audience"])
            if bundle.get("channel") and bundle["channel"].get("title"):
                ch_title = str(bundle["channel"]["title"])
        except Exception:
            pass

    if not videos and mine_row:
        try:
            videos = json.loads(mine_row["videos_json"] or "[]")
        except Exception:
            videos = []

    if not videos and ex_row:
        try:
            videos = json.loads(ex_row["videos_json"] or "[]")
        except Exception:
            videos = []

    # Determine primary audience country from OAuth Analytics or timezone default
    primary_country = "IN" if "kolkata" in tz_name.lower() or "calcutta" in tz_name.lower() else "US"
    countries = audience_data.get("countries") or []
    if isinstance(countries, list) and countries:
        top_c = countries[0]
        if isinstance(top_c, (list, tuple)) and top_c:
            code = str(top_c[0]).upper()
            if code in _COUNTRY_PRIME_HOURS:
                primary_country = code
        elif isinstance(top_c, dict) and top_c.get("country"):
            code = str(top_c["country"]).upper()
            if code in _COUNTRY_PRIME_HOURS:
                primary_country = code

    baseline = _COUNTRY_PRIME_HOURS.get(primary_country, _COUNTRY_PRIME_HOURS["DEFAULT"])
    hour_weights: dict[int, float] = {h: baseline.get(h, 0.25) for h in range(24)}

    # Incorporate actual channel upload-time -> view/engagement performance
    parsed_count = 0
    raw_perf_by_hour: dict[int, float] = {h: 0.0 for h in range(24)}
    for v in videos:
        hr = _parse_video_hour_local(v, tz)
        if hr is None:
            continue
        parsed_count += 1
        views = max(0, int(v.get("views") or 0))
        likes = max(0, int(v.get("likes") or 0))
        comments = max(0, int(v.get("comments") or 0))
        eng_weight = 50.0 + float(views) + likes * 12.0 + comments * 25.0
        raw_perf_by_hour[hr] += eng_weight
        # Spread slight neighbor glow (+-1h) so nearby upload windows benefit smoothly
        raw_perf_by_hour[(hr - 1) % 24] += eng_weight * 0.35
        raw_perf_by_hour[(hr + 1) % 24] += eng_weight * 0.35

    max_perf = max(raw_perf_by_hour.values()) if parsed_count > 0 else 0.0
    if max_perf > 0.0:
        for h in range(24):
            perf_norm = raw_perf_by_hour[h] / max_perf
            # Blend channel history (55%) + regional Minecraft audience baseline (45%)
            hour_weights[h] = round(0.55 * perf_norm + 0.45 * hour_weights[h], 3)

    ranked_hours = sorted(range(24), key=lambda h: hour_weights[h], reverse=True)
    # Keep top viable hours and always provide at least 6 top hours across peak windows
    viable_hours = [h for h in ranked_hours if hour_weights[h] >= 0.41]
    for h in ranked_hours:
        if h not in viable_hours:
            viable_hours.append(h)
        if len(viable_hours) >= 6:
            break

    # Build top 3 2-hour active windows
    peak_windows: list[str] = []
    seen_starts: set[int] = set()
    for h in viable_hours:
        win_start = (h // 2) * 2
        if win_start not in seen_starts:
            seen_starts.add(win_start)
            peak_windows.append(_fmt_hour_range(win_start, win_start + 2))
        if len(peak_windows) >= 3:
            break

    now_local = datetime.now(tz)
    cur_hr = now_local.hour
    top_hours = set(viable_hours[:5])
    is_active = (cur_hr in top_hours) or (hour_weights.get(cur_hr, 0.0) >= 0.78 and 9 <= cur_hr <= 23)
    next_utc_iso, next_local_label = _compute_next_peak_slot(now_local, tz, viable_hours)

    result = {
        "analyzed_at": utc_now(),
        "channel_title": ch_title,
        "timezone": tz_name,
        "primary_country": primary_country,
        "analyzed_videos": len(videos),
        "timestamped_videos": parsed_count,
        "peak_windows": peak_windows,
        "best_hours": viable_hours[:6],
        "hourly_scores": {str(h): round(hour_weights[h], 3) for h in range(24)},
        "current_local_time": now_local.strftime("%I:%M %p %Z"),
        "is_audience_active_now": bool(is_active),
        "recommended_mode": "public" if is_active else "scheduled",
        "next_peak_utc_iso": next_utc_iso,
        "next_peak_local_label": next_local_label,
        "active_reason": (
            f"Audience is ACTIVE right now ({now_local.strftime('%I:%M %p')}) inside peak Shorts window -> Public upload recommended."
            if is_active
            else f"Current hour ({now_local.strftime('%I:%M %p')}) is off-peak -> Schedule at {next_local_label} for maximum initial push."
        ),
    }
    set_setting(ATLAS_WINDOWS_KEY, json.dumps(result, ensure_ascii=False))
    return result


def _clean_tags(raw_tags: Any, fallback_tags: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for t in (raw_tags or []) + fallback_tags:
        clean = re.sub(r"^[#\s]+", "", str(t or "").strip())
        clean = re.sub(r"\s+", " ", clean)
        if not clean or len(clean) > 40:
            continue
        low = clean.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(clean)
        if len(out) >= 15:
            break
    return out


async def prepare_upload_strategy(project_id: str, force_audience_refresh: bool = False) -> dict[str, Any]:
    """Atlas analyzes approved Short script, entities, channel winners & audience active time to build upload SEO + schedule."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        mine_row = conn.execute("SELECT title, videos_json, analytics_summary_json FROM channels WHERE role = 'mine' LIMIT 1").fetchone()
    if not row:
        raise ValueError(f"Project {project_id} not found")

    update_agent_state(
        "Atlas",
        status_text=f"Analyzing SEO & audience peak for \"{row['title'][:22]}...\"",
        badge_text="SEO Audit",
        progress=35,
        target_zone="director",
        carrying="tape",
    )

    script = json.loads(row["script_json"] or "{}")
    beats = json.loads(row["matched_beats_json"] or "[]")
    full_text = " ".join(
        [
            str(row["title"] or ""),
            str(row["topic"] or ""),
            str(row["category"] or ""),
            str(script.get("hook") or ""),
            str(script.get("full_spoken_text") or ""),
            " ".join(str(b.get("spoken_text") or "") for b in beats),
        ]
    )
    mc_subjects = extract_minecraft_subjects(full_text)
    entity_names = [s["label"] for s in mc_subjects[:8]]
    entity_ids = [s["id"].replace("_", " ") for s in mc_subjects[:8]]

    audience = await analyze_channel_audience_active_windows(force_refresh=force_audience_refresh)
    update_agent_state(
        "Atlas",
        status_text="Crafting high-CTR SEO title, tags & keywords...",
        badge_text="Optimizing",
        progress=70,
        target_zone="publisher",
        carrying="tape",
    )

    top_channel_titles: list[str] = []
    if mine_row:
        try:
            summary = json.loads(mine_row["analytics_summary_json"] or "{}")
            top_channel_titles = [str(v.get("title", "")) for v in (summary.get("top_videos") or [])[:5] if v.get("title")]
        except Exception:
            pass
    kairo = get_kairo_directives()
    expert_brief = get_expert_prompt_brief("Atlas")

    base_tags = [
        "minecraft",
        "minecraft hindi",
        "minecraft shorts",
        "minecraft facts",
        "minecraft lore" if "lore" in str(row["category"]).lower() else "minecraft mystery",
        *[e.lower() for e in entity_ids],
        "hindi gaming shorts",
        "minecraft secrets",
    ]

    llm_data: dict[str, Any] = {}
    try:
        prompt = f"""{expert_brief}

You are Atlas, Lead YouTube Shorts SEO Strategist & Publisher.
Analyze this approved Short and generate high-CTR YouTube metadata tailored for Hinglish/Hindi Minecraft Shorts viewers:

Project Title: {row['title']}
Topic: {row['topic']}
Niche/Category: {row['category']}
Duration: {float(row['duration_sec'] or 0):.1f}s
Detected Minecraft Entities/Structures: {json.dumps(entity_names, ensure_ascii=False)}
Script Hook: {script.get('hook', '')}
Full Spoken Hinglish Script: {str(script.get('full_spoken_text') or '')[:900]}
Channel Top Winners: {json.dumps(top_channel_titles, ensure_ascii=False)}
Kairo Winning Patterns: {json.dumps(kairo.get('winning_patterns', []), ensure_ascii=False)}
Audience Active Windows ({audience.get('timezone')}): {', '.join(audience.get('peak_windows', []))}

Return STRICT JSON ONLY with these exact keys:
- seo_title: punchy curiosity-gap YouTube Shorts title <= 92 characters, including `#Shorts` once at the end and key Minecraft entity names
- seo_description: 4-5 line engaging Hinglish/English description summarizing the mystery/story, asking viewers a comment question, plus relevant hashtags (#Minecraft #MinecraftHindi #MinecraftShorts #Shorts)
- seo_tags: list of 12-15 high-intent search tags (NO '#' prefix inside array items)
- seo_keywords: list of 5-7 long-tail YouTube search phrases viewers type
- seo_reasoning: 1-2 sentences explaining your SEO choices and timing recommendation"""

        llm_data = await generate_json(prompt, system_prompt="Return strictly valid JSON.", temperature=0.4, timeout_sec=30.0)
        if not isinstance(llm_data, dict):
            llm_data = {}
    except Exception:
        llm_data = {}

    raw_title = str(llm_data.get("seo_title") or "").strip()
    if not raw_title:
        clean_base = re.sub(r"\s*#shorts\b", "", str(row["title"] or ""), flags=re.IGNORECASE).strip()
        raw_title = f"{clean_base[:82].strip()} #Shorts"
    if "#shorts" not in raw_title.lower():
        raw_title = f"{raw_title[:88].strip()} #Shorts"
    if len(raw_title) > 98:
        raw_title = f"{raw_title[:89].strip()} #Shorts"

    raw_desc = str(llm_data.get("seo_description") or "").strip()
    if not raw_desc:
        ent_line = f"Featured: {', '.join(entity_names[:5])}\n" if entity_names else ""
        hashtag_entities = " ".join(f"#{re.sub(r'[^A-Za-z0-9]', '', e)}" for e in entity_names[:4])
        raw_desc = (
            f"{row['title']} — Kya aapko Minecraft ka ye secret pata tha?\n"
            f"{ent_line}"
            f"Comment mein batao apna favourite moment aur daily Minecraft Shorts ke liye Subscribe karo!\n\n"
            f"#Minecraft #MinecraftHindi #MinecraftShorts #MinecraftFacts #Shorts {hashtag_entities}"
        ).strip()

    tags = _clean_tags(llm_data.get("seo_tags"), base_tags)
    keywords = [str(k).strip() for k in (llm_data.get("seo_keywords") or []) if str(k).strip()][:8]
    if not keywords:
        keywords = [
            f"minecraft {entity_ids[0]} mystery hindi" if entity_ids else "minecraft mystery hindi",
            f"{row['category'].lower()} minecraft shorts",
            "minecraft hindi facts shorts",
            "catkincraft style minecraft video",
        ]

    reasoning = str(llm_data.get("seo_reasoning") or "").strip() or (
        f"Title focuses curiosity on {', '.join(entity_names[:2]) or row['topic'][:35]} with {len(tags)} targeted search tags. "
        f"{audience['active_reason']}"
    )

    strategy = {
        "analyzed_at": utc_now(),
        "seo_title": raw_title,
        "seo_description": raw_desc,
        "seo_tags": tags,
        "seo_keywords": keywords,
        "detected_entities": entity_names,
        "seo_reasoning": reasoning,
        "audience": audience,
    }

    with get_conn() as conn:
        conn.execute(
            "UPDATE projects SET seo_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(strategy, ensure_ascii=False), utc_now(), project_id),
        )

    peak_lbl = str(audience.get("next_peak_local_label") or "Next Peak")
    is_now = bool(audience.get("is_audience_active_now"))
    update_agent_state(
        "Atlas",
        status_text=f"SEO ready · {'Active Now -> Public' if is_now else f'Peak @ {peak_lbl}'}",
        badge_text="Active Now" if is_now else "Scheduled Peak",
        progress=100,
        target_zone="publisher",
        carrying="",
    )
    log_activity(
        "Atlas",
        f"Atlas analyzed SEO ({len(tags)} tags) & audience timing -> {'Public Now' if is_now else f'Schedule {peak_lbl}'}",
        project_id=project_id,
    )
    return strategy


async def atlas_publish_approved_project(
    project_id: str,
    mode: str = "auto",
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    publish_at_iso: str | None = None,
    force_reanalyze: bool = False,
) -> dict[str, Any]:
    """Atlas takes an approved Short, optimizes/applies SEO + active-time schedule, and uploads to YouTube."""
    with get_conn() as conn:
        row = conn.execute("SELECT id, title, seo_json, video_path FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not row:
        raise ValueError(f"Project {project_id} not found")

    existing_seo: dict[str, Any] = {}
    try:
        existing_seo = json.loads(row["seo_json"] or "{}")
    except Exception:
        existing_seo = {}

    if force_reanalyze or not existing_seo.get("seo_title"):
        strategy = await prepare_upload_strategy(project_id, force_audience_refresh=force_reanalyze)
    else:
        # Refresh timing decision against current wall clock
        audience = await analyze_channel_audience_active_windows(force_refresh=False)
        strategy = {**existing_seo, "audience": audience}

    final_title = (title or "").strip() or str(strategy.get("seo_title") or row["title"])[:98]
    final_desc = (description or "").strip() or str(strategy.get("seo_description") or "")
    final_tags = _clean_tags(tags, strategy.get("seo_tags") or []) if tags is not None else list(strategy.get("seo_tags") or [])
    audience = strategy["audience"]

    norm_mode = (mode or "auto").strip().lower()
    if norm_mode == "public":
        privacy_status = "public"
        effective_publish_at = None
        timing_note = f"Immediate Public upload chosen by user ({audience['current_local_time']})"
    elif norm_mode == "scheduled":
        privacy_status = "private"
        effective_publish_at = _ensure_future_utc_iso(publish_at_iso or audience.get("next_peak_utc_iso"))
        timing_note = f"Scheduled for peak audience window ({audience.get('next_peak_local_label')})"
    else:
        # Atlas Auto Timing based on channel audience active windows
        if audience.get("is_audience_active_now"):
            privacy_status = "public"
            effective_publish_at = None
            timing_note = f"Auto -> Published PUBLIC immediately (audience active right now at {audience['current_local_time']})"
        else:
            privacy_status = "private"
            effective_publish_at = _ensure_future_utc_iso(audience.get("next_peak_utc_iso"))
            timing_note = f"Auto -> Scheduled for peak active window {audience.get('next_peak_local_label')}"

    # Persist refined metadata if user edited fields in modal
    updated_strategy = {
        **strategy,
        "seo_title": final_title,
        "seo_description": final_desc,
        "seo_tags": final_tags,
        "last_timing_decision": timing_note,
    }
    with get_conn() as conn:
        conn.execute(
            "UPDATE projects SET seo_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(updated_strategy, ensure_ascii=False), utc_now(), project_id),
        )

    update_agent_state(
        "Atlas",
        status_text=f"Uploading \"{final_title[:24]}...\" to YouTube",
        badge_text="Uploading YT",
        progress=65,
        target_zone="publisher",
        carrying="tape",
    )

    try:
        pub = await publish_project_to_youtube(
            project_id,
            privacy_status=privacy_status,
            publish_at_iso=effective_publish_at,
            title_override=final_title,
            description_override=final_desc,
            tags_override=final_tags,
            by_agent="Atlas",
        )
        record_agent_memory(
            "Atlas",
            "youtube_publish",
            f"Published with SEO title ({len(final_title)} chars), {len(final_tags)} tags & active-time logic ({timing_note}).",
            avoid_text="Never upload without entity tags or active-window verification.",
            win_text=f"{final_title} -> {timing_note}",
            mastery_score=93.0,
            source="atlas_auto",
        )
        await roam_and_audit_employee(
            "Atlas",
            f"Uploaded '{final_title[:45]}' ({timing_note})",
            passed=True,
            project_id=project_id,
        )
        update_agent_state(
            "Atlas",
            status_text=f"Uploaded! {pub.get('status', '').upper()} -> {pub.get('youtube_video_id', '')}",
            badge_text="Scheduled" if pub.get("status") == "scheduled" else "Live on YT",
            progress=100,
            target_zone="publisher",
            carrying="",
        )
        return {
            **pub,
            "mode_used": norm_mode,
            "timing_note": timing_note,
            "seo": updated_strategy,
        }
    except Exception as exc:
        update_agent_state(
            "Atlas",
            status_text="Ready to optimize SEO & publish on active time",
            badge_text="SEO & Timing",
            progress=0,
            target_zone="publisher",
            carrying="",
        )
        log_activity("Atlas", f"Atlas upload failed: {exc}", level="error", project_id=project_id)
        raise
