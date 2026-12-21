"""Strict 3-Category Semantic Visual Matcher + Visual Plan Validator.

Enforces ONLY these three uploaded image categories:
  A. script_related   (minecraft_entity, minecraft_scene, uploaded non-char/non-meme images)
  B. main_character   (uploaded main_character poses/expressions — kept visually consistent)
  C. meme             (meme_reaction — used selectively on punchlines/reactions only)

Never forces low-relevance/random unrelated images onto a beat. When no script-related
image passes the relevance threshold, leaves the main card blank so the gameplay background
and main character carry the scene cleanly.
"""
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
from backend.services.media_verifier import resolve_local_media_path, verify_image_file
from backend.services.minecraft_taxonomy import extract_minecraft_subjects

REPEATABLE_ROLES = {"main_character", "meme_reaction"}
EXCLUDED_ROLES = {"character_sheet", "collage"}
MEME_EMOTIONS = {
    "shocked", "scared", "angry", "mind_blown", "funny",
    "sad", "crying", "laughing", "speechless", "confused", "evil",
}

MIN_SCRIPT_RELEVANCE = 3.2
MIN_MEME_RELEVANCE = 5.0
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "what", "when", "where",
    "bhai", "guys", "kya", "hai", "hain", "tha", "thi", "the", "mein", "andar", "bahar",
    "ek", "aur", "par", "liye", "nahi", "kar", "karo", "hua", "hue", "dekho", "abhi",
    "bahut", "wala", "wali", "wale", "iska", "uska", "yeh", "woh", "jab", "tab", "phir",
    "mein", "ko", "ka", "ki", "ke", "se", "toh", "bhi", "sab", "koi", "kuch", "hot",
    "gaya", "gayi", "gaye", "raha", "rahi", "karna", "kiya", "baad", "pehle", "jaise",
    "kyun", "lekin", "bilkul", "sach", "puri", "poora", "bada", "badi", "chota", "choti",
    "dekha", "suna", "bola", "aaya", "aayi", "hota", "hoti", "hote", "kaun", "kaisa", "kaise",
    "image", "asset", "png", "jpg", "jpeg", "webp", "minecraft", "cimg", "pack",
}

# Hindi / Hinglish -> English semantic synonym expansion for accurate script-to-image matching
HINGLISH_SYNONYMS: dict[str, set[str]] = {
    "minar": {"tower", "castle", "fortress"},
    "tower": {"tower", "minar", "spire", "castle"},
    "kamra": {"room", "chamber", "basement", "secret"},
    "room": {"room", "chamber", "interior", "secret"},
    "secret": {"secret", "hidden", "mystery", "raaz"},
    "raaz": {"secret", "mystery", "hidden", "cursed"},
    "mysterious": {"mystery", "secret", "cursed", "dark", "creepy", "haunted"},
    "mystery": {"mystery", "secret", "cursed", "creepy"},
    "gufa": {"cave", "mineshaft", "underground", "dungeon"},
    "cave": {"cave", "underground", "mineshaft", "dark"},
    "darwaza": {"door", "gate", "portal", "entrance"},
    "door": {"door", "gate", "entrance", "portal"},
    "darawna": {"scary", "horror", "creepy", "cursed", "monster"},
    "khaufnak": {"scary", "horror", "creepy", "cursed", "monster"},
    "shraapit": {"cursed", "haunted", "creepy", "horror"},
    "cursed": {"cursed", "haunted", "creepy", "horror", "mystery"},
    "ghar": {"house", "home", "base", "building"},
    "kila": {"castle", "fortress", "stronghold"},
    "mandir": {"temple", "pyramid", "shrine"},
    "shehar": {"city", "village", "town"},
    "jungle": {"forest", "jungle", "biome", "woods"},
    "pani": {"water", "ocean", "sea", "river"},
    "aag": {"fire", "lava", "nether", "flame"},
    "talwar": {"sword", "blade", "weapon"},
    "heera": {"diamond", "gem", "ore"},
    "sona": {"gold", "golden", "treasure"},
    "bhoot": {"ghost", "herobrine", "horror", "spirit"},
    "zinda": {"alive", "living", "mob"},
    "dhamaka": {"explosion", "tnt", "boom", "creeper"},
    "chup": {"hidden", "secret", "silent"},
    "mila": {"found", "discover", "secret"},
    "khatarnak": {"dangerous", "scary", "monster", "warden", "boss"},
    "hasna": {"laugh", "funny", "lol", "meme"},
    "hasi": {"laugh", "funny", "lol", "meme"},
    "pagal": {"crazy", "funny", "shocked", "meme"},
    "rone": {"cry", "sad", "crying"},
    "gussa": {"angry", "mad", "rage"},
    "shock": {"shocked", "surprise", "wtf", "omg", "mind_blown"},
}

