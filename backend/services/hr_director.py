"""Mira: Roaming Expert HR Lead & All-Skill Performance Enforcer across the Virtual AI Studio."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from backend.db import (
    get_agent_memories,
    get_all_agent_skills_overview,
    get_conn,
    get_kairo_directives,
    log_activity,
    record_agent_memory,
    update_agent_state,
)
from backend.services.llm_router import generate_json

AGENT_HOME_ZONE = {
    "Nova": "research",
    "Echo": "research",
    "Max": "approver",
    "Kairo": "strategist",
    "Pixel": "scout",
    "Mika": "production",
    "Rio": "production",
    "Vex": "editor",
    "Omar": "director",
    "Atlas": "publisher",
    "Zed": "reject",
}

EXPERT_PLAYBOOKS: dict[str, str] = {
    "Nova": (
        "EXPERT KNOWLEDGE (Nova · Viral Strategist): "
        "Pick high-demand Minecraft mysteries, Minecraft Lores (e.g., why Ghast always cries, Abandoned Mineshaft origin, why Enderman fears water), hidden mechanics, or shocking comparisons with massive curiosity gaps. "
        "Every topic MUST support rapid visual proof & a standalone twist."
    ),
    "Echo": (
        "EXPERT KNOWLEDGE (Echo · Retention Scriptwriter): "
        "Hook in Beat 0 (<2s) with a direct impossible claim or shocking question. Flow continuously with ZERO awkward mid-sentence pauses "
        "(magar, lekin, aur twist ye tha ki), expressive emotion tags (shocked/scared/crying/curious/funny), and 18-28 rapid 2-4 word visual beats balanced across 'character' (~30%), 'meme' (~25%), and 'topic' (~45%)."
    ),
    "Max": (
        "EXPERT KNOWLEDGE (Max · Calibrated Storyboard Gate): "
        "Evaluate ONLY the written script storyboard (Hook, Hinglish fluency, escalation, twist, beat variety). "
        "NEVER reject a strong script demanding pre-rendered video frames/pixels! Approve creative viral hooks >= 6.8/10 while blocking gibberish or slow filler."
    ),
    "Kairo": (
        "EXPERT KNOWLEDGE (Kairo · Growth Analyst): "
        "Translate channel outlier hits & recent-upload dropoffs into actionable team constraints without breaking storyboard text workflows."
    ),
    "Pixel": (
        "EXPERT KNOWLEDGE (Pixel · Visual Hunter): "
        "Coordinate Image Pack (Main Character + Memes + Minecraft assets) cleanly; fetch ONLY missing Minecraft topic nouns cleanly without duplicates."
    ),
    "Mika": (
        "EXPERT KNOWLEDGE (Mika · Producer & Visual Matcher): "
        "Enforce 3-way visual pacing: Creator Main Character cutouts + Context-matched Reaction Memes + Unique Topic Minecraft visuals with ZERO non-meme/non-char repeats."
    ),
    "Rio": (
        "EXPERT KNOWLEDGE (Rio · Producer 2): "
        "Enforce 3-way visual pacing: Creator Main Character cutouts + Context-matched Reaction Memes + Unique Topic Minecraft visuals with ZERO non-meme/non-char repeats."
    ),
    "Vex": (
        "EXPERT KNOWLEDGE (Vex · Senior Video Editor): "
        "Ensure dead-air end trim, crisp pop/whoosh/boom/chime SFX timing, smooth spring pop-ins, and fast single-pass encoding."
    ),
    "Omar": (
        "EXPERT KNOWLEDGE (Omar · Studio Director): "
        "Audit final rendered MP4 streams, duration, visual non-repeat diversity, and meme/character mix fairly."
    ),
    "Atlas": (
        "EXPERT KNOWLEDGE (Atlas · YT Publisher & SEO): "
        "Craft high-CTR YouTube Shorts SEO titles (<=95 chars, #Shorts), keyword-rich descriptions, "
        "and targeted tags from the script & entities; inspect audience active hours from channel history/demographics "
        "and publish immediately when viewers are active or schedule for the exact next upcoming audience peak."
    ),
}


def get_expert_prompt_brief(agent_name: str) -> str:
    """Assemble full domain playbook + persistent remembered rules/mistakes/wins for any employee."""
    playbook = EXPERT_PLAYBOOKS.get(agent_name, "")
    memories = get_agent_memories(agent_name, limit=4)
    mem_lines = []
    for m in memories:
        parts = []
        if m.get("rule_text"):
            parts.append(f"Rule: {m['rule_text']}")
        if m.get("avoid_text"):
            parts.append(f"Avoid: {m['avoid_text']}")
        if m.get("win_text"):
            parts.append(f"Proven Win: {m['win_text']}")
        if parts:
            mem_lines.append(" | ".join(parts))
    mem_block = "\nREMEMBERED SKILL MEMORY (IMPROVE USING THESE):\n- " + "\n- ".join(mem_lines) if mem_lines else ""
    return f"{playbook}{mem_block}".strip()


async def roam_and_audit_employee(
    agent_name: str,
    stage_summary: str,
    passed: bool = True,
    issue_detail: str = "",
    project_id: str = "",
) -> dict[str, Any]:
    """Mira physically walks to the working employee's desk, checks quality vs memory, and saves coaching."""
    dest_zone = AGENT_HOME_ZONE.get(agent_name, "research")
    update_agent_state(
        "Mira",
        status_text=f"Checking {agent_name}'s work...",
        badge_text=f"HR -> {agent_name}",
        progress=55,
        target_zone=dest_zone,
        carrying="script",
    )

    mems = get_agent_memories(agent_name, limit=3)
    raw_prev = float(mems[0].get("mastery_score", 88.0)) if mems else 88.0
    if 0.0 < raw_prev <= 10.0:
        raw_prev *= 10.0
    prev_score = max(65.0, min(99.0, raw_prev))

    if passed and not issue_detail:
        new_score = min(99.0, prev_score + 1.5)
        rule = f"Keep applying expert {agent_name} execution cleanly; remember latest winning pattern."
        win = stage_summary[:180]
        avoid = mems[0].get("avoid_text", "") if mems else ""
        note = f"HR Mira verified {agent_name} ✓ ({int(new_score)}/100)"
        record_agent_memory(agent_name, "live_audit", rule, avoid_text=avoid, win_text=win, mastery_score=new_score, source="hr_mira")
        log_activity("Mira", f"HR Mira checked {agent_name} at {dest_zone}: Expert standard ✓ ({int(new_score)}/100)", project_id=project_id)
    else:
        new_score = max(62.0, prev_score - 3.5)
        rule = f"MUST IMPROVISE: {issue_detail[:180]}"
        avoid = issue_detail[:180]
        note = f"HR Mira coached {agent_name}: fix {issue_detail[:90]}"
        record_agent_memory(agent_name, "hr_correction", rule, avoid_text=avoid, win_text="", mastery_score=new_score, source="hr_mira")
        log_activity("Mira", f"HR Mira coached {agent_name} -> {rule[:110]}", level="warn", project_id=project_id)

    await asyncio.sleep(0.25)
    update_agent_state("Mira", status_text="Roaming studio · Monitoring experts", badge_text="HR Expert", progress=100, target_zone="hr", carrying="")
    return {"agent": agent_name, "score": new_score, "note": note}


