"""Visual Matcher: selects fresh images from your Image Pack matching script emotions & words."""
from __future__ import annotations

from collections import Counter
import json
import re
from pathlib import Path
from typing import Any

from backend.db import get_conn, get_kairo_directives, log_activity, record_agent_memory, utc_now
from backend.services.hr_director import get_expert_prompt_brief
from backend.services.image_indexer import analyze_unanalyzed_images
from backend.services.llm_router import generate_json
from backend.services.minecraft_taxonomy import extract_minecraft_subjects

REPEATABLE_ROLES = {"main_character", "meme_reaction"}
MEME_EMOTIONS = {"shocked", "scared", "angry", "mind_blown", "funny", "sad", "crying", "laughing", "speechless", "confused", "evil"}

RELATED_EMOTIONS = {
    "shocked": {"scared", "confused", "pleading"},
    "scared": {"shocked", "evil", "crying"},
    "crying": {"scared", "angry", "speechless"},
    "laughing": {"cool", "evil", "money"},
    "evil": {"angry", "scared", "money"},
    "curious": {"confused", "cool", "shocked"},
    "cool": {"money", "laughing", "curious"},
    "money": {"evil", "cool", "laughing"},
    "angry": {"evil", "crying", "scared"},
    "confused": {"curious", "speechless", "shocked"},
    "speechless": {"confused", "crying", "shocked"},
    "pleading": {"crying", "shocked", "curious"},
}


def _score_image_for_beat(
    img: dict[str, Any],
    beat: dict[str, Any],
    used_non_repeatable: set[str],
    desired_role: str = "",
    prev_image_id: str = "",
    repeat_counts: Counter[str] | None = None,
) -> float:
    img_id = img["id"]
    img_role = img.get("asset_role", "other")
    is_repeatable = img_role in REPEATABLE_ROLES

    # HARD RULES: never repeat consecutively; never repeat non-(main_character | meme_reaction) in same video
    if img_id == prev_image_id:
        return -1_000_000.0
    if not is_repeatable and img_id in used_non_repeatable:
        return -1_000_000.0

    score = 0.0
    beat_emo = str(beat.get("emotion", "curious")).lower().strip()
    img_emos = set(img.get("emotions", []))
    if beat_emo in img_emos:
        score += 4.5
    elif img_emos & RELATED_EMOTIONS.get(beat_emo, set()):
        score += 2.2

    # Role alignment: Main Character vs Meme Reaction vs Unique Topic Minecraft Image
    if desired_role == "character":
        if img_role == "main_character":
            score += 9.0
            if img.get("is_transparent"):
                score += 1.5
        elif img_role == "character_sheet":
            score -= 8.0
        else:
            score -= 3.5
    elif desired_role == "meme":
        if img_role == "meme_reaction":
            score += 10.5
        elif img_role == "main_character":
            score -= 2.5
        elif img_role in ("character_sheet", "collage"):
            score -= 8.0
        else:
            score -= 3.0
    else:  # desired_role == "topic" (or legacy "subject")
        if img_role in ("minecraft_entity", "minecraft_scene"):
            score += 5.5
        elif img_role == "other":
            score += 2.0
        elif img_role == "main_character":
            score -= 6.0
        elif img_role == "meme_reaction":
            score -= 4.5
        if img_role in ("character_sheet", "collage"):
            score -= 8.0
        if img.get("pack_id") == "pack_web_scouted":
            score += 1.8

    # Keyword + spoken word token overlap
    beat_tokens = set(beat.get("visual_keywords", []))
    beat_tokens |= set(re.findall(r"[a-zA-Z0-9\u0900-\u097F]{3,}", str(beat.get("spoken_text_roman") or beat.get("spoken_text", "")).lower()))
    beat_tokens |= set(re.findall(r"[a-zA-Z0-9\u0900-\u097F]{3,}", str(beat.get("caption_text", "")).lower()))
    beat_tokens |= set(re.findall(r"[a-zA-Z0-9_]{3,}", str(beat.get("visual_intent", "")).lower()))
    if beat.get("visual_entity"):
        beat_tokens |= {w for w in re.split(r"[_\-\s]+", str(beat["visual_entity"]).lower()) if len(w) >= 3}

    img_tokens = set(img.get("keywords", []))
    img_tokens |= set(re.findall(r"[a-zA-Z0-9\u0900-\u097F]{3,}", str(img.get("caption", "")).lower()))
    img_tokens |= set(re.findall(r"[a-zA-Z0-9\u0900-\u097F]{3,}", str(img.get("file_name", "")).lower()))

    exact_hits = len(beat_tokens & img_tokens)
    score += exact_hits * 2.8

    # Strong boost when image matches the exact spoken Minecraft mob, structure, biome, tool, or item!
    spoken_combined = f"{beat.get('visual_entity', '')} {beat.get('spoken_text_roman', '')} {beat.get('spoken_text', '')} {beat.get('visual_intent', '')}"
    beat_subjects = extract_minecraft_subjects(spoken_combined)
    hay_img = f"{img.get('file_name', '')} {img.get('caption', '')} {' '.join(img.get('keywords', []))}".lower().replace("_", " ")
    for sub in beat_subjects:
        sid = sub["id"]
        if sid in img_tokens or sid.replace("_", " ") in hay_img:
            score += 10.5
        elif all(tok in hay_img for tok in sid.split("_") if len(tok) >= 3):
            score += 8.0

    for bt in beat_tokens:
        if len(bt) < 4:
            continue
        if any(bt[:4] in it for it in img_tokens):
            score += 0.7

    if img.get("analysis_source") == "vision_ai":
        score += 1.2
    elif img.get("analyzed"):
        score += 0.6

    # Distribute repeatable images (characters & memes) evenly so different poses/memes shine
    rep_used = (repeat_counts or {}).get(img_id, 0)
    if rep_used > 0:
        score -= rep_used * 8.5

    score -= min(2.2, img.get("usage_count", 0) * 0.28)
    return score