RELATED_EMOTIONS = {
    "shocked": {"scared", "confused", "pleading", "mind_blown"},
    "scared": {"shocked", "evil", "crying"},
    "crying": {"scared", "angry", "speechless", "sad"},
    "laughing": {"cool", "evil", "money", "funny"},
    "funny": {"laughing", "cool", "confused"},
    "evil": {"angry", "scared", "money"},
    "curious": {"confused", "cool", "shocked"},
    "cool": {"money", "laughing", "curious"},
    "money": {"evil", "cool", "laughing"},
    "angry": {"evil", "crying", "scared"},
    "confused": {"curious", "speechless", "shocked"},
    "speechless": {"confused", "crying", "shocked"},
    "pleading": {"crying", "shocked", "curious"},
    "sad": {"crying", "speechless"},
    "mind_blown": {"shocked", "curious", "cool"},
}

MEME_TEXT_MARKERS = (
    "bhai kya", "wtf", "lol", "lmao", "bruh", "plot twist", "rip", "f in chat",
    "moye", "giga", "sigma", "shocked", "unbelievable", "dimag", "pagal",
    "khatam", "tata", "bye", "op bhai", "oops", "fail", "troll", "joke", "funny",
)


def _strict_category(asset_role: str) -> str:
    """Map raw asset_role into strictly one of: main_character | meme | script_related | excluded."""
    r = (asset_role or "").strip().lower()
    if r == "main_character":
        return "main_character"
    if r == "meme_reaction":
        return "meme"
    if r in EXCLUDED_ROLES:
        return "excluded"
    return "script_related"


def _tokenize_with_synonyms(text: str) -> set[str]:
    raw = set(re.findall(r"[a-zA-Z0-9\u0900-\u097F]{2,}", str(text or "").lower()))
    tokens = {t for t in raw if t not in STOPWORDS and len(t) >= 3}
    expanded = set(tokens)
    for t in list(tokens):
        for syn in HINGLISH_SYNONYMS.get(t, ()):
            expanded.add(syn)
    return expanded


def _beat_tokens(beat: dict[str, Any]) -> tuple[set[str], list[dict[str, Any]]]:
    parts = [
        str(beat.get("visual_entity") or ""),
        str(beat.get("spoken_text_roman") or beat.get("spoken_text") or ""),
        str(beat.get("caption_text") or ""),
        str(beat.get("visual_intent") or ""),
        " ".join(str(k) for k in (beat.get("visual_keywords") or [])),
    ]
    combined = " ".join(parts)
    tokens = _tokenize_with_synonyms(combined)
    subjects = extract_minecraft_subjects(combined)
    return tokens, subjects


def _image_tokens(img: dict[str, Any]) -> set[str]:
    parts = [
        " ".join(str(k) for k in (img.get("keywords") or [])),
        str(img.get("caption") or ""),
        str(img.get("file_name") or "").replace("_", " ").replace("-", " "),
    ]
    return _tokenize_with_synonyms(" ".join(parts))


