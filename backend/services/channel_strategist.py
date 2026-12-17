"""Kairo: Full YouTube Channel & Recent-Upload Analyst who forces & instructs all employees to improvise."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from typing import Any

from backend.config import NODE_BIN
from backend.db import get_setting, log_activity, set_setting, update_agent_state, utc_now
from backend.services.channel_analyzer import analyze_channel, get_channels_overview
from backend.services.connectors import get_connector_with_secrets
from backend.services.llm_router import generate_json
from backend.services.youtube_publisher import list_my_youtube_videos_full

KAIRO_SETTINGS_KEY = "kairo_directives_json"


def get_kairo_directives() -> dict[str, Any]:
    raw = get_setting(KAIRO_SETTINGS_KEY, "")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def _inspect_single_yt_video_sync(url: str) -> dict[str, Any] | None:
    if not url:
        return None
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "yt_dlp",
                "--no-warnings",
                "--skip-download",
                "--dump-single-json",
                "--js-runtimes",
                f"node:{NODE_BIN}",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        d = json.loads(proc.stdout)
        return {
            "video_id": d.get("id", ""),
            "title": d.get("title", ""),
            "views": int(d.get("view_count") or 0),
            "likes": int(d.get("like_count") or 0),
            "comments": int(d.get("comment_count") or 0),
            "duration_sec": float(d.get("duration") or 0),
            "upload_date": d.get("upload_date", ""),
            "tags": (d.get("tags") or [])[:12],
            "description": (d.get("description") or "")[:300],
            "url": url,
        }
    except Exception:
        return None


async def analyze_channel_and_instruct_team(force_rescan: bool = True) -> dict[str, Any]:
    """Kairo audits the full YouTube channel, all videos, and most recent upload, then sets mandatory team directives."""
    update_agent_state(
        "Kairo",
        status_text="Scanning full YT channel & audience...",
        badge_text="YT Audit",
        progress=20,
        target_zone="strategist",
    )

    yt = get_connector_with_secrets("youtube")
    has_oauth = bool(yt and yt["_secrets"].get("oauth_token_json"))
    chan_url = ((yt or {}).get("config") or {}).get("channel_url", "").strip()
    if not chan_url:
        vidiq = get_connector_with_secrets("vidiq")
        chan_url = ((vidiq or {}).get("config") or {}).get("channel_url", "").strip()

    if force_rescan and (has_oauth or chan_url):
        try:
            await analyze_channel("mine", chan_url)
        except Exception:
            pass

    oauth_bundle = await list_my_youtube_videos_full(max_results=50)
    overview = get_channels_overview()
    mine = overview.get("mine") or {}
    example = overview.get("example") or {}

    channel_info = oauth_bundle.get("channel") or mine
    videos = oauth_bundle.get("videos") or mine.get("videos") or []
    audience = oauth_bundle.get("audience") or {}
    summary = mine.get("analytics_summary") or {}
    avg_views = int(summary.get("avg_views") or 0)
    median_views = int(summary.get("median_views") or 0)

    if videos and not avg_views:
        v_counts = [int(v.get("views") or 0) for v in videos]
        avg_views = int(sum(v_counts) / max(1, len(v_counts)))
        sorted_c = sorted(v_counts)
        median_views = sorted_c[len(sorted_c) // 2] if sorted_c else 0

    update_agent_state("Kairo", status_text="Deep-inspecting recent uploaded videos...", badge_text="Recent Vid", progress=45)

    # Enrich the latest 2 videos so Kairo gets engagement, duration & tags even without OAuth Analytics
    recent_videos = list(videos[:3])
    if recent_videos and not has_oauth:
        enriched_recent: list[dict[str, Any]] = []
        for rv in recent_videos[:2]:
            detail = await asyncio.to_thread(_inspect_single_yt_video_sync, rv.get("url", ""))
            enriched_recent.append({**rv, **(detail or {})})
        recent_videos[: len(enriched_recent)] = enriched_recent

    sorted_by_views = sorted(videos, key=lambda x: int(x.get("views") or 0), reverse=True)
    top_winners = sorted_by_views[:6]
    weak_videos = sorted_by_views[-5:] if len(sorted_by_views) > 5 else []
    latest_video = recent_videos[0] if recent_videos else None

    update_agent_state("Kairo", status_text="Writing mandatory team coaching...", badge_text="Directing", progress=70)

    ch_title = (channel_info or {}).get("title") or "My YouTube Channel"
    latest_summary = (
        f"{latest_video.get('title')} ({latest_video.get('views', 0):,} views, "
        f"{latest_video.get('likes', 0)} likes, {latest_video.get('duration_sec', 0)}s)"
        if latest_video
        else "No recent upload detected on user channel yet (using @catkincraft + Studio learnings)"
    )

    try:
        prompt = f"""You are Kairo, Lead YouTube Growth Strategist & Performance Enforcer at an AI Shorts studio.
You just audited the FULL YouTube channel, ALL its videos, audience metrics, and the MOST RECENT upload.
Now you MUST inspect what worked vs what underperformed and FORCE every employee to improvise cleanly on the next video!

Channel Name: {ch_title}
Subscribers: {(channel_info or {}).get('subscriber_count', 0)} | Total Videos Audited: {len(videos)}
Average Views: {avg_views:,} | Median Views: {median_views:,}
Audience Data: {json.dumps(audience, ensure_ascii=False)}
Most Recent Uploaded Videos (latest first): {json.dumps(recent_videos, ensure_ascii=False)}
Top Performing Videos: {json.dumps(top_winners, ensure_ascii=False)}
Underperforming Videos: {json.dumps(weak_videos, ensure_ascii=False)}
Reference Top Channel (@catkincraft): {json.dumps((example.get('analytics_summary') or {}).get('top_videos', [])[:5], ensure_ascii=False)}