async def match_images_to_beats(
    aligned_beats: list[dict[str, Any]],
    worker_name: str = "Mika",
    on_beat_progress: Any = None,
    scouted_hints: dict[int, str] | None = None,
    beat_entities: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """Analyze pending pack images if needed, then match best images to every timed script beat."""
    # Ensure at least a fresh batch of unanalyzed images gets Vision-tagged before selection
    with get_conn() as conn:
        unanalyzed_cnt = conn.execute("SELECT COUNT(*) FROM image_assets WHERE analyzed = 0").fetchone()[0]
    if unanalyzed_cnt > 0:
        try:
            await analyze_unanalyzed_images(batch_size=5, max_items=30)
        except Exception:
            pass

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.* FROM image_assets a
            LEFT JOIN image_packs p ON p.id = a.pack_id
            WHERE COALESCE(p.status, 'ready') != 'disabled'
            """
        ).fetchall()

    all_images = []
    for r in rows:
        if not Path(r["file_path"]).exists():
            continue
        all_images.append({
            "id": r["id"],
            "pack_id": r["pack_id"],
            "file_path": r["file_path"],
            "file_name": r["file_name"],
            "thumb_path": r["thumb_path"],
            "caption": r["caption"],
            "emotions": json.loads(r["emotions_json"] or "[]"),
            "keywords": json.loads(r["keywords_json"] or "[]"),
            "energy": r["energy"],
            "asset_role": r["asset_role"] or "other",
            "is_transparent": bool(r["is_transparent"]),
            "analyzed": bool(r["analyzed"]),
            "analysis_source": r["analysis_source"] or "heuristic",
            "usage_count": r["usage_count"],
        })

    if not all_images:
        raise RuntimeError("No images found in your Image Package! Upload images or link your Image Pack folder first.")

    kairo = get_kairo_directives()
    try:
        target_char_ratio = max(0.25, min(0.45, float(kairo.get("target_character_ratio") or 0.35)))
    except Exception:
        target_char_ratio = 0.35

    has_main_char = any(im["asset_role"] == "main_character" for im in all_images)
    has_memes = any(im["asset_role"] == "meme_reaction" for im in all_images)
    available_topic_count = sum(1 for im in all_images if im["asset_role"] not in REPEATABLE_ROLES and im["asset_role"] not in ("character_sheet", "collage"))

    desired_roles: list[str] = []
    char_streak = 0
    meme_streak = 0
    char_total = 0
    meme_total = 0
    topic_total = 0
    target_memes = max(2, int(round(len(aligned_beats) * 0.24))) if has_memes else 0
    target_chars = max(2, int(round(len(aligned_beats) * target_char_ratio))) if has_main_char else 0

    for idx, beat in enumerate(aligned_beats):
        ent_check = (beat_entities or {}).get(idx) or str(beat.get("visual_entity") or "").strip()
        raw_role = str(beat.get("visual_role") or "").lower().strip()
        emo = str(beat.get("emotion") or "curious").lower().strip()

        if has_memes and raw_role == "meme" and meme_streak == 0:
            role = "meme"
        elif ent_check and topic_total < available_topic_count:
            role = "topic"
        elif has_main_char and raw_role == "character" and char_streak < 2 and char_total < target_chars + 2:
            role = "character"
        elif has_memes and emo in MEME_EMOTIONS and meme_streak == 0 and meme_total < target_memes and idx > 0 and idx % 4 == 2:
            role = "meme"
        elif has_main_char and (idx == 0 or idx == len(aligned_beats) - 1) and char_streak == 0:
            role = "character"
        elif topic_total < available_topic_count:
            role = "topic"
        elif has_memes and meme_streak == 0:
            role = "meme"
        elif has_main_char:
            role = "character"
        else:
            role = "topic"

        if role == "character":
            char_streak += 1
            meme_streak = 0
            char_total += 1
        elif role == "meme":
            meme_streak += 1
            char_streak = 0
            meme_total += 1
        else:
            char_streak = 0
            meme_streak = 0
            topic_total += 1
        desired_roles.append(role)

    # Guarantee at least a couple situational memes & character beats when pack supports them
    if has_memes and meme_total < min(3, len(aligned_beats) // 5):
        for idx, beat in enumerate(aligned_beats):
            if desired_roles[idx] == "topic" and not str(beat.get("visual_entity") or "").strip():
                if idx > 0 and desired_roles[idx - 1] != "meme" and (idx + 1 >= len(desired_roles) or desired_roles[idx + 1] != "meme"):
                    if str(beat.get("emotion", "")).lower() in MEME_EMOTIONS or idx % 4 == 2:
                        desired_roles[idx] = "meme"
                        meme_total += 1
                        if meme_total >= max(3, len(aligned_beats) // 4):
                            break

    # Step 1: Fast algorithmic shortlist respecting strict no-repeat for non-meme/non-character images
    hints = scouted_hints or {}
    shortlists: list[list[dict[str, Any]]] = []
    used_non_rep_temp: set[str] = set()
    rep_temp: Counter[str] = Counter()
    prev_temp = ""
    for idx, beat in enumerate(aligned_beats):
        hinted_id = hints.get(idx)
        drole = desired_roles[idx]
        ranked = sorted(
            all_images,
            key=lambda im: _score_image_for_beat(
                im,
                beat,
                used_non_rep_temp,
                desired_role=drole,
                prev_image_id=prev_temp,
                repeat_counts=rep_temp,
            ) + (6.0 if hinted_id and im["id"] == hinted_id else 0.0),
            reverse=True,
        )
        top_k = [im for im in ranked[:5] if _score_image_for_beat(im, beat, used_non_rep_temp, drole, prev_temp, rep_temp) > -500_000]
        if not top_k:
            top_k = [im for im in ranked[:3] if im["asset_role"] in REPEATABLE_ROLES and im["id"] != prev_temp] or ranked[:3]
        if top_k:
            chosen = top_k[0]
            prev_temp = chosen["id"]
            if chosen["asset_role"] in REPEATABLE_ROLES:
                rep_temp[chosen["id"]] += 1
            else:
                used_non_rep_temp.add(chosen["id"])
        shortlists.append(top_k)

    # Step 2: Fast compact LLM semantic pass over unpinned beats (top-3 candidates, 18s budget)
    llm_picks: dict[int, str] = {}
    mika_brief = get_expert_prompt_brief("Mika")
    try:
        beat_briefs = []
        for idx, (beat, cands) in enumerate(zip(aligned_beats, shortlists)):
            if hints.get(idx) or len(beat_briefs) >= 18:
                continue
            beat_briefs.append({
                "i": idx,
                "txt": str(beat.get("spoken_text_roman") or beat.get("spoken_text", ""))[:45],
                "emo": beat.get("emotion", ""),
                "role": desired_roles[idx],
                "cands": [
                    {"id": c["id"], "r": c["asset_role"], "cap": str(c["caption"])[:42]}
                    for c in cands[:3]
                ],
            })
        if beat_briefs:
            prompt = (
                f"{mika_brief[:260]}\n"
                "Pick best image id `image_id` for each beat index `i`:\n"
                "- 'character': matching 'main_character' pose\n"
                "- 'meme': matching 'meme_reaction'\n"
                "- 'topic': unique minecraft image (NEVER reuse non-meme/non-char ID!)\n"
                f"{json.dumps(beat_briefs, ensure_ascii=False)}\n"
                "Return JSON `selections`: [{beat_index, image_id}]."
            )
            res = await generate_json(prompt, system_prompt="Return JSON only.", temperature=0.25, timeout_sec=18.0)
            for item in res.get("selections", []):
                llm_picks[int(item["beat_index"])] = str(item["image_id"])
    except Exception:
        pass

    # Step 3: Finalize beat-by-beat image mapping enforcing ZERO illegal repeats
    used_non_repeatable: set[str] = set()
    used_all: set[str] = set()
    repeat_counts: Counter[str] = Counter()
    prev_img_id = ""
    matched_beats: list[dict[str, Any]] = []
    img_by_id = {im["id"]: im for im in all_images}

    for idx, beat in enumerate(aligned_beats):
        drole = desired_roles[idx]
        hint_id = hints.get(idx)
        picked_id = hint_id or llm_picks.get(idx)
        picked = img_by_id.get(picked_id) if picked_id else None

        def _is_valid_pick(cand: dict[str, Any] | None) -> bool:
            if not cand:
                return False
            cid = cand["id"]
            crole = cand.get("asset_role", "other")
            if cid == prev_img_id:
                return False
            if crole not in REPEATABLE_ROLES and cid in used_non_repeatable:
                return False
            # If user requested meme or character and hint wasn't explicitly set, respect role when pool exists
            if not (hint_id and cid == hint_id):
                if drole == "character" and has_main_char and crole != "main_character":
                    return False
                if drole == "meme" and has_memes and crole != "meme_reaction":
                    return False
                if drole == "topic" and cand.get("asset_role") in REPEATABLE_ROLES and len(used_non_repeatable) < available_topic_count:
                    return False
            return True

        if not _is_valid_pick(picked):
            ranked = sorted(
                all_images,
                key=lambda im: _score_image_for_beat(
                    im,
                    beat,
                    used_non_repeatable,
                    desired_role=drole,
                    prev_image_id=prev_img_id,
                    repeat_counts=repeat_counts,
                ),
                reverse=True,
            )
            valid_cands = [im for im in ranked if _score_image_for_beat(im, beat, used_non_repeatable, drole, prev_img_id, repeat_counts) > -500_000]
            if valid_cands:
                picked = valid_cands[0]
            else:
                # Only repeatable roles (main_character / meme_reaction) can fill extra beats once all unique topic assets are exhausted
                rep_cands = [im for im in ranked if im.get("asset_role") in REPEATABLE_ROLES and im["id"] != prev_img_id]
                picked = rep_cands[0] if rep_cands else next((im for im in ranked if im["id"] != prev_img_id), ranked[0])

        prev_img_id = picked["id"]
        used_all.add(picked["id"])
        if picked["asset_role"] in REPEATABLE_ROLES:
            repeat_counts[picked["id"]] += 1
        else:
            used_non_repeatable.add(picked["id"])

        mb = dict(beat)
        mb["beat_index"] = idx
        mb["desired_role"] = drole
        mb["image_id"] = picked["id"]
        mb["image_path"] = picked["file_path"]
        mb["image_name"] = picked["file_name"]
        mb["thumb_path"] = picked["thumb_path"]
        mb["image_caption"] = picked["caption"]
        mb["asset_role"] = picked["asset_role"]
        mb["is_transparent"] = picked["is_transparent"]
        matched_beats.append(mb)

        if on_beat_progress:
            await on_beat_progress(idx + 1, len(aligned_beats), mb)

    now = utc_now()
    with get_conn() as conn:
        for iid in used_all:
            conn.execute(
                "UPDATE image_assets SET usage_count = usage_count + 1, last_used_at = ? WHERE id = ?",
                (now, iid),
            )

    role_stats = Counter(mb["asset_role"] for mb in matched_beats)
    record_agent_memory(
        worker_name,
        "Visual Variety & Meme Mix",
        f"Matched {role_stats.get('main_character', 0)} character, {role_stats.get('meme_reaction', 0)} meme, and {len(used_non_repeatable)} unique topic images with ZERO topic repeats",
        win_text=f"{len(matched_beats)} rapid visual beats ready",
        mastery_score=93.0,
        source="visual_matcher",
    )
    log_activity(
        worker_name,
        f"Matched {len(matched_beats)} visuals: {role_stats.get('main_character', 0)} character, {role_stats.get('meme_reaction', 0)} meme, {len(used_non_repeatable)} unique MC topic imgs (0 topic repeats)",
    )
    return matched_beats
