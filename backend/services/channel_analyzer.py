"""YouTube Channel Analyzer (My Channel + @catkincraft Reference) & Nova Topic Researcher."""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from collections import Counter
from typing import Any

import httpx

from backend.config import NODE_BIN
from backend.db import (
    get_conn,
    get_kairo_directives,
    get_rejection_lessons,
    log_activity,
    record_agent_memory,
    update_agent_state,
    utc_now,
)
from backend.services.connectors import get_connector_with_secrets
from backend.services.hr_director import get_expert_prompt_brief
from backend.services.llm_router import generate_json
from backend.services.youtuber_filter import (
    NO_YOUTUBER_PROMPT_RULE,
    filter_topics_no_youtubers,
    sanitize_reference_titles,
)


def _normalize_yt_url(url_or_handle: str) -> str:
    s = url_or_handle.strip()
    if not s:
        return ""
    if s.startswith("http://") or s.startswith("https://"):
        return s.split("?")[0].rstrip("/")
    if s.startswith("@"):
        return f"https://www.youtube.com/{s}"
    if s.startswith("UC"):
        return f"https://www.youtube.com/channel/{s}"
    return f"https://www.youtube.com/@{s}"


def _parse_view_text(text: str) -> int:
    s = text.lower().replace(",", "").strip()
    m = re.search(r"([\d.]+)\s*(million|m|thousand|k|billion|b)?", s)
    if not m:
        return 0
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in ("million", "m"):
        return int(num * 1_000_000)
    if unit in ("thousand", "k"):
        return int(num * 1_000)
    if unit in ("billion", "b"):
        return int(num * 1_000_000_000)
    return int(num)


async def _scrape_channel_public(url_or_handle: str, max_videos: int = 60) -> dict[str, Any]:
    """Fetch public channel metadata and full recent videos/shorts via HTML + yt-dlp."""
    base_url = _normalize_yt_url(url_or_handle)
    if not base_url:
        raise ValueError("Channel URL or @handle is empty.")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    }
    videos: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    channel_id = ""
    title = ""
    description = ""

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        for tab in ("/shorts", "/videos"):
            try:
                r = await client.get(f"{base_url}{tab}", headers=headers)
                if r.status_code != 200:
                    continue
                html = r.text
                if not channel_id:
                    cid_m = re.search(r'"externalId":"(UC[^"]+)"', html)
                    if cid_m:
                        channel_id = cid_m.group(1)
                m = re.search(r"var ytInitialData = (\{.*?\});</script>", html)
                if not m:
                    continue
                data = json.loads(m.group(1))
                meta = data.get("metadata", {}).get("channelMetadataRenderer", {})
                if not title:
                    title = meta.get("title", "")
                if not description:
                    description = meta.get("description", "")

                raw = json.dumps(data)
                # Shorts accessibility labels + videoId
                pairs = re.findall(
                    r'"accessibilityText":\s*"([^"]+- play Short)"[^}]*?"onTap":.*?"videoId":\s*"([a-zA-Z0-9_-]{11})"',
                    raw,
                )
                for label, vid in pairs:
                    if vid in seen_ids:
                        continue
                    seen_ids.add(vid)
                    clean = label.replace(" - play Short", "")
                    parts = clean.rsplit(",", 1)
                    vtitle = parts[0].strip()
                    views = _parse_view_text(parts[1]) if len(parts) > 1 else 0
                    videos.append({
                        "video_id": vid,
                        "title": vtitle,
                        "views": views,
                        "format": "short",
                        "url": f"https://www.youtube.com/shorts/{vid}",
                    })
            except Exception:
                continue

    # Also run yt-dlp flat-playlist on /videos & /shorts to catch standard long-form videos & durations
    def _run_ytdlp(tab_url: str) -> list[dict[str, Any]]:
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--js-runtimes", f"node:{NODE_BIN}",
            "--flat-playlist", "--dump-single-json",
            "--playlist-end", str(max_videos),
            tab_url,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=35)
        if proc.returncode != 0 or not proc.stdout.strip():
            return []
        try:
            payload = json.loads(proc.stdout)
        except Exception:
            return []
        out = []
        for entry in payload.get("entries", []) or []:
            vid = entry.get("id")
            if not vid:
                continue
            dur = entry.get("duration") or 0
            out.append({
                "video_id": vid,
                "title": entry.get("title") or "",
                "views": int(entry.get("view_count") or 0),
                "duration_sec": float(dur),
                "format": "short" if (dur and dur <= 65) or "/shorts/" in (entry.get("url") or "") else "video",
                "url": f"https://www.youtube.com/watch?v={vid}",
            })
        return out

    for tab in ("/videos", "/shorts"):
        try:
            entries = await asyncio.to_thread(_run_ytdlp, f"{base_url}{tab}")
            for e in entries:
                vid = e["video_id"]
                if vid in seen_ids:
                    # Enrich existing entry with duration if missing
                    for existing in videos:
                        if existing["video_id"] == vid and not existing.get("duration_sec"):
                            existing["duration_sec"] = e.get("duration_sec", 0)
                    continue
                seen_ids.add(vid)
                videos.append(e)
        except Exception:
            pass

    return {
        "url_or_handle": base_url,
        "channel_id": channel_id,
        "title": title or url_or_handle,
        "description": description,
        "videos": videos[:max_videos],
    }