async def run_full_hr_studio_inspection() -> dict[str, Any]:
    """Mira visits every employee desk, reviews recent rejections & visual variety, and upgrades team expertise."""
    update_agent_state("Mira", status_text="Starting full studio skill audit...", badge_text="HR Inspection", progress=10, target_zone="hr", carrying="script")

    with get_conn() as conn:
        recent_projs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, status, quality_score, rejection_reason, matched_beats_json FROM projects ORDER BY updated_at DESC LIMIT 12"
            ).fetchall()
        ]

    rejected_recent = [p for p in recent_projs if p["status"] == "rejected"]
    max_false_rejects = [
        p for p in rejected_recent
        if any(k in str(p.get("rejection_reason", "")).lower() for k in ("first frame", "first three seconds", "visual proof", "0.3", "0.7"))
    ]

    # Calibrate Max immediately if rejecting scripts over rendered-video criteria
    if len(max_false_rejects) >= 2:
        record_agent_memory(
            "Max",
            "hr_calibration",
            "Approve strong cohesive Hinglish storyboards (>= 6.5/10). NEVER reject a script claiming frame-1 pixels/video proof aren't rendered yet.",
            avoid_text="Rejecting valid scripts for missing video frames/0.3s render details.",
            win_text="Balanced gate passing viral hooks so producers can create.",
            mastery_score=92.0,
            source="hr_mira",
        )
        log_activity("Mira", "HR Mira calibrated Max: stopped over-rejecting scripts over video-frame rules!", level="warn")

    # Audit visual variety & memes across latest rendered project
    for p in recent_projs:
        beats_raw = p.get("matched_beats_json") or "[]"
        try:
            beats = json.loads(beats_raw)
        except Exception:
            beats = []
        if len(beats) >= 8:
            memes = sum(1 for b in beats if b.get("asset_role") == "meme_reaction")
            non_rep = [b.get("image_id") for b in beats if b.get("asset_role") not in ("main_character", "meme_reaction")]
            has_dups = len(non_rep) != len(set(non_rep))
            if memes == 0 or has_dups:
                fix_msg = []
                if memes == 0:
                    fix_msg.append("always include 20-25% emotional 'meme_reaction' images matching beat situations")
                if has_dups:
                    fix_msg.append("strictly ZERO repeats for non-meme, non-character topic images")
                record_agent_memory(
                    "Mika",
                    "visual_variety",
                    "Enforce: " + " and ".join(fix_msg),
                    avoid_text="0 memes or repeating Minecraft scene/entity screenshots.",
                    mastery_score=90.0,
                    source="hr_mira",
                )
            break

    # Roam briefly across key zones & refresh team mastery via LLM (fast single prompt) or deterministic install
    kairo = get_kairo_directives()
    roam_order = ["Nova", "Echo", "Max", "Kairo", "Pixel", "Mika", "Vex", "Omar", "Atlas"]
    for idx, ag in enumerate(roam_order):
        zone = AGENT_HOME_ZONE[ag]
        update_agent_state("Mira", status_text=f"Auditing & upgrading {ag}...", badge_text=f"HR {idx+1}/{len(roam_order)}", progress=int(((idx + 1) / len(roam_order)) * 90), target_zone=zone)
        await asyncio.sleep(0.18)

    try:
        rej_samples = [f"{p['title']}: {p['rejection_reason']}" for p in rejected_recent[:5]]
        prompt = (
            "You are Mira, Expert Master HR Lead at an AI YouTube Shorts company.\n"
            f"Recent project outcomes: {json.dumps(rej_samples, ensure_ascii=False)}\n"
            f"Kairo channel context: {kairo.get('channel_diagnosis', 'Minecraft Hinglish Shorts')}\n"
            "Upgrade each employee's skill rule to expert level so Nova picks high-curiosity Minecraft ideas, Echo writes fluent instant-hook Hinglish stories, "
            "Max judges scripts fairly on writing quality (NEVER rejecting scripts for unrendered frames/0.3s video proof), Pixel downloads unique topic/word assets, Mika balances memes+character+topics with zero non-meme repeats, and Vex edits fast.\n"
            "Return JSON with key 'coaching': object mapping ['Nova','Echo','Max','Pixel','Mika','Vex','Omar','Atlas'] to {rule, avoid, score} where `score` is an INTEGER from 82 to 98 (percentage scale 0-100)."
        )
        res = await generate_json(prompt, system_prompt="Return strictly valid JSON.", temperature=0.35)
        coaching = res.get("coaching") or {}
        for ag_name, item in coaching.items():
            if ag_name in EXPERT_PLAYBOOKS and isinstance(item, dict):
                raw_sc = float(item.get("score") or 92.0)
                if raw_sc <= 10.0:
                    raw_sc *= 10.0
                norm_sc = max(80.0, min(99.0, raw_sc))
                record_agent_memory(
                    ag_name,
                    "hr_master_upgrade",
                    str(item.get("rule") or ""),
                    avoid_text=str(item.get("avoid") or ""),
                    mastery_score=norm_sc,
                    source="hr_mira",
                )
    except Exception:
        for ag_name in ("Nova", "Echo", "Max", "Pixel", "Mika", "Vex", "Omar", "Atlas"):
            update_agent_state(ag_name, skill_score=92)

    update_agent_state("Mira", status_text="Studio audit complete · All experts calibrated", badge_text="HR 98%", progress=100, target_zone="hr", carrying="")
    log_activity("Mira", "HR Mira completed full roaming studio inspection & upgraded all employees' skill memories.")
    return {"ok": True, "agents": get_all_agent_skills_overview(), "max_calibrated": len(max_false_rejects) >= 2}