Return ONLY valid JSON with these exact keys:
- recent_video_verdict: 1-2 crisp sentences evaluating the most recent uploaded video vs channel avg/top winners
- channel_diagnosis: concise 2-sentence diagnosis of audience retention & CTR across all videos
- target_pacing: "fast" | "ultra_fast"
- target_character_ratio: float between 0.30 and 0.50 (fraction of beats featuring creator's Main Character cutouts)
- nova_instruction: specific topic & angle improvisation directive forced on Nova (Topic Researcher)
- echo_instruction: specific hook, storytelling & Hinglish retention directive forced on Echo (Scriptwriter)
- max_instruction: specific SCRIPT-TEXT ONLY quality rule enforced by Max (Approver) on hook, Hinglish flow & story payoff (NEVER require rendered video frames, 0.3s visual proof, audio, or SFX here because Max only reads text drafts before rendering)
- pixel_visual_instruction: specific image scouting & Main Character/mob matching directive forced on Pixel/Mika/Rio
- vex_editor_instruction: specific pacing, trimming, FX & SFX directive forced on Vex (Video Editor)
- omar_director_instruction: specific final review check forced on Omar (Director)
- must_fix_rules: list of 3-4 strict concrete rules for the next video
- winning_patterns: list of 3 proven patterns from top videos to repeat"""

        res = await generate_json(prompt, system_prompt="Return strictly valid JSON.", temperature=0.4)
    except Exception:
        top_t = top_winners[0]["title"] if top_winners else "Minecraft Mysteries & Secret Lore"
        weak_t = weak_videos[0]["title"] if weak_videos else "slow generic topics"
        res = {
            "recent_video_verdict": f"Latest upload '{latest_summary}' compared against channel avg ({avg_views:,} views). Double down on immediate 1.5s hooks & crisp visual swaps.",
            "channel_diagnosis": f"Audited {len(videos)} channel videos (top hit: '{top_t[:45]}'). Fast-paced mystery/extreme comparisons outperform slower topics like '{weak_t[:40]}'.",
            "target_pacing": "fast",
            "target_character_ratio": 0.40,
            "nova_instruction": f"Pick ultra-curiosity Minecraft mysteries/extremes similar to top performer '{top_t[:40]}' and avoid low-CTR filler.",
            "echo_instruction": "Open inside the first 2 seconds with a direct shocking claim, keep every beat 2-4 words, zero broken sentences or ellipses.",
            "max_instruction": "Reject any draft with a slow intro, weak twist, disconnected sentences, or boring outro.",
            "pixel_visual_instruction": "Alternate transparent Main Character reaction cutouts (~40%) with exact Minecraft mob/biome/meme cards (~60%) with zero stale repeats.",
            "vex_editor_instruction": "Trim dead air aggressively to exact final word, emphasize hook/twist beats with boom/whoosh SFX, keep smooth spring pop-ins.",
            "omar_director_instruction": "Verify highlighted captions, fast visual cadence (<1.3s/beat), clear Hinglish audio, and strong hook before approving.",
            "must_fix_rules": [
                "Shocking hook in first 2.5 seconds with yellow keyword focus",
                "Rapid 2-4 word visual cut pacing (~0.8s-1.3s per image)",
                "Alternate Main Character cutouts with exact Minecraft entities & memes",
            ],
            "winning_patterns": [
                "Extreme curiosity questions ('Kya aapko pata hai...')",
                "Specific named mobs/secrets with visual callbacks",
                "Zero dead air outro — crisp punchy ending",
            ],
        }

    directives = {
        "analyzed_at": utc_now(),
        "channel_title": ch_title,
        "total_videos_analyzed": len(videos),
        "avg_views": avg_views,
        "median_views": median_views,
        "recent_video": latest_video,
        "recent_video_title": latest_video.get("title", "") if latest_video else "",
        "recent_video_verdict": str(res.get("recent_video_verdict", "")),
        "channel_diagnosis": str(res.get("channel_diagnosis", "")),
        "target_pacing": str(res.get("target_pacing", "fast")),
        "target_character_ratio": float(res.get("target_character_ratio", 0.40)),
        "nova_instruction": str(res.get("nova_instruction", "")),
        "echo_instruction": str(res.get("echo_instruction", "")),
        "max_instruction": str(res.get("max_instruction", "")),
        "pixel_visual_instruction": str(res.get("pixel_visual_instruction", "")),
        "vex_editor_instruction": str(res.get("vex_editor_instruction", "")),
        "omar_director_instruction": str(res.get("omar_director_instruction", "")),
        "must_fix_rules": list(res.get("must_fix_rules") or []),
        "winning_patterns": list(res.get("winning_patterns") or []),
    }

    set_setting(KAIRO_SETTINGS_KEY, json.dumps(directives, ensure_ascii=False))

    # Walk Kairo visibly over to instruct Research/Production team
    update_agent_state(
        "Kairo",
        status_text=f"Instructing team ({len(videos)} vids audited)",
        badge_text="Coaching Team",
        progress=92,
        target_zone="research",
        carrying="script",
    )
    log_activity("Kairo", f"Kairo audited {ch_title} ({len(videos)} videos). Recent upload: {latest_summary[:70]}")
    log_activity("Kairo", f"Forced Nova/Echo improvisation: {directives['echo_instruction'][:95]}")
    await asyncio.sleep(0.6)
    update_agent_state(
        "Kairo",
        status_text=f"Audited {len(videos)} vids · Team briefed",
        badge_text="Coached ✓",
        progress=100,
        target_zone="strategist",
        carrying="",
    )
    return directives