def _fetch_my_channel_via_oauth() -> dict[str, Any] | None:
    """If YouTube OAuth is connected, fetch complete channel videos + YouTube Analytics metrics."""
    yt = get_connector_with_secrets("youtube")
    if not yt or not yt["_secrets"].get("oauth_token_json"):
        return None

    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    token_info = json.loads(yt["_secrets"]["oauth_token_json"])
    creds = Credentials.from_authorized_user_info(token_info)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())

    youtube = build("youtube", "v3", credentials=creds)
    ch_resp = youtube.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()
    items = ch_resp.get("items", [])
    if not items:
        return None
    ch = items[0]
    snippet = ch["snippet"]
    stats = ch["statistics"]
    uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    video_ids: list[str] = []
    next_token = None
    while len(video_ids) < 100:
        pl_resp = youtube.playlistItems().list(
            part="contentDetails", playlistId=uploads_pl, maxResults=50, pageToken=next_token
        ).execute()
        for it in pl_resp.get("items", []):
            video_ids.append(it["contentDetails"]["videoId"])
        next_token = pl_resp.get("nextPageToken")
        if not next_token:
            break

    videos: list[dict[str, Any]] = []
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        v_resp = youtube.videos().list(part="snippet,statistics,contentDetails", id=",".join(batch)).execute()
        for v in v_resp.get("items", []):
            vs = v.get("statistics", {})
            vsn = v.get("snippet", {})
            dur_iso = v.get("contentDetails", {}).get("duration", "")
            videos.append({
                "video_id": v["id"],
                "title": vsn.get("title", ""),
                "published_at": vsn.get("publishedAt", ""),
                "views": int(vs.get("viewCount", 0)),
                "likes": int(vs.get("likeCount", 0)),
                "comments": int(vs.get("commentCount", 0)),
                "duration_iso": dur_iso,
                "tags": vsn.get("tags", []),
                "url": f"https://www.youtube.com/watch?v={v['id']}",
            })

    # Try YouTube Analytics API if scope granted
    analytics_summary: dict[str, Any] = {}
    try:
        yt_analytics = build("youtubeAnalytics", "v2", credentials=creds)
        report = yt_analytics.reports().query(
            ids="channel==MINE",
            startDate="2025-01-01",
            endDate="2026-12-31",
            metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained",
            dimensions="video",
            maxResults=50,
            sort="-views",
        ).execute()
        col_names = [c["name"] for c in report.get("columnHeaders", [])]
        perf_by_vid = {}
        for row in report.get("rows", []):
            rec = dict(zip(col_names, row))
            perf_by_vid[rec.get("video")] = rec
        for v in videos:
            if v["video_id"] in perf_by_vid:
                p = perf_by_vid[v["video_id"]]
                v["avg_view_duration_sec"] = p.get("averageViewDuration", 0)
                v["avg_view_percentage"] = p.get("averageViewPercentage", 0)
                v["subscribers_gained"] = p.get("subscribersGained", 0)
        analytics_summary["analytics_connected"] = True
    except Exception:
        analytics_summary["analytics_connected"] = False

    return {
        "channel_id": ch["id"],
        "title": snippet.get("title", ""),
        "description": snippet.get("description", ""),
        "subscriber_count": int(stats.get("subscriberCount", 0)),
        "video_count": int(stats.get("videoCount", 0)),
        "videos": videos,
        "analytics_summary": analytics_summary,
    }


