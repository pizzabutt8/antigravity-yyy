"""Credit-Free VidIQ-Grade Analytics, Outlier Finder, Keyword Explorer & SEO Scorer."""
from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

import httpx

from backend.db import get_conn, log_activity
from backend.services.channel_analyzer import get_channels_overview
from backend.services.connectors import get_connector_with_secrets
from backend.services.llm_router import generate_json

HOOK_WORDS = {
    "secret", "real", "never", "worst", "most", "why", "how", "what", "when",
    "hack", "impossible", "disaster", "evil", "million", "billion", "banned",
    "kya", "sach", "sabse", "raaz", "khatarnak", "kyun", "kaise", "fake", "exposed",
}


def score_video_seo(video: dict[str, Any], median_views: int) -> dict[str, Any]:
    """Compute VidIQ-style SEO Score (0-100) and Outlier Multiplier without spending VidIQ credits."""
    title = str(video.get("title") or "")
    views = int(video.get("views") or 0)
    likes = int(video.get("likes") or 0)
    comments = int(video.get("comments") or 0)
    tags = video.get("tags") or []

    score = 35
    # Title length sweet spot for Shorts (20-62 chars)
    if 20 <= len(title) <= 62:
        score += 18
    elif 10 <= len(title) <= 85:
        score += 10

    # Emoji hook bonus
    has_emoji = bool(re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", title))
    if has_emoji:
        score += 12

    # High-CTR curiosity / extreme words
    low_words = set(re.findall(r"[a-zA-Z\u0900-\u097F]+", title.lower()))
    hook_hits = len(low_words & HOOK_WORDS)
    score += min(20, hook_hits * 10)

    # Tag richness & engagement signal
    if len(tags) >= 5:
        score += 10
    elif len(tags) >= 1:
        score += 5

    engagement_pct = round(((likes + comments) / views) * 100.0, 2) if views > 0 else 0.0
    if engagement_pct >= 3.0:
        score += 5

    outlier = round(views / max(1, median_views), 2) if views > 0 and median_views > 0 else 0.0
    return {
        **video,
        "seo_score": min(100, score),
        "outlier_multiplier": outlier,
        "engagement_pct": engagement_pct,
        "has_emoji": has_emoji,
    }


def get_vidiq_dashboard() -> dict[str, Any]:
    """Assemble full VidIQ-style channel analytics dashboard using connected channel + free scoring."""
    vidiq_conn = get_connector_with_secrets("vidiq")
    yt_conn = get_connector_with_secrets("youtube")
    signed_in = bool(vidiq_conn and vidiq_conn["status"] == "connected" and vidiq_conn["config"].get("account_email"))
    oauth_connected = bool(yt_conn and yt_conn["_secrets"].get("oauth_token_json"))

    overview = get_channels_overview()
    mine = overview.get("mine")
    example = overview.get("example")

    enriched_mine = None
    if mine:
        summary = mine.get("analytics_summary") or {}
        med = int(summary.get("median_views") or 1)
        vids = [score_video_seo(v, med) for v in (mine.get("videos") or [])]
        vids_sorted = sorted(vids, key=lambda x: x.get("outlier_multiplier", 0), reverse=True)
        avg_seo = round(sum(v["seo_score"] for v in vids) / max(1, len(vids)), 1) if vids else 0
        avg_ret = round(
            sum(float(v.get("avg_view_percentage") or 0) for v in vids if v.get("avg_view_percentage"))
            / max(1, len([v for v in vids if v.get("avg_view_percentage")])),
            1,
        )
        enriched_mine = {
            **mine,
            "videos": vids_sorted,
            "avg_seo_score": avg_seo,
            "avg_retention_pct": avg_ret,
            "best_outlier": vids_sorted[0] if vids_sorted else None,
        }

    with get_conn() as conn:
        ready_projects = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, category, status, duration_sec, quality_score, youtube_url, publish_status, script_json, thumb_path, video_path "
                "FROM projects WHERE status IN ('gallery', 'published') ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()
        ]
    for p in ready_projects:
        p["script"] = json.loads(p.pop("script_json") or "{}")

    return {
        "signed_in": signed_in,
        "account": (vidiq_conn or {}).get("config", {}),
        "oauth_connected": oauth_connected,
        "youtube_channel_url": (vidiq_conn or {}).get("config", {}).get("channel_url")
        or (yt_conn or {}).get("config", {}).get("channel_url", ""),
        "credit_free_mode": True,
        "my_channel": enriched_mine,
        "example_channel_stats": {
            "title": (example or {}).get("title", "Catkin Craft"),
            "total_videos": len((example or {}).get("videos", [])),
            "avg_views": ((example or {}).get("analytics_summary") or {}).get("avg_views", 0),
        },
        "studio_ready_videos": ready_projects,
    }