def _is_meme_appropriate(beat: dict[str, Any], beat_index: int, total_beats: int) -> bool:
    if beat_index == 0 and total_beats > 2:
        return False
    raw_role = str(beat.get("visual_role") or "").lower().strip()
    if raw_role == "meme":
        return True
    emo = str(beat.get("emotion") or "").lower().strip()
    txt = str(beat.get("spoken_text_roman") or beat.get("spoken_text") or beat.get("caption_text") or "").lower()
    if any(m in txt for m in MEME_TEXT_MARKERS):
        return True
    if emo in ("funny", "laughing", "mind_blown", "speechless", "shocked", "scared", "angry", "confused", "crying"):
        return True
    return False


def _score_script_related(
    img: dict[str, Any],
    beat: dict[str, Any],
    beat_toks: set[str],
    beat_subjects: list[dict[str, Any]],
    used_topic_ids: set[str],
    prev_image_id: str,
) -> tuple[float, list[str]]:
    """Return (semantic_relevance_score, reason_parts) strictly based on narration match."""
    iid = img["id"]
    if iid == prev_image_id or iid in used_topic_ids:
        return -1_000_000.0, ["already_used"]

    reasons: list[str] = []
    score = 0.0
    img_toks = _image_tokens(img)
    exact_hits = sorted(beat_toks & img_toks)
    if exact_hits:
        score += len(exact_hits) * 3.2
        reasons.append(f"keyword_match:{','.join(exact_hits[:4])}")

    hay_img = f"{img.get('file_name', '')} {img.get('caption', '')} {' '.join(img.get('keywords', []))}".lower().replace("_", " ")
    for sub in beat_subjects:
        sid = sub["id"]
        if sid in img_toks or sid.replace("_", " ") in hay_img:
            score += 11.0
            reasons.append(f"entity:{sid}")
        elif all(tok in hay_img for tok in sid.split("_") if len(tok) >= 3):
            score += 8.0
            reasons.append(f"entity_partial:{sid}")

    # Prefix similarity for mild spelling variants (e.g. towers/tower, rooms/room)
    if not exact_hits:
        prefix_hits = []
        for bt in beat_toks:
            if len(bt) < 5:
                continue
            if any(bt[:5] == it[:5] for it in img_toks if len(it) >= 5):
                prefix_hits.append(bt)
        if prefix_hits:
            score += len(prefix_hits) * 2.0
            reasons.append(f"stem_match:{','.join(sorted(prefix_hits)[:3])}")

    # Mild tie-breaker bonuses ONLY if actual semantic match already exists
    if score > 0:
        beat_emo = str(beat.get("emotion") or "curious").lower().strip()
        img_emos = set(img.get("emotions") or [])
        if beat_emo in img_emos:
            score += 1.5
            reasons.append(f"emotion:{beat_emo}")
        elif img_emos & RELATED_EMOTIONS.get(beat_emo, set()):
            score += 0.7
        if img.get("analysis_source") == "vision_ai":
            score += 0.8
        score -= min(1.5, float(img.get("usage_count") or 0) * 0.2)

    return score, reasons


def _score_meme(
    img: dict[str, Any],
    beat: dict[str, Any],
    beat_toks: set[str],
    prev_image_id: str,
    repeat_counts: Counter[str],
) -> tuple[float, list[str]]:
    iid = img["id"]
    if iid == prev_image_id:
        return -1_000_000.0, ["consecutive_repeat"]
    score = 0.0
    reasons: list[str] = []
    beat_emo = str(beat.get("emotion") or "").lower().strip()
    img_emos = set(img.get("emotions") or [])
    if beat_emo in img_emos:
        score += 5.5
        reasons.append(f"meme_emotion:{beat_emo}")
    elif img_emos & RELATED_EMOTIONS.get(beat_emo, set()):
        score += 3.0
        reasons.append("meme_related_emotion")
    hits = sorted(beat_toks & _image_tokens(img))
    if hits:
        score += len(hits) * 3.0
        reasons.append(f"meme_match:{','.join(hits[:3])}")
    if str(beat.get("visual_role") or "").lower().strip() == "meme" and score > 0:
        score += 2.5
        reasons.append("script_requested_meme")
    score -= repeat_counts.get(iid, 0) * 4.5
    return score, reasons