def _compute_stats_summary(videos: list[dict[str, Any]]) -> dict[str, Any]:
    if not videos:
        return {"total_videos": 0, "avg_views": 0, "median_views": 0, "top_videos": [], "weak_videos": [], "common_keywords": []}
    sorted_v = sorted(videos, key=lambda x: x.get("views", 0), reverse=True)
    views_list = [v.get("views", 0) for v in sorted_v]
    avg_views = int(sum(views_list) / len(views_list))
    median_views = views_list[len(views_list) // 2]

    words: Counter[str] = Counter()
    stop = {"the", "a", "in", "of", "to", "is", "and", "on", "for", "with", "that", "this", "it", "my"}
    for v in sorted_v[:20]:
        for w in re.findall(r"[a-zA-Z\u0900-\u097F]{3,}", v.get("title", "").lower()):
            if w not in stop:
                words[w] += 1

    return {
        "total_videos": len(videos),
        "total_views": sum(views_list),
        "avg_views": avg_views,
        "median_views": median_views,
        "top_videos": sorted_v[:8],
        "weak_videos": sorted_v[-5:] if len(sorted_v) > 5 else [],
        "common_keywords": [w for w, _ in words.most_common(12)],
    }


async def analyze_channel(role: str, url_or_handle: str = "") -> dict[str, Any]:
    """Analyze either user's own channel ('mine') or the example channel ('example')."""
    update_agent_state("Nova", status_text=f"Analyzing {role} YouTube channel...", progress=25)
    data: dict[str, Any] | None = None

    if role == "mine":
        try:
            data = await asyncio.to_thread(_fetch_my_channel_via_oauth)
        except Exception:
            data = None
        if not data:
            yt = get_connector_with_secrets("youtube")
            target = url_or_handle or (yt or {}).get("config", {}).get("channel_url", "")
            if not target:
                raise ValueError("Please enter your YouTube channel URL/@handle or connect YouTube OAuth first.")
            data = await _scrape_channel_public(target)
    else:
        target = url_or_handle or "https://www.youtube.com/@catkincraft"
        data = await _scrape_channel_public(target)

    videos = data.get("videos", [])
    summary = _compute_stats_summary(videos)
    if data.get("analytics_summary"):
        summary.update(data["analytics_summary"])

    # Distill AI Style Blueprint if an LLM is connected
    blueprint: dict[str, Any] = {}
    if role == "example" and videos:
        try:
            top_titles = [f"{v['title']} ({v.get('views', 0):,} views)" for v in summary["top_videos"][:12]]
            prompt = (
                f"Analyze this YouTube channel ({data.get('title')}) whose videos we want to recreate in HINDI:\n"
                f"Channel description: {data.get('description', '')}\n"
                f"Top performing titles:\n" + "\n".join(f"- {t}" for t in top_titles) + "\n\n"
                "Return JSON with keys:\n"
                "- format: string\n"
                "- niche_themes: list of 5 strings\n"
                "- hook_formula: string (how to open first 3 seconds in Hindi)\n"
                "- pacing_rules: string\n"
                "- visual_overlay_style: string\n"
                "- title_formula_hindi: string\n"
                "- top_winning_patterns: list of 4 strings"
            )
            blueprint = await generate_json(prompt, system_prompt="You are an expert YouTube Shorts strategist.")
        except Exception:
            # Keep existing seeded blueprint if no LLM connected yet
            with get_conn() as conn:
                row = conn.execute("SELECT style_blueprint_json FROM channels WHERE role = 'example' LIMIT 1").fetchone()
                if row:
                    blueprint = json.loads(row["style_blueprint_json"] or "{}")

    row_id = "my_channel" if role == "mine" else "example_catkincraft"
    now = utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO channels
            (id, role, url_or_handle, channel_id, title, description, subscriber_count, video_count,
             videos_json, style_blueprint_json, analytics_summary_json, last_analyzed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row_id,
                role,
                data.get("url_or_handle") or url_or_handle,
                data.get("channel_id", ""),
                data.get("title", ""),
                data.get("description", ""),
                int(data.get("subscriber_count") or 0),
                int(data.get("video_count") or len(videos)),
                json.dumps(videos),
                json.dumps(blueprint),
                json.dumps(summary),
                now,
            ),
        )
    update_agent_state("Nova", status_text="Channel analysis complete", progress=100)
    log_activity("Nova", f"Analyzed {role} channel '{data.get('title')}' ({len(videos)} videos)")
    return get_channels_overview()