async def research_vidiq_keywords(seed_query: str) -> dict[str, Any]:
    """Pull live YouTube search autocomplete keywords and score opportunities with 0 VidIQ credits."""
    q = seed_query.strip()
    if not q:
        raise ValueError("Enter a keyword to research.")

    queries_to_probe = [q, f"{q} hindi", f"{q} shorts"]
    suggestions: list[str] = []
    seen: set[str] = set()

    async with httpx.AsyncClient(timeout=10.0) as client:
        for probe in queries_to_probe:
            try:
                url = (
                    "https://suggestqueries-clients6.youtube.com/complete/search"
                    f"?client=youtube&ds=yt&q={urllib.parse.quote(probe)}"
                )
                r = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                m = re.search(r"window\.google\.ac\.h\((.*)\)", r.text)
                if m:
                    data = json.loads(m.group(1))
                    for item in data[1]:
                        kw = str(item[0]).strip()
                        if kw and kw.lower() not in seen:
                            seen.add(kw.lower())
                            suggestions.append(kw)
            except Exception:
                continue

    suggestions = suggestions[:18]
    if not suggestions:
        suggestions = [q, f"{q} hindi", f"{q} mystery", f"{q} facts shorts"]

    # Score keyword opportunity using local/connected LLM (or heuristic fallback)
    scored: list[dict[str, Any]] = []
    try:
        prompt = (
            f"Score these YouTube Shorts search keywords for an Indian/Hindi audience (0 VidIQ credits local mode):\n"
            f"{json.dumps(suggestions, ensure_ascii=False)}\n"
            "Return JSON object with key 'keywords': list of {keyword, search_volume_est: 'High'|'Medium'|'Low', "
            "competition: 'Low'|'Medium'|'High', opportunity_score: int 1-100, hindi_short_angle: string}."
        )
        res = await generate_json(prompt, system_prompt="Return JSON only.", temperature=0.3)
        scored = res.get("keywords", [])
    except Exception:
        for idx, kw in enumerate(suggestions):
            is_longtail = len(kw.split()) >= 3
            comp = "Low" if is_longtail else ("Medium" if idx > 2 else "High")
            opp = 84 if is_longtail else 68
            scored.append({
                "keyword": kw,
                "search_volume_est": "High" if idx < 5 else "Medium",
                "competition": comp,
                "opportunity_score": opp,
                "hindi_short_angle": f"{kw} ka sabse shocking raaz!",
            })

    return {"seed": q, "keywords": scored}


async def generate_vidiq_daily_ideas(category: str = "Minecraft Mysteries") -> list[dict[str, Any]]:
    """Generate VidIQ-style Daily Ideas (Very High / High view prediction) using 0 credits."""
    overview = get_channels_overview()
    mine = overview.get("mine") or {}
    example = overview.get("example") or {}

    ex_titles = [v["title"] for v in (example.get("videos") or [])[:12]]
    my_titles = [v["title"] for v in (mine.get("videos") or [])[:8]]

    try:
        prompt = (
            f"Act as a credit-free VidIQ Daily Ideas engine for a Hindi Shorts creator.\n"
            f"Category: {category}\n"
            f"Reference @catkincraft hits: {json.dumps(ex_titles, ensure_ascii=False)}\n"
            f"Creator's existing videos: {json.dumps(my_titles, ensure_ascii=False)}\n\n"
            "Generate 5 VidIQ Daily Ideas in Hindi with outlier potential.\n"
            "Return JSON {ideas: [{title_hindi, prediction: 'Very High'|'High', estimated_score: int 70-99, reason, tags: [str]}]}."
        )
        res = await generate_json(prompt, system_prompt="Return JSON only.", temperature=0.8)
        ideas = res.get("ideas", [])
        if ideas:
            log_activity("Nova", f"Generated {len(ideas)} credit-free VidIQ Daily Ideas")
            return ideas
    except Exception:
        pass

    return [
        {
            "title_hindi": "Herobrine Minecraft Code Mein Chhupa Hai? 💀",
            "prediction": "Very High",
            "estimated_score": 94,
            "reason": "Mirrors @catkincraft's 4.2M-view Herobrine mystery format in Hindi.",
            "tags": ["minecraft", "herobrine", "hindi shorts", "minecraft mystery"],
        },
        {
            "title_hindi": "Minecraft Villagers Ka Secret Dharm Kya Hai? 😲",
            "prediction": "Very High",
            "estimated_score": 91,
            "reason": "Adapted from @catkincraft's 2.4M-view Villager Religion Short.",
            "tags": ["minecraft villagers", "minecraft lore", "hindishorts"],
        },
        {
            "title_hindi": "Notch सच में Minecraft 2 Bana Rahe Hain? 🤔",
            "prediction": "High",
            "estimated_score": 87,
            "reason": "High curiosity news hook adapted to Hindi Shorts pacing.",
            "tags": ["minecraft 2", "notch", "minecraft news hindi"],
        },
    ]