def _pick_character_pose(
    char_images: list[dict[str, Any]],
    beat: dict[str, Any],
    prev_char_id: str,
    char_counts: Counter[str],
) -> tuple[dict[str, Any] | None, str]:
    if not char_images:
        return None, "no_main_character_uploaded"

    beat_emo = str(beat.get("emotion") or "curious").lower().strip()
    beat_toks, _ = _beat_tokens(beat)

    def rank(im: dict[str, Any]) -> tuple[float, str]:
        score = 0.0
        rs: list[str] = []
        img_emos = set(im.get("emotions") or [])
        if beat_emo in img_emos:
            score += 6.0
            rs.append(f"pose_emotion:{beat_emo}")
        elif img_emos & RELATED_EMOTIONS.get(beat_emo, set()):
            score += 3.0
            rs.append("pose_related_emotion")
        kw_hits = sorted(beat_toks & _image_tokens(im))
        if kw_hits:
            score += len(kw_hits) * 2.5
            rs.append(f"pose_kw:{','.join(kw_hits[:2])}")
        if im.get("is_transparent"):
            score += 2.0
            rs.append("transparent_png")
        if im["id"] == prev_char_id and len(char_images) > 1:
            score -= 3.5
        score -= char_counts.get(im["id"], 0) * 1.4
        return score, ",".join(rs) or "consistent_main_character"

    scored = sorted(((rank(im), im) for im in char_images), key=lambda x: x[0][0], reverse=True)
    (_, reason), best = scored[0]
    return best, reason