def get_channels_overview() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM channels").fetchall()
    out: dict[str, Any] = {"mine": None, "example": None}
    for r in rows:
        item = {
            "id": r["id"],
            "role": r["role"],
            "url_or_handle": r["url_or_handle"],
            "channel_id": r["channel_id"],
            "title": r["title"],
            "description": r["description"],
            "subscriber_count": r["subscriber_count"],
            "video_count": r["video_count"],
            "videos": json.loads(r["videos_json"] or "[]"),
            "style_blueprint": json.loads(r["style_blueprint_json"] or "{}"),
            "analytics_summary": json.loads(r["analytics_summary_json"] or "{}"),
            "last_analyzed_at": r["last_analyzed_at"],
        }
        out[r["role"]] = item
    return out


async def research_next_topics(
    category: str = "Minecraft Mysteries",
    count: int = 5,
    rejection_feedback: str = "",
) -> list[dict[str, Any]]:
    """Nova researches winning Hindi Shorts topics combining user's channel stats, @catkincraft patterns & Max rejection learnings."""
    update_agent_state("Nova", status_text=f"Researching {category} topics...", badge_text=category, progress=35)
    overview = get_channels_overview()
    example = overview.get("example") or {}
    mine = overview.get("mine") or {}

    with get_conn() as conn:
        past_titles = [r["title"] for r in conn.execute("SELECT title FROM projects ORDER BY created_at DESC LIMIT 40").fetchall()]

    ex_top = sanitize_reference_titles([v["title"] for v in (example.get("analytics_summary") or {}).get("top_videos", [])[:12]])
    my_top = [
        f"{v['title']} ({v.get('views', 0)} views)"
        for v in (mine.get("analytics_summary") or {}).get("top_videos", [])[:8]
        if sanitize_reference_titles([v["title"]])
    ]
    my_weak = [f"{v['title']} ({v.get('views', 0)} views)" for v in (mine.get("analytics_summary") or {}).get("weak_videos", [])[:4]]
    blueprint = example.get("style_blueprint") or {}
    kairo = get_kairo_directives()
    lessons = get_rejection_lessons(limit=6)
    lessons_note = (
        "\nSELF-IMPROVEMENT LESSONS FROM MAX'S PREVIOUS REJECTIONS (MUST IMPROVE TOPIC CHOICE):\n"
        + "\n".join(
            f"- Rejected '{ls.get('title', '')}': {ls.get('root_cause', '')} -> NOVA FIX: {ls.get('nova_fix', '')}"
            for ls in lessons
        )
        + "\n"
        if lessons
        else ""
    )
    immediate_retry_note = (
        f"\nIMMEDIATE MAX REJECTION FEEDBACK TO FIX RIGHT NOW: {rejection_feedback}\n"
        if rejection_feedback
        else ""
    )
    kairo_note = (
        f"\nFORCED IMPROVISATION DIRECTIVE FROM CHANNEL COACH KAIRO:\n"
        f"- Recent Video Audit: {kairo.get('recent_video_verdict', '')}\n"
        f"- Nova Instruction: {kairo.get('nova_instruction', '')}\n"
        f"- Must-Fix Rules: {json.dumps(kairo.get('must_fix_rules', []), ensure_ascii=False)}\n"
        if kairo.get("nova_instruction")
        else ""
    )

    lore_guidance = ""
    if "lore" in category.lower():
        lore_guidance = (
            "\nMINECRAFT LORES NICHE SPECIAL FOCUS:\n"
            "- Generate deep, emotional & mystery-driven Minecraft Universe Lore / Origin stories backed by in-game clues!\n"
            "- Iconic examples of this style: 'Why Does the Ghast Always Cry in Minecraft?', 'Abandoned Mineshaft Ki Dark Lore Story', 'Why Enderman Fears Water!', 'Ancient Builders & Warden Origin Theory', 'Why Iron Golems Give Poppies to Villagers'.\n"
            "- Make sure each topic invites rich Minecraft mob, structure, biome, and item visuals.\n"
        )

    nova_expert = get_expert_prompt_brief("Nova")
    prompt = f"""You are Nova, expert viral Minecraft YouTube Shorts strategist & topic researcher.
We are creating viral HINDI/HINGLISH YouTube Shorts inspired by high-retention Minecraft mystery storytelling, adapted specifically to outperform on the user's channel.
{NO_YOUTUBER_PROMPT_RULE}
{nova_expert}{lore_guidance}
{immediate_retry_note}{lessons_note}{kairo_note}
Selected Category: {category}
Reference Style Blueprint: {json.dumps(blueprint, ensure_ascii=False)}
Reference Top Winners (pure Minecraft style only): {json.dumps(ex_top, ensure_ascii=False)}
User's Channel Top Performers: {json.dumps(my_top, ensure_ascii=False) if my_top else "No user channel scanned yet — use viral pure-Minecraft mystery style"}
User's Underperformers (avoid these weak patterns): {json.dumps(my_weak, ensure_ascii=False)}
Already Produced Topics (DO NOT REPEAT): {json.dumps(past_titles, ensure_ascii=False)}

Generate {count} ultra-clickable, high-stakes, visually rich PURE MINECRAFT video topics in Hindi/Hinglish style (specific Minecraft mobs/secrets/experiments/lore — ZERO YouTuber or creator names).
Return JSON object with key "topics": list of objects each containing:
- title_hindi: punchy Hindi/Hinglish Short title with 1 emoji at end (max 60 chars, NO YouTuber names)
- topic_core: 1-sentence core story/mystery/experiment premise (NO YouTuber names)
- hook_angle: the shocking 3-second opening hook in Hinglish (NO YouTuber names)
- predicted_score: number 1-10
- why_viral: short explanation referencing channel data / retention formula"""

    clean_topics: list[dict[str, Any]] = []
    all_rejected: list[str] = []
    for retry in range(2):
        cur_prompt = prompt if retry == 0 else (
            prompt
            + "\n\nCRITICAL RETRY: Your previous topic ideas were REJECTED because they named real-world YouTubers: "
            + " | ".join(all_rejected[:6])
            + ". Generate completely original PURE MINECRAFT topics with ZERO YouTuber or creator names!"
        )
        result = await generate_json(cur_prompt, system_prompt="Return only valid JSON. Never include any YouTuber or creator name.", temperature=0.85)
        raw_topics = result.get("topics", [])
        clean_topics, rejected_now = filter_topics_no_youtubers(raw_topics)
        if rejected_now:
            all_rejected.extend(rejected_now)
            print(f"[Nova] Filtered {len(rejected_now)} topic(s) containing banned YouTuber names: {rejected_now}", flush=True)
            log_activity("Nova", f"Blocked {len(rejected_now)} topic(s) containing YouTuber names", level="warn")
        if clean_topics:
            break

    if not clean_topics:
        raise RuntimeError(
            "Nova could not produce a YouTuber-name-free topic after filtering (" + "; ".join(all_rejected[:4]) + ")."
        )
    topics = clean_topics
    update_agent_state("Nova", status_text=f"Found {len(topics)} viral topics", progress=100)
    if topics:
        top_pitch = topics[0]
        log_activity("Nova", f"Researched top pitch: \"{top_pitch.get('title_hindi', '')}\"")
        record_agent_memory(
            "Nova",
            f"Topic Pitch ({category})",
            f"Lead with concrete Minecraft curiosity like '{str(top_pitch.get('title_hindi', ''))[:45]}'",
            win_text=f"Generated {len(topics)} high-visual topics for {category}",
            mastery_score=90.0,
            source="nova_research",
        )
    return topics
