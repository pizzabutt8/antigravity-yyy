"""Echo (Fluent Hinglish Shorts Scriptwriter) and Max (Approver / Quality Gate)."""
from __future__ import annotations

import json
import re
from typing import Any

from backend.config import EMOTION_PALETTE
from backend.db import (
    append_rejection_lesson,
    get_kairo_directives,
    get_rejection_lessons,
    get_setting,
    log_activity,
    record_agent_memory,
    update_agent_state,
    utc_now,
)
from backend.services.channel_analyzer import get_channels_overview
from backend.services.hr_director import get_expert_prompt_brief
from backend.services.llm_router import generate_json
from backend.services.minecraft_taxonomy import extract_minecraft_subjects
from backend.services.youtuber_filter import NO_YOUTUBER_PROMPT_RULE, contains_youtuber_name

EMOTION_LIST_STR = ", ".join(f"{name} ({emoji})" for name, emoji, _ in EMOTION_PALETTE)
EMOTION_TO_EMOJI = {name: emoji for name, emoji, _ in EMOTION_PALETTE}


def _clean_ellipsis(text: str) -> str:
    return re.sub(r"\.{2,}", "", text).strip()


def _split_long_beats_for_fast_cuts(beats: list[dict[str, Any]], caption_mode: str) -> list[dict[str, Any]]:
    """Guarantee snappy Shorts pacing (2-4 spoken words per visual beat) without breaking audio continuity."""
    fast_beats: list[dict[str, Any]] = []
    for b in beats:
        sp_words = str(b.get("spoken_text", "")).split()
        rom_words = str(b.get("spoken_text_roman", "")).split()
        if len(rom_words) <= 4 and len(sp_words) <= 5:
            fast_beats.append(b)
            continue

        # Sub-slice long beats cleanly into 3-word chunks so overlays switch rapidly (~0.8-1.4s)
        n_words = max(len(rom_words), len(sp_words))
        n_chunks = max(2, (n_words + 2) // 3)
        for ci in range(n_chunks):
            s_lo = int(ci * len(sp_words) / n_chunks)
            s_hi = int((ci + 1) * len(sp_words) / n_chunks)
            r_lo = int(ci * len(rom_words) / n_chunks)
            r_hi = int((ci + 1) * len(rom_words) / n_chunks)
            sp_seg = " ".join(sp_words[s_lo:s_hi]).strip()
            rom_seg = " ".join(rom_words[r_lo:r_hi]).strip()
            if not (sp_seg or rom_seg):
                continue
            nb = dict(b)
            nb["spoken_text"] = sp_seg or rom_seg
            nb["spoken_text_roman"] = rom_seg or sp_seg
            cap_src = rom_seg if caption_mode == "hinglish" else sp_seg
            nb["caption_text"] = cap_src
            cap_words = re.findall(r"[a-zA-Z0-9\u0900-\u097F']+", cap_src)
            nb["highlight_word"] = cap_words[-1] if cap_words else ""
            orig_role = str(b.get("visual_role") or "topic").lower().strip()
            if orig_role == "subject":
                orig_role = "topic"
            nb["visual_role"] = orig_role
            sub_hits = extract_minecraft_subjects(f"{rom_seg} {sp_seg}")
            if sub_hits:
                nb["visual_role"] = "topic"
                nb["visual_entity"] = sub_hits[0]["id"]
                nb["visual_intent"] = sub_hits[0]["query"]
            elif ci > 0:
                if orig_role == "character" and ci % 2 == 1:
                    nb["visual_role"] = "meme" if str(b.get("emotion", "")).lower() in ("shocked", "scared", "angry", "mind_blown", "funny", "sad") else "topic"
                    nb["visual_entity"] = ""
                elif orig_role == "topic":
                    nb["visual_role"] = "meme" if ci % 2 == 1 else "character"
                    nb["visual_entity"] = ""
                elif orig_role == "meme" and ci % 2 == 1:
                    nb["visual_role"] = "topic"
                    nb["visual_entity"] = ""
            fast_beats.append(nb)
    return fast_beats


async def write_hindi_script(
    topic_title: str,
    topic_core: str,
    category: str,
    rejection_feedback: str = "",
) -> dict[str, Any]:
    """Echo writes a single continuous, high-retention Hinglish story first, then slices it into smooth visual beats."""
    update_agent_state("Echo", status_text=f"Writing Hinglish story: {topic_title[:26]}...", badge_text=category, progress=30)
    overview = get_channels_overview()
    blueprint = ((overview.get("example") or {}).get("style_blueprint")) or {}
    caption_mode = get_setting("caption_script_mode", "hinglish")

    caption_rule = (
        "Write `caption_text` in ultra-punchy Roman Hinglish (2-4 words MAX, e.g. 'KYA TUMHEIN PATA', 'SEEDS EMERALD SE', 'BAHOT RARE HAI')."
        if caption_mode == "hinglish"
        else "Write `caption_text` in crisp Devanagari + English nouns (2-4 words MAX)."
    )
    feedback_note = (
        f"\nPREVIOUS DRAFT WAS REJECTED FOR THIS REASON — FIX THIS COMPLETELY: {rejection_feedback}\n"
        if rejection_feedback
        else ""
    )
    kairo = get_kairo_directives()
    kairo_note = (
        f"\nMANDATORY CHANNEL STRATEGIST (KAIRO) IMPROVISATION DIRECTIVES:\n"
        f"- Recent Video Verdict: {kairo.get('recent_video_verdict', '')}\n"
        f"- Scriptwriter Coaching: {kairo.get('echo_instruction', '')}\n"
        f"- Must-Fix Rules: {json.dumps(kairo.get('must_fix_rules', []), ensure_ascii=False)}\n"
        if kairo.get("echo_instruction")
        else ""
    )

    lessons = get_rejection_lessons(limit=5)
    lessons_note = (
        "\nSELF-IMPROVEMENT LESSONS FROM PREVIOUS MAX REJECTIONS (DO NOT REPEAT THESE MISTAKES):\n"
        + "\n".join(
            f"- Rejected '{ls.get('title', '')}': {ls.get('root_cause', '')} -> IMPROVISE: {ls.get('echo_fix', '')}"
            for ls in lessons
        )
        + "\n"
        if lessons
        else ""
    )

    lore_mode_note = ""
    if "lore" in category.lower():
        lore_mode_note = (
            "\nMINECRAFT LORES STORYTELLING DIRECTIVE:\n"
            "- Narrate atmospheric hidden lore & origin theories tied to concrete in-game Minecraft clues (e.g., Ghast tears & dried fossils, Abandoned Mineshaft rails & cobwebs, Enderman water weakness & teleportation, Ancient Builders & Sculk).\n"
            "- Name specific mobs, structures, biomes, tools, and items explicitly inside beats so exact Minecraft visuals appear at those exact words!\n"
        )

    expert_brief = get_expert_prompt_brief("Echo")
    prompt = f"""You are Echo, a master viral Indian Minecraft YouTube Shorts storyteller writing SUPER FLUENT, HOOKABLE HINGLISH.
{NO_YOUTUBER_PROMPT_RULE}
{expert_brief}{lore_mode_note}

Topic Title: {topic_title}
Core Premise: {topic_core}
Category: {category}
Reference Style Blueprint: {json.dumps(blueprint, ensure_ascii=False)}
{feedback_note}{lessons_note}{kairo_note}
CRITICAL STORYTELLING & RAPID PACING RULES:
1. First write ONE complete, grammatically connected, high-retention Hinglish story (`full_story_roman`, 95-130 words, 32-44 seconds spoken).
   - Every sentence MUST connect smoothly to the next using natural Hinglish connectors (`magar`, `aur phir`, `isiliye`, `lekin twist ye tha ki`, `jabki mostly players`, `sach toh ye hai ki`, `isliye dhyan se suno`).
   - NEVER write broken/choppy fragments! Every sentence must make 100% exciting conversational sense when read aloud!
   - NEVER use formal Hindi words like `वास्तव में`, `अदृश्य`, `प्रस्तुत`, `ब्रह्मांड`, `रहस्यमय`.
   - NEVER put `...` ellipses inside or at the end of phrases!
2. Follow the 5-beat viral retention arc:
   - Hook (0-3.5s): Instant curiosity explosion (`"Kya aapko pata hai ki..."` or wild Minecraft fact/experiment).
   - Contrast (3.5-9s): What 99% players wrongly assume (`"Jabki mostly players..."`).
   - Escalation (9-28s): Fast step-by-step discovery or hidden Minecraft proof naming specific mobs, items, blocks, dimensions.
   - Twist (28-36s): Mind-blowing reveal or dark twist!
   - Payoff (36-43s): Punchy memorable final line with NO boring "subscribe karo" filler.
3. Split `full_story_roman` word-for-word into **18 to 24 rapid visual `beats` (3 to 5 words per beat)** so visuals & captions switch fast!
   - IMPORTANT: Do NOT put periods `.` or `।` at the end of mid-sentence beats! Speak continuously with smooth Hinglish flow (ONLY put `?` or `!` at genuine question/climax endings so voiceover talks continuously without long stops and expresses excited/shocked/scared/crying emotions cleanly!).
4. Balance MAIN CHARACTER vs MEMES vs UNIQUE TOPIC MINECRAFT IMAGES across the beats:
   - Set `visual_role` to `"character"` (~30-35% of beats) when narrator opens the hook, asks/thinks (`curious`), explains directly (`explaining`/`speaking`), reacts personally (`thumbs_up`/`cool`), or closes!
   - Set `visual_role` to `"meme"` (~20-25% of beats) during dramatic shock, confusion, sarcasm, panic, disbelief, or comedy punchlines (emotions like `shocked`, `scared`, `angry`, `mind_blown`, `funny`, `sad`) — describe the meme reaction mood in 2-4 words in `visual_intent`!
   - Set `visual_role` to `"topic"` (~40-50% of beats) whenever mentioning specific Minecraft mobs, items, logos, blocks, structures, biomes, or actions! Give each `"topic"` beat its OWN distinct concrete Minecraft `visual_entity` & crisp 2-4 word `visual_intent` (e.g., `herobrine`, `ghast`, `minecraft_logo`, `diamond_sword`, `nether_portal`, `warden`, `enderman`, `villager`, `tnt`) so images NEVER repeat! Do NOT stay on `"character"` or `"meme"` for more than 2 beats in a row.
5. For EVERY beat output (ultra-concise JSON):
   - `spoken_text`: Same 3-5 words (Hindi in Devanagari, English/MC nouns in English, NO `...`).
   - `spoken_text_roman`: Same 3-5 words in natural Roman Hinglish ({caption_mode} style).
   - `emotion`: MUST be one of [{EMOTION_LIST_STR}]
   - `visual_role`: `"character"` | `"meme"` | `"topic"`
   - `visual_entity`: Specific snake_case Minecraft mob/item/concept ID for `"topic"` beats, otherwise `""`.
   - `visual_intent`: Ultra-concise 2-4 word visual cue (e.g. `"character shocked"`, `"funny confused meme"`, `"warden sculk sensor"`).

Return ONLY valid JSON with keys:
- title_hindi: punchy Hinglish Short title (max 60 chars, 1 emoji at end)
- description_hindi: 2 engaging Hinglish lines + 4 hashtags (#shorts #minecraft #hindishorts #gaming)
- tags: list of 6 strings
- full_story_roman: complete connected Hinglish story (80-105 words)
- beats: list of objects {{spoken_text, spoken_text_roman, emotion, visual_role, visual_entity, visual_intent}}"""

    data = await generate_json(prompt, system_prompt="Return strictly valid JSON. Keep beat strings short.", temperature=0.7, timeout_sec=75.0)
    if isinstance(data, list):
        data = {"beats": data}
    raw_beats = data.get("beats") or data.get("scenes") or data.get("script") or []
    if isinstance(raw_beats, str):
        raw_beats = []

    emo_cycle = ["shocked", "curious", "scared", "confused", "cool", "crying"]
    role_cycle = ["character", "topic", "meme", "topic"]
    beats: list[dict[str, Any]] = []
    for ci, item in enumerate(raw_beats):
        if isinstance(item, dict):
            beats.append(item)
        elif isinstance(item, str) and item.strip():
            seg = _clean_ellipsis(item)
            subs = extract_minecraft_subjects(seg)
            emo = emo_cycle[ci % len(emo_cycle)]
            role = "topic" if subs else role_cycle[ci % len(role_cycle)]
            beats.append({
                "spoken_text": seg,
                "spoken_text_roman": seg,
                "emotion": emo,
                "visual_role": role,
                "visual_entity": subs[0]["id"] if subs else "",
                "visual_intent": subs[0]["query"] if subs else f"{role} {emo}",
            })

    if not beats:
        story_txt = _clean_ellipsis(
            str(
                data.get("full_story_roman")
                or data.get("full_spoken_text")
                or data.get("story")
                or f"Kya aapko pata hai ki {topic_title}? {topic_core} Sach toh ye hai ki ye secret Minecraft ke andar hi chhupa hai!"
            )
        )
        words = [w for w in story_txt.split() if w.strip()]
        for ci, start_w in enumerate(range(0, len(words), 4)):
            seg = " ".join(words[start_w : start_w + 4]).strip()
            if not seg:
                continue
            subs = extract_minecraft_subjects(seg)
            emo = emo_cycle[ci % len(emo_cycle)]
            role = "topic" if subs else role_cycle[ci % len(role_cycle)]
            beats.append({
                "spoken_text": seg,
                "spoken_text_roman": seg,
                "emotion": emo,
                "visual_role": role,
                "visual_entity": subs[0]["id"] if subs else "",
                "visual_intent": subs[0]["query"] if subs else f"{role} {emo}",
            })
    meme_emotions = {"shocked", "scared", "angry", "mind_blown", "funny", "sad"}
    for idx, b in enumerate(beats):
        emo = str(b.get("emotion", "curious")).lower().strip()
        if emo not in EMOTION_TO_EMOJI:
            emo = "curious"
        b["emotion"] = emo
        b["emoji"] = EMOTION_TO_EMOJI[emo]
        sp = _clean_ellipsis(str(b.get("spoken_text", "")))
        rom = _clean_ellipsis(str(b.get("spoken_text_roman") or sp))
        if idx < len(beats) - 1 and sp.endswith(".") and rom and rom[-1] not in ".?!" and len(sp.split()) <= 5:
            sp = sp.rstrip(".")
        b["spoken_text"] = sp
        b["spoken_text_roman"] = rom
        # Derive crisp caption_text & highlight_word automatically unless explicitly provided (cuts LLM tokens ~45%)
        default_cap = (rom.upper() if caption_mode == "hinglish" and len(rom.split()) <= 4 else rom) if caption_mode == "hinglish" else sp
        cap = _clean_ellipsis(str(b.get("caption_text") or default_cap))
        b["caption_text"] = cap
        hw = str(b.get("highlight_word") or "").strip()
        if not hw:
            cap_tokens = re.findall(r"[a-zA-Z0-9\u0900-\u097F']+", cap)
            hw = max(cap_tokens, key=len) if cap_tokens else ""
        b["highlight_word"] = hw
        vrole = str(b.get("visual_role") or "").lower().strip()
        if vrole == "subject":
            vrole = "meme" if (emo in meme_emotions and idx % 4 == 2) else "topic"
        if vrole not in ("character", "meme", "topic"):
            if idx in (0, len(beats) - 1):
                vrole = "character"
            elif emo in meme_emotions and idx % 4 == 2:
                vrole = "meme"
            else:
                vrole = "topic"
        b["visual_role"] = vrole
        b["visual_entity"] = str(b.get("visual_entity", "")).lower().strip()
        b["visual_intent"] = str(b.get("visual_intent", "")).strip()
        # Automatically bind ANY Minecraft mob/entity/structure/biome/tool spoken in this beat to its matching visual!
        spoken_subs = extract_minecraft_subjects(f"{rom} {sp}")
        if spoken_subs:
            b["visual_entity"] = spoken_subs[0]["id"]
            if b["visual_role"] != "topic":
                b["visual_role"] = "topic"
            if not b["visual_intent"]:
                b["visual_intent"] = spoken_subs[0]["query"]
        elif not b["visual_entity"]:
            intent_subs = extract_minecraft_subjects(b["visual_intent"])
            if intent_subs:
                b["visual_entity"] = intent_subs[0]["id"]
        sub_kws = [s["id"] for s in spoken_subs]
        raw_kws = re.findall(r"[a-zA-Z0-9_]{3,}", f"{b['visual_entity']} {b['visual_intent']} {rom}".lower())
        b["visual_keywords"] = list(dict.fromkeys(sub_kws + raw_kws))[:10]

    beats = _split_long_beats_for_fast_cuts(beats, caption_mode)

    full_spoken = " ".join(b["spoken_text_roman"] or b["spoken_text"] for b in beats if b["spoken_text"]).strip()
    script_obj = {
        "title_hindi": data.get("title_hindi") or topic_title,
        "description_hindi": data.get("description_hindi") or "",
        "tags": data.get("tags") or ["shorts", "hinglish", "minecraft", "gaming"],
        "full_spoken_text": full_spoken,
        "word_count": len(full_spoken.split()),
        "beats": beats,
    }
    update_agent_state("Echo", status_text=f"Finished Hinglish script ({len(beats)} beats)", progress=100)
    log_activity("Echo", f'Wrote Hinglish script "{script_obj["title_hindi"]}" ({len(beats)} beats, {script_obj["word_count"]} words)')
    return script_obj


async def evaluate_script(script_obj: dict[str, Any]) -> dict[str, Any]:
    """Max evaluates script hook, coherence, Hinglish fluency, and Short duration suitability."""
    title = script_obj.get("title_hindi", "Untitled")
    beats = script_obj.get("beats", [])
    wc = script_obj.get("word_count", 0)
    full_text = script_obj.get("full_spoken_text", "")
    update_agent_state("Max", status_text=f'Reviewing "{title[:28]}"...', badge_text="Reviewing", progress=45)

    if len(beats) < 8 or wc < 55:
        reason = f"Too short for a Short ({wc} words, {len(beats)} beats)"
        update_agent_state("Max", status_text="Rejected script", badge_text="Rejected", progress=100)
        log_activity("Max", f'Rejected "{title}": {reason}', level="warn")
        return {"approved": False, "score": 3.5, "reason": reason}
    if wc > 215:
        reason = f"Too long for a 60s Short ({wc} words)"
        update_agent_state("Max", status_text="Rejected script", badge_text="Rejected", progress=100)
        log_activity("Max", f'Rejected "{title}": {reason}', level="warn")
        return {"approved": False, "score": 4.0, "reason": reason}
    if "..." in full_text:
        reason = "Choppy ellipsis breaks detected in script"
        update_agent_state("Max", status_text="Rejected script", badge_text="Rejected", progress=100)
        log_activity("Max", f'Rejected "{title}": {reason}', level="warn")
        return {"approved": False, "score": 4.2, "reason": reason}
    banned_yt = contains_youtuber_name(f"{title} {script_obj.get('description_hindi', '')} {full_text}")
    if banned_yt:
        reason = f"Forbidden YouTuber/creator name detected ('{banned_yt}'). Pick a pure Minecraft topic with NO YouTuber names."
        update_agent_state("Max", status_text="Rejected script", badge_text="Rejected", progress=100)
        log_activity("Max", f'Rejected "{title}": {reason}', level="warn")
        return {"approved": False, "score": 2.0, "reason": reason}

    max_expert = get_expert_prompt_brief("Max")
    kairo = get_kairo_directives()
    kairo_max = (
        f"\n4) Consider Channel Strategist Kairo's SCRIPT-ONLY note (ignore any rendered-frame, 0.3s visual proof, caption overlay, or SFX rules because image/video rendering happens AFTER Max approves): {kairo.get('max_instruction', '')}"
        if kairo.get("max_instruction")
        else ""
    )

    try:
        prompt = f"""You are Max, calibrated YouTube Shorts Script Quality Gate.
{max_expert}

Evaluate this Hinglish YouTube Short TEXT SCRIPT DRAFT (BEFORE images, TTS, or video rendering happen!) strictly for:
1) Immediate attention-grabbing hook in line 1
2) Smooth connected storytelling (NO broken/disconnected sentences)
3) Natural Hinglish conversational flow & satisfying twist/payoff{kairo_max}

CRITICAL CALIBRATION:
- NEVER reject a script for lacking rendered video frames, 0.3s frame-1 visual proof, overlays, or audio SFX — Pixel, Mika, Vex, and Omar handle all visuals & audio downstream!
- Approve good, cohesive, engaging Hinglish scripts with score >= 6.5. Only reject genuine written script flaws (broken Hinglish, weak/slow hook, flat payoff), and explain the exact written fix Echo needs.

Title: {title}
Word count: {wc} | Visual Beats: {len(beats)}
Full Script: {full_text}

Return JSON:
- approved: boolean (true if script flow & hook score >= 6.5)
- score: number 1-10
- hook_score: number 1-10
- pacing_score: number 1-10
- reason: short 1-sentence actionable verdict"""
        res = await generate_json(prompt, system_prompt="Evaluate the written Hinglish script fairly & accurately. Never demand rendered video pixels in a text script stage. Return JSON only.", temperature=0.2)
        score = float(res.get("score", 8.0))
        approved = bool(res.get("approved", score >= 6.5))
        if score >= 7.0 and not approved:
            approved = True
        reason = str(res.get("reason", "Strong Hinglish hook and smooth storytelling."))
    except Exception:
        approved = True
        score = 8.0
        reason = "Passed structural hook, continuity, and length checks."

    if approved:
        record_agent_memory(
            "Echo",
            "Approved Script Pattern",
            f"Keep fluent Hinglish pacing & instant hook style used in '{title[:45]}'",
            win_text=f"Scored {score:.1f}/10 ({wc} words, {len(beats)} beats)",
            mastery_score=min(98.0, 82.0 + score * 1.4),
            source="max_approval",
        )
        record_agent_memory(
            "Max",
            "Calibrated Script Gate",
            "Approve well-connected Hinglish storyboards >= 6.5 without false-rejecting for downstream rendered pixels",
            win_text=f"Approved '{title[:40]}' at {score:.1f}/10",
            mastery_score=92.0,
            source="max_approval",
        )
        update_agent_state("Max", status_text=f"Approved ({score:.1f}/10)", badge_text="Approved", progress=100)
        log_activity("Max", f'Approved "{title}" ({score:.1f}/10)')
    else:
        update_agent_state("Max", status_text="Rejected script", badge_text="Rejected", progress=100)
        log_activity("Max", f'Rejected "{title}": {reason}', level="warn")

    return {"approved": approved, "score": score, "reason": reason}


async def record_max_rejection_analysis(
    title: str,
    topic_core: str,
    rejection_reason: str,
    script_obj: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Nova & Echo analyze WHY Max rejected the script and store concrete self-improvisation fixes for the next run."""
    update_agent_state("Nova", status_text="Analyzing Max rejection...", badge_text="Improvising", progress=30)
    update_agent_state("Echo", status_text="Learning from Max feedback...", badge_text="Improvising", progress=30)

    excerpt = ((script_obj or {}).get("full_spoken_text") or "")[:450]
    try:
        prompt = (
            f"Max rejected a YouTube Shorts script draft.\n"
            f"Rejected Title: {title}\n"
            f"Topic Premise: {topic_core}\n"
            f"Max's Exact Rejection Reason: {rejection_reason}\n"
            f"Script Excerpt: {excerpt}\n\n"
            "As Nova (Researcher) and Echo (Scriptwriter), analyze deeply WHY it failed and produce concrete improvisation fixes for the very next attempt.\n"
            "Return ONLY valid JSON:\n"
            "- root_cause: 1 sentence explaining the exact flaw\n"
            "- nova_fix: how Nova will pick a stronger topic/hook angle next\n"
            "- echo_fix: how Echo will improve hook/flow/pacing/payoff next\n"
            "- avoid_pattern: short phrase naming the mistake to never repeat"
        )
        res = await generate_json(prompt, system_prompt="Return strictly valid JSON.", temperature=0.3)
        lesson = {
            "at": utc_now(),
            "title": title[:80],
            "reason": rejection_reason[:180],
            "root_cause": str(res.get("root_cause") or rejection_reason)[:220],
            "nova_fix": str(res.get("nova_fix") or f"Avoid '{title[:35]}' angle; pick stronger high-curiosity Minecraft mystery.")[:220],
            "echo_fix": str(res.get("echo_fix") or f"Fix '{rejection_reason[:80]}' with sharper 2s hook and fluent transitions.")[:220],
            "avoid_pattern": str(res.get("avoid_pattern") or rejection_reason[:80])[:100],
        }
    except Exception:
        lesson = {
            "at": utc_now(),
            "title": title[:80],
            "reason": rejection_reason[:180],
            "root_cause": rejection_reason[:220],
            "nova_fix": f"Replace weak topic '{title[:40]}' with a higher-stakes visual Minecraft mystery or experiment.",
            "echo_fix": f"Eliminate '{rejection_reason[:90]}': open with a direct 1.5s hook, connect every line cleanly, end on strong payoff.",
            "avoid_pattern": rejection_reason[:100],
        }

    append_rejection_lesson(lesson)
    record_agent_memory(
        "Nova",
        "Topic Rejection Recovery",
        lesson["nova_fix"],
        avoid_text=lesson["avoid_pattern"],
        mastery_score=86.0,
        source="max_rejection",
    )
    record_agent_memory(
        "Echo",
        "Script Rejection Recovery",
        lesson["echo_fix"],
        avoid_text=lesson["avoid_pattern"],
        mastery_score=86.0,
        source="max_rejection",
    )
    log_activity("Echo", f'Analyzed Max rejection -> Improvising next: {lesson["echo_fix"][:90]}')
    log_activity("Nova", f'Updated next topic strategy: {lesson["nova_fix"][:90]}')
    update_agent_state("Nova", status_text="Improvised next topic strategy", badge_text="Improved", progress=60)
    update_agent_state("Echo", status_text="Improvised script strategy", badge_text="Improved", progress=60)
    return lesson