def validate_and_save_visual_plan(
    visual_plan: dict[str, Any],
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Validate visual plan integrity and optionally persist JSON artifact."""
    scenes = visual_plan.get("scenes") or []
    issues: list[str] = []
    for s in scenes:
        cat = s.get("selected_category")
        if cat not in ("script_related", "main_character", "meme", "gameplay_only"):
            issues.append(f"Scene {s.get('beat_index')}: invalid category '{cat}'")
        if cat == "script_related" and float(s.get("relevance_score") or 0.0) < MIN_SCRIPT_RELEVANCE:
            issues.append(f"Scene {s.get('beat_index')}: script image below threshold ({s.get('relevance_score')})")
        if cat == "meme" and float(s.get("relevance_score") or 0.0) < MIN_MEME_RELEVANCE:
            issues.append(f"Scene {s.get('beat_index')}: meme below threshold ({s.get('relevance_score')})")
    visual_plan["validation"] = {"ok": len(issues) == 0, "issues": issues}
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(visual_plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return visual_plan


async def match_images_to_beats(
    aligned_beats: list[dict[str, Any]],
    worker_name: str = "Mika",
    on_beat_progress: Any = None,
    scouted_hints: dict[int, str] | None = None,
    beat_entities: dict[int, str] | None = None,
    *,
    use_llm_refine: bool = True,
    plan_output_path: Path | None = None,
    background_video: str = "",
) -> list[dict[str, Any]]:
    """Build a strict 3-category semantic visual plan aligned to voiceover timestamps."""
    with get_conn() as conn:
        unanalyzed_cnt = conn.execute("SELECT COUNT(*) FROM image_assets WHERE analyzed = 0").fetchone()[0]
    if unanalyzed_cnt > 0 and use_llm_refine:
        try:
            await analyze_unanalyzed_images(batch_size=5, max_items=20)
        except Exception:
            pass

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.*, COALESCE(p.name, '') AS pack_name FROM image_assets a
            LEFT JOIN image_packs p ON p.id = a.pack_id
            WHERE COALESCE(p.status, 'ready') != 'disabled'
            """
        ).fetchall()

    script_images: list[dict[str, Any]] = []
    char_images: list[dict[str, Any]] = []
    meme_images: list[dict[str, Any]] = []
    skipped_invalid = 0
    skipped_excluded = 0
    remapped_paths = 0
    role_rescued = 0

    for r in rows:
        raw_fp = str(r["file_path"] or "")
        p = resolve_local_media_path(raw_fp, kind="image", file_name=str(r["file_name"] or ""))
        if p.exists() and str(p) != raw_fp:
            remapped_paths += 1

        raw_role = str(r["asset_role"] or "other").strip().lower()
        cat = _strict_category(raw_role)
        if cat == "excluded":
            skipped_excluded += 1
            continue

        # Rescue misclassified 'other' items ONLY via clear filename/path/pack hints
        if raw_role in ("other", ""):
            hint_hay = f"{r['pack_name']} {str(p).replace(chr(92), '/')}".lower()
            if any(tok in hint_hay for tok in ("main_character", "main character", "/characters/", "/character/", "avatar_")):
                raw_role = "main_character"
                cat = "main_character"
                role_rescued += 1
            elif any(tok in hint_hay for tok in ("/memes/", "/meme/", "meme_pack", "reaction_meme")):
                raw_role = "meme_reaction"
                cat = "meme"
                role_rescued += 1

        ok, _w, _h, is_trans_file, _err = verify_image_file(p)
        if not ok:
            skipped_invalid += 1
            continue
        raw_tp = str(r["thumb_path"] or "")
        tp = str(resolve_local_media_path(raw_tp, kind="thumb")) if raw_tp else ""
        item = {
            "id": r["id"],
            "pack_id": r["pack_id"],
            "file_path": str(p),
            "file_name": r["file_name"],
            "thumb_path": tp,
            "caption": r["caption"],
            "emotions": json.loads(r["emotions_json"] or "[]"),
            "keywords": json.loads(r["keywords_json"] or "[]"),
            "energy": r["energy"],
            "asset_role": raw_role,
            "strict_category": cat,
            "is_transparent": bool(r["is_transparent"]) or is_trans_file,
            "analyzed": bool(r["analyzed"]),
            "analysis_source": r["analysis_source"] or "heuristic",
            "usage_count": r["usage_count"],
        }
        if cat == "main_character":
            char_images.append(item)
        elif cat == "meme":
            meme_images.append(item)
        else:
            script_images.append(item)

    if not (script_images or char_images or meme_images):
        raise RuntimeError(
            "No valid uploaded images found in your Image Library! Upload PNG/JPG/WEBP packs first."
        )

    print(
        f"[visual_matcher] Loaded verified library: {len(script_images)} script_related, "
        f"{len(char_images)} main_character, {len(meme_images)} meme "
        f"(remapped {remapped_paths}, rescued_roles {role_rescued}, excluded_sheets {skipped_excluded}, skipped {skipped_invalid} missing/invalid).",
        flush=True,
    )

    hints = scouted_hints or {}
    used_topic_ids: set[str] = set()
    used_all_ids: set[str] = set()
    meme_counts: Counter[str] = Counter()
    char_counts: Counter[str] = Counter()
    prev_card_id = ""
    prev_char_id = ""
    last_meme_idx = -99

    matched_beats: list[dict[str, Any]] = []
    plan_scenes: list[dict[str, Any]] = []
    rejected_count = 0

    max_memes = max(2, len(aligned_beats) // 4) if meme_images else 0
    memes_used_total = 0

    for idx, beat in enumerate(aligned_beats):
        beat_toks, beat_subjects = _beat_tokens(beat)
        hinted_id = hints.get(idx)

        # Always select a matching Main Character pose for visual consistency
        char_pick, char_reason = _pick_character_pose(char_images, beat, prev_char_id, char_counts)

        # 1. Rank script-related candidates strictly by semantic relevance
        best_script: dict[str, Any] | None = None
        best_script_score = -1_000_000.0
        best_script_reasons: list[str] = []
        for im in script_images:
            sc, rs = _score_script_related(im, beat, beat_toks, beat_subjects, used_topic_ids, prev_card_id)
            if hinted_id and im["id"] == hinted_id and sc > -500_000:
                sc += 6.0
                rs.append("hinted")
            if sc > best_script_score:
                best_script_score = sc
                best_script = im
                best_script_reasons = rs

        # 2. Rank meme candidates ONLY if beat is genuinely meme-appropriate & spaced out
        best_meme: dict[str, Any] | None = None
        best_meme_score = -1_000_000.0
        best_meme_reasons: list[str] = []
        meme_allowed = (
            bool(meme_images)
            and memes_used_total < max_memes
            and (idx - last_meme_idx) >= 2
            and _is_meme_appropriate(beat, idx, len(aligned_beats))
        )
        if meme_allowed:
            for im in meme_images:
                sc, rs = _score_meme(im, beat, beat_toks, prev_card_id, meme_counts)
                if sc > best_meme_score:
                    best_meme_score = sc
                    best_meme = im
                    best_meme_reasons = rs

        # 3. Strict validation decision — NEVER force an unrelated image!
        selected_cat = "gameplay_only"
        card_pick: dict[str, Any] | None = None
        rel_score = 0.0
        selection_reason = "no_relevant_image_keeping_gameplay_clean"
        rejected_low_rel = False

        beat_wants_meme = str(beat.get("visual_role") or "").lower().strip() == "meme"
        if best_meme and best_meme_score >= MIN_MEME_RELEVANCE and (
            beat_wants_meme
            or not best_script
            or best_script_score < MIN_SCRIPT_RELEVANCE
            or (best_script_score < 11.0 and best_meme_score >= best_script_score - 1.0)
        ):
            selected_cat = "meme"
            card_pick = best_meme
            rel_score = round(best_meme_score, 2)
            selection_reason = "; ".join(best_meme_reasons) or "selective_meme_match"
        elif best_script and best_script_score >= MIN_SCRIPT_RELEVANCE:
            selected_cat = "script_related"
            card_pick = best_script
            rel_score = round(best_script_score, 2)
            selection_reason = "; ".join(best_script_reasons) or "semantic_script_match"
        elif best_meme and best_meme_score >= MIN_MEME_RELEVANCE:
            selected_cat = "meme"
            card_pick = best_meme
            rel_score = round(best_meme_score, 2)
            selection_reason = "; ".join(best_meme_reasons) or "selective_meme_match"
        else:
            if best_script and best_script_score > -500_000:
                rejected_low_rel = True
                rejected_count += 1
            if char_pick:
                selected_cat = "main_character"
                rel_score = 0.0
                selection_reason = f"low_script_relevance_rejected -> main_character ({char_reason})"
            else:
                selected_cat = "gameplay_only"
                selection_reason = "low_script_relevance_rejected -> gameplay_only"

        if card_pick:
            prev_card_id = card_pick["id"]
            used_all_ids.add(card_pick["id"])
            if selected_cat == "script_related":
                used_topic_ids.add(card_pick["id"])
            elif selected_cat == "meme":
                meme_counts[card_pick["id"]] += 1
                memes_used_total += 1
                last_meme_idx = idx
        else:
            prev_card_id = ""

        if char_pick:
            prev_char_id = char_pick["id"]
            char_counts[char_pick["id"]] += 1
            used_all_ids.add(char_pick["id"])

        mb = dict(beat)
        mb["beat_index"] = idx
        mb["selected_category"] = selected_cat
        mb["desired_role"] = "topic" if selected_cat == "script_related" else ("meme" if selected_cat == "meme" else "character")
        mb["relevance_score"] = rel_score
        mb["selection_reason"] = selection_reason

        if card_pick:
            mb["image_id"] = card_pick["id"]
            mb["image_path"] = card_pick["file_path"]
            mb["image_name"] = card_pick["file_name"]
            mb["thumb_path"] = card_pick["thumb_path"]
            mb["image_caption"] = card_pick["caption"]
            mb["asset_role"] = card_pick["asset_role"]
            mb["is_transparent"] = card_pick["is_transparent"]
        else:
            mb["image_id"] = char_pick["id"] if char_pick else ""
            mb["image_path"] = ""
            mb["image_name"] = char_pick["file_name"] if char_pick else ""
            mb["thumb_path"] = char_pick["thumb_path"] if char_pick else ""
            mb["image_caption"] = char_pick["caption"] if char_pick else ""
            mb["asset_role"] = "main_character" if char_pick else "gameplay_only"
            mb["is_transparent"] = bool(char_pick["is_transparent"]) if char_pick else False

        mb["character_image_id"] = char_pick["id"] if char_pick else ""
        mb["character_image_path"] = char_pick["file_path"] if char_pick else ""
        mb["character_image_name"] = char_pick["file_name"] if char_pick else ""
        mb["character_is_transparent"] = bool(char_pick["is_transparent"]) if char_pick else False
        mb["character_reason"] = char_reason
        matched_beats.append(mb)

        plan_scenes.append({
            "beat_index": idx,
            "narration": str(beat.get("spoken_text_roman") or beat.get("spoken_text") or beat.get("caption_text") or ""),
            "start_sec": float(beat.get("start_sec") or 0.0),
            "end_sec": float(beat.get("end_sec") or 0.0),
            "emotion": str(beat.get("emotion") or ""),
            "selected_category": selected_cat,
            "script_image": card_pick["file_name"] if (card_pick and selected_cat == "script_related") else None,
            "meme_image": card_pick["file_name"] if (card_pick and selected_cat == "meme") else None,
            "main_character_image": char_pick["file_name"] if char_pick else None,
            "relevance_score": rel_score,
            "reason": selection_reason,
            "rejected_low_relevance": rejected_low_rel,
        })

        if on_beat_progress:
            await on_beat_progress(idx + 1, len(aligned_beats), mb)

    visual_plan = validate_and_save_visual_plan(
        {
            "background_video": background_video,
            "counts": {
                "total_beats": len(matched_beats),
                "script_related": sum(1 for s in plan_scenes if s["selected_category"] == "script_related"),
                "main_character_only": sum(1 for s in plan_scenes if s["selected_category"] == "main_character"),
                "with_main_character_overlay": sum(1 for s in plan_scenes if s["main_character_image"]),
                "meme": sum(1 for s in plan_scenes if s["selected_category"] == "meme"),
                "gameplay_only": sum(1 for s in plan_scenes if s["selected_category"] == "gameplay_only"),
                "rejected_low_relevance": rejected_count,
            },
            "scenes": plan_scenes,
        },
        output_path=plan_output_path,
    )

    now = utc_now()
    with get_conn() as conn:
        for iid in used_all_ids:
            conn.execute(
                "UPDATE image_assets SET usage_count = usage_count + 1, last_used_at = ? WHERE id = ?",
                (now, iid),
            )

    c = visual_plan["counts"]
    summary_msg = (
        f"Visual Plan: {c['script_related']} script-matched, {c['main_character_only']} character-led "
        f"({c['with_main_character_overlay']}/{c['total_beats']} beats with main character), "
        f"{c['meme']} selective memes, {c['rejected_low_relevance']} low-relevance rejected."
    )
    record_agent_memory(worker_name, "Strict 3-Category Visual Plan", summary_msg, win_text=summary_msg, mastery_score=95.0, source="visual_matcher")
    log_activity(worker_name, summary_msg)
    print(f"[visual_matcher] {summary_msg}", flush=True)
    return matched_beats
