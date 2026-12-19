"""Pixel (Minecraft Web Image Scout): checks existing Image Pack first, maintains entity continuity, and downloads ONLY Minecraft-related images."""
from __future__ import annotations

import asyncio
import html
import json
import re
import urllib.parse
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from backend.config import IMAGE_PACK_DIR, SUPPORTED_IMAGE_EXTS
from backend.db import get_conn, get_kairo_directives, log_activity, record_agent_memory, update_agent_state, utc_now
from backend.services.hr_director import get_expert_prompt_brief
from backend.services.image_indexer import (
    _build_thumbnail,
    _fast_file_hash,
    _refresh_pack_counts,
    analyze_unanalyzed_images,
    retag_pack_minecraft_taxonomy,
)
from backend.services.llm_router import generate_json
from backend.services.minecraft_taxonomy import (
    classify_minecraft_image_meta,
    extract_minecraft_subjects,
    query_for_subject,
)

REPEATABLE_ROLES = {"main_character", "meme_reaction"}

WEB_PACK_ID = "pack_web_scouted"
WEB_PACK_DIR = IMAGE_PACK_DIR / "web_scouted"
BLOCKED_DOMAINS = (
    "istockphoto.",
    "shutterstock.",
    "alamy.",
    "gettyimages.",
    "depositphotos.",
    "dreamstime.",
    "123rf.",
)
MINECRAFT_CONTEXT_WORDS = (
    "minecraft", "herobrine", "creeper", "ghast", "villager", "steve", "alex",
    "enderman", "notch", "mojang", "redstone", "nether", "ender", "zombie",
    "skeleton", "blaze", "wither", "piglin", "warden", "diamond", "block",
)


def _ensure_web_pack() -> None:
    WEB_PACK_DIR.mkdir(parents=True, exist_ok=True)
    now = utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO image_packs
            (id, name, source_type, folder_path, total_images, analyzed_images, status, created_at, updated_at)
            VALUES (?, 'Web Scouted (Pixel AI)', 'web_scout', ?, 0, 0, 'ready', ?, ?)
            """,
            (WEB_PACK_ID, str(WEB_PACK_DIR), now, now),
        )


def _load_existing_pack_catalog(limit: int = 240) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, pack_id, file_name, file_path, caption, emotions_json, keywords_json, asset_role, mc_category, is_transparent FROM image_assets ORDER BY analyzed DESC, usage_count ASC LIMIT ?",
            (limit,),
        ).fetchall()
    catalog = []
    for r in rows:
        if not Path(r["file_path"]).exists():
            continue
        catalog.append({
            "id": r["id"],
            "file_name": r["file_name"],
            "caption": r["caption"],
            "emotions": json.loads(r["emotions_json"] or "[]"),
            "keywords": json.loads(r["keywords_json"] or "[]")[:12],
            "asset_role": r["asset_role"] or "other",
            "mc_category": r["mc_category"] or "",
            "is_transparent": bool(r["is_transparent"]),
        })
    return catalog


def _enforce_minecraft_query(q: str) -> str:
    clean = re.sub(r"\s+", " ", q).strip()
    if not clean:
        return "Minecraft Steve"
    if "minecraft" not in clean.lower():
        clean = f"Minecraft {clean}"
    return clean


def _image_matches_entity(img_rec: dict[str, Any], entity_key: str) -> bool:
    """Verify an existing image genuinely depicts the named Minecraft entity/structure/biome/tool."""
    if not entity_key:
        return True
    sub = query_for_subject(entity_key)
    canonical_id = sub.get("id", entity_key).lower()
    parts = [p for p in re.split(r"[_\-\s]+", canonical_id) if p and p != "minecraft"]
    if not parts:
        parts = [canonical_id]
    haystack = f"{img_rec.get('file_name', '')} {img_rec.get('caption', '')} {' '.join(img_rec.get('keywords', []))}".lower().replace("_", " ")
    if canonical_id in haystack or canonical_id.replace("_", " ") in haystack:
        return True
    return all(re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", haystack) for p in parts)


async def _plan_beats_against_existing_pack(
    title: str,
    script_obj: dict[str, Any],
    existing_catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deep beat-by-beat analysis: reuse existing Image Pack images first, plan Minecraft-only web searches only for gaps."""
    beats = script_obj.get("beats", [])
    beat_lines = [
        {
            "beat_index": idx,
            "spoken": b.get("spoken_text_roman") or b.get("spoken_text", ""),
            "emotion": b.get("emotion", "curious"),
            "visual_role": b.get("visual_role", "subject"),
            "visual_entity": b.get("visual_entity", ""),
            "visual_intent": b.get("visual_intent", ""),
        }
        for idx, b in enumerate(beats)
    ]
    by_id = {im["id"]: im for im in existing_catalog}
    char_assets = [im for im in existing_catalog if im.get("asset_role") == "main_character"]
    meme_assets = [im for im in existing_catalog if im.get("asset_role") == "meme_reaction"]
    topic_assets = [
        im for im in existing_catalog
        if im.get("asset_role") not in REPEATABLE_ROLES and im.get("asset_role") not in ("character_sheet", "collage")
    ]
    kairo = get_kairo_directives()
    kairo_vis = f"Directive: {kairo.get('pixel_visual_instruction', '')[:120]}" if kairo.get("pixel_visual_instruction") else ""
    pixel_expert = get_expert_prompt_brief("Pixel")

    # Fast local pass first (character + meme + obvious unique topic pack hits take <2ms)
    plan_by_beat: dict[int, dict[str, Any]] = {}
    used_repeatable_ids: set[str] = set()
    used_topic_ids: set[str] = set()
    generic_ignore = {"minecraft", "guys", "kya", "aapne", "mein", "bahut", "hain", "hai", "nahi", "aur", "magar", "player", "players"}
    missing_beats: list[dict[str, Any]] = []

    for idx, b in enumerate(beats):
        spoken_text = f"{b.get('spoken_text_roman', '')} {b.get('spoken_text', '')}"
        intent = b.get("visual_intent") or spoken_text
        detected_subs = extract_minecraft_subjects(f"{b.get('visual_entity', '')} {spoken_text} {intent}")
        ent = str(b.get("visual_entity") or "").lower().strip()
        if not ent and detected_subs:
            ent = detected_subs[0]["id"]
        sub_meta = query_for_subject(ent) if ent else (detected_subs[0] if detected_subs else None)

        emo = b.get("emotion", "curious")
        vrole = str(b.get("visual_role") or "topic").lower().strip()
        if detected_subs and extract_minecraft_subjects(spoken_text):
            # Whenever a concrete Minecraft mob/structure/biome/tool word appears in the script beat, prioritize its exact image!
            vrole = "topic"
            ent = extract_minecraft_subjects(spoken_text)[0]["id"]
            sub_meta = query_for_subject(ent)
        tokens = set(re.findall(r"[a-z0-9]{3,}", f"{ent.replace('_', ' ')} {intent} {spoken_text}".lower())) - generic_ignore

        if vrole == "character" and char_assets:
            cands = sorted(
                char_assets,
                key=lambda im: (3.0 if emo in im["emotions"] else 0.0)
                + len(tokens & set(im["keywords"])) * 1.5
                - (4.0 if im["id"] in used_repeatable_ids else 0.0),
                reverse=True,
            )
            pick = cands[0]
            used_repeatable_ids.add(pick["id"])
            plan_by_beat[idx] = {
                "beat_index": idx, "action": "use_existing", "existing_image_id": pick["id"],
                "entity_key": "", "caption": "", "keywords": [],
            }
            continue

        if vrole == "meme" and meme_assets:
            cands = sorted(
                meme_assets,
                key=lambda im: (4.0 if emo in im["emotions"] else 0.0)
                + len(tokens & set(im["keywords"])) * 2.0
                - (4.0 if im["id"] in used_repeatable_ids else 0.0),
                reverse=True,
            )
            pick = cands[0]
            used_repeatable_ids.add(pick["id"])
            plan_by_beat[idx] = {
                "beat_index": idx, "action": "use_existing", "existing_image_id": pick["id"],
                "entity_key": "", "caption": "", "keywords": [],
            }
            continue

        best_id, best_score = "", 0.0
        for im in topic_assets:
            if im["id"] in used_topic_ids:
                continue
            if ent and not _image_matches_entity(im, ent):
                continue
            im_tokens = (set(im["keywords"]) | set(re.findall(r"[a-z0-9]{3,}", f"{im['file_name']} {im['caption']}".lower()))) - generic_ignore
            sc = len(tokens & im_tokens) * 2.5 + (1.2 if emo in im["emotions"] else 0.0)
            if sc > best_score:
                best_score, best_id = sc, im["id"]

        threshold = 1.5 if ent else 3.2
        if best_id and best_score >= threshold:
            used_topic_ids.add(best_id)
            plan_by_beat[idx] = {
                "beat_index": idx, "action": "use_existing", "existing_image_id": best_id,
                "entity_key": ent, "caption": "", "keywords": list(tokens)[:6],
            }
        else:
            q = sub_meta["query"] if sub_meta else _enforce_minecraft_query(intent or ent.replace("_", " ") or f"{emo} Steve")
            fallback_item = {
                "beat_index": idx, "action": "download_minecraft", "entity_key": ent,
                "mc_category": sub_meta["mc_category"] if sub_meta else "",
                "search_query": _enforce_minecraft_query(q),
                "source_hint": "minecraft_wiki" if (ent or sub_meta) else "bing_minecraft",
                "caption": q, "keywords": list(tokens | {"minecraft"})[:8],
            }
            plan_by_beat[idx] = fallback_item
            missing_beats.append({
                "beat_index": idx,
                "spoken": b.get("spoken_text_roman") or b.get("spoken_text", ""),
                "entity": ent,
                "intent": intent[:70],
            })

    # Compact fast LLM refinement ONLY on the uncovered topic beats (10x smaller & faster!)
    if missing_beats:
        unused_topic_compact = [
            {"id": im["id"], "name": im["file_name"][:32], "kws": im["keywords"][:4]}
            for im in topic_assets if im["id"] not in used_topic_ids
        ][:45]
        try:
            prompt = (
                f"You are Pixel, fast Minecraft Image Scout.\n{pixel_expert}\n{kairo_vis}\n"
                f"Title: {title}\n"
                f"Uncovered topic beats:\n{json.dumps(missing_beats[:10], ensure_ascii=False)}\n\n"
                f"Available unused pack topic assets:\n{json.dumps(unused_topic_compact, ensure_ascii=False)}\n\n"
                "For each uncovered beat, either pick ONE unused `existing_image_id` from above (never reuse the same ID twice!) OR set action='download_minecraft' with an exact Minecraft-only `search_query` for that beat's words.\n"
                "Return JSON with key `plan`: list of {beat_index, action, existing_image_id, entity_key, search_query, source_hint, keywords}."
            )
            res = await generate_json(prompt, system_prompt="Return strictly valid JSON.", temperature=0.2, timeout_sec=18.0)
            for item in res.get("plan", []):
                b_idx = int(item.get("beat_index", -1))
                if b_idx not in plan_by_beat:
                    continue
                act = item.get("action")
                ex_id = str(item.get("existing_image_id") or "").strip()
                rec = by_id.get(ex_id)
                if act == "use_existing" and rec and rec.get("asset_role") not in REPEATABLE_ROLES and ex_id not in used_topic_ids:
                    used_topic_ids.add(ex_id)
                    plan_by_beat[b_idx] = item
                elif act == "download_minecraft" and item.get("search_query"):
                    item["search_query"] = _enforce_minecraft_query(str(item["search_query"]))
                    plan_by_beat[b_idx] = item
        except Exception:
            pass

    return [plan_by_beat[i] for i in range(len(beats)) if i in plan_by_beat]


async def _search_minecraft_wiki(client: httpx.AsyncClient, query: str) -> list[str]:
    urls: list[str] = []
    clean_q = re.sub(r"\b(minecraft|mob|character|official|face|image|photo|png|item|tool|block|icon|render)\b", "", query, flags=re.I).strip()
    clean_q = re.sub(r"\s+", " ", clean_q).strip() or query
    words = clean_q.split()
    probes = []
    if len(words) >= 2:
        probes.append(" ".join(words[:2]))
    probes.extend([clean_q, words[0], query])
    seen_probes: set[str] = set()
    for probe in probes:
        p_norm = probe.lower().strip()
        if not p_norm or p_norm in seen_probes:
            continue
        seen_probes.add(p_norm)
        try:
            r = await client.get(
                "https://minecraft.wiki/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": probe,
                    "gsrnamespace": "6",
                    "gsrlimit": "8",
                    "prop": "imageinfo",
                    "iiprop": "url|mime|size",
                    "format": "json",
                },
            )
            pages = (r.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                for info in page.get("imageinfo") or []:
                    w = int(info.get("width") or 0)
                    h = int(info.get("height") or 0)
                    url = str(info.get("url") or "")
                    mime = str(info.get("mime") or "")
                    if w >= 220 and h >= 160 and mime in ("image/jpeg", "image/png", "image/webp") and url and url not in urls:
                        urls.append(url)
            if urls:
                break
        except Exception:
            continue
    return urls


async def _search_bing_minecraft_images(client: httpx.AsyncClient, query: str) -> list[str]:
    urls: list[str] = []
    mc_query = _enforce_minecraft_query(query)
    try:
        q = urllib.parse.quote(mc_query)
        r = await client.get(
            f"https://www.bing.com/images/search?q={q}&first=1&adlt=moderate",
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        # Parse Bing's structured JSON attribute m="..." on each image card
        raw_metas = re.findall(r'class="iusc"[^>]*\bm="([^"]+)"', r.text)
        candidates: list[tuple[str, str]] = []
        for rm in raw_metas:
            try:
                obj = json.loads(html.unescape(rm))
                murl = str(obj.get("murl") or "")
                ctx = f"{murl} {obj.get('purl', '')} {obj.get('t', '')}"
                if murl:
                    candidates.append((murl, ctx))
            except Exception:
                continue
        if not candidates:
            for u in re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', r.text):
                candidates.append((u, u))

        scored_urls: list[tuple[int, str]] = []
        stop = {"minecraft", "mob", "official", "face", "image", "item", "tool", "block", "icon", "render", "interior"}
        q_tokens = [w for w in re.findall(r"[a-z0-9]{3,}", query.lower()) if w not in stop]
        for u, ctx in candidates:
            low_u = u.lower()
            if any(bad in low_u for bad in BLOCKED_DOMAINS) or low_u.endswith(".svg"):
                continue
            low_ctx = ctx.lower()
            if any(mc_w in low_ctx for mc_w in MINECRAFT_CONTEXT_WORDS) or "minecraft" in low_ctx:
                rel_hits = sum(1 for tok in q_tokens if tok in low_ctx)
                scored_urls.append((rel_hits, u))
        scored_urls.sort(key=lambda x: x[0], reverse=True)
        for _rel, u in scored_urls:
            if u not in urls:
                urls.append(u)
            if len(urls) >= 8:
                break
    except Exception:
        pass
    return urls


async def _download_and_store_image(
    client: httpx.AsyncClient,
    url: str,
    query: str,
    caption: str,
    emotions: list[str],
    keywords: list[str],
) -> dict[str, Any] | None:
    try:
        ua = (
            "AutoShortsStudio/1.0 (+http://localhost)"
            if "minecraft.wiki" in url.lower() or "wikimedia.org" in url.lower()
            else "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        )
        r = await client.get(url, timeout=9.0, follow_redirects=True, headers={"User-Agent": ua, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"})
        if r.status_code != 200 or len(r.content) < 6_000 or len(r.content) > 12_000_000:
            return None
        im = Image.open(BytesIO(r.content))
        w, h = im.size
        if w < 220 or h < 160:
            return None
        fmt = (im.format or "JPEG").lower()
        ext = ".png" if fmt == "png" else ".webp" if fmt == "webp" else ".jpg"
        if ext not in SUPPORTED_IMAGE_EXTS:
            ext = ".jpg"

        slug = re.sub(r"[^a-z0-9]+", "_", query.lower()).strip("_")[:36] or "minecraft_asset"
        dest = WEB_PACK_DIR / f"{slug}_{uuid.uuid4().hex[:6]}{ext}"
        dest.write_bytes(r.content)

        fhash = _fast_file_hash(dest)
        with get_conn() as conn:
            dup = conn.execute("SELECT id, file_path, thumb_path, file_name, caption FROM image_assets WHERE file_hash = ?", (fhash,)).fetchone()
            if dup:
                dest.unlink(missing_ok=True)
                return dict(dup)

        thumb_path, w, h, is_transparent = _build_thumbnail(dest, fhash)
        aid = "img_" + uuid.uuid4().hex[:12]
        now = utc_now()
        clean_kws = list(dict.fromkeys([k.lower().strip() for k in (["minecraft"] + keywords + query.lower().split()) if len(k.strip()) >= 2]))[:14]
        tax = classify_minecraft_image_meta(caption or query, dest.name, clean_kws)
        inferred_role = tax["asset_role"] if tax["asset_role"] in ("minecraft_entity", "minecraft_scene") else (
            "minecraft_entity" if any(k in query.lower() for k in ("mob", "logo", "herobrine", "ghast", "creeper", "warden", "steve", "item", "sword", "pickaxe", "tool")) else "minecraft_scene"
        )
        mc_cat = tax["mc_category"] if tax["mc_category"] not in ("other", "") else ("mob" if inferred_role == "minecraft_entity" else "structure")
        clean_kws = list(dict.fromkeys(tax["keywords"] + clean_kws))[:16]

        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO image_assets
                (id, pack_id, file_path, file_name, file_hash, file_size, width, height, thumb_path,
                 caption, emotions_json, keywords_json, energy, asset_role, mc_category, is_transparent, analyzed, analysis_source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'medium', ?, ?, ?, 1, 'web_scout', ?)
                """,
                (
                    aid,
                    WEB_PACK_ID,
                    str(dest),
                    dest.name,
                    fhash,
                    dest.stat().st_size,
                    w,
                    h,
                    thumb_path,
                    caption[:220],
                    json.dumps(emotions or ["curious"]),
                    json.dumps(clean_kws),
                    inferred_role,
                    mc_cat,
                    is_transparent,
                    now,
                ),
            )
        return {
            "id": aid,
            "file_path": str(dest),
            "thumb_path": thumb_path,
            "file_name": dest.name,
            "caption": caption,
            "asset_role": inferred_role,
            "mc_category": mc_cat,
            "keywords": clean_kws,
        }
    except Exception:
        return None


async def scout_images_for_script(project_id: str, title: str, script_obj: dict[str, Any]) -> dict[str, Any]:
    """Pixel checks ALL existing Image Pack images first, then downloads ONLY missing Minecraft images for the script."""
    _ensure_web_pack()
    update_agent_state("Pixel", status_text="Checking existing Image Pack...", badge_text="Pack Check", progress=10, target_zone="scout")

    # 1. Ensure remaining unanalyzed images in user's existing pack are tagged so Pixel knows what already exists
    with get_conn() as conn:
        unanalyzed = conn.execute("SELECT COUNT(*) FROM image_assets WHERE analyzed = 0").fetchone()[0]
    if unanalyzed > 0:
        try:
            await analyze_unanalyzed_images(batch_size=8, max_items=25)
        except Exception:
            pass

    existing_catalog = _load_existing_pack_catalog(limit=240)
    existing_by_id = {im["id"]: im for im in existing_catalog}

    update_agent_state("Pixel", status_text=f'Analyzing script vs {len(existing_catalog)} pack images...', badge_text="Analyzing", progress=25)
    plan = await _plan_beats_against_existing_pack(title, script_obj, existing_catalog)
    beats = script_obj.get("beats", [])

    scouted_images: list[dict[str, Any]] = []
    beat_hints: dict[int, str] = {}
    beat_entities: dict[int, str] = {}
    used_non_repeatable_hints: set[str] = set()
    download_jobs: list[dict[str, Any]] = []
    seen_queries: set[str] = set()
    reused_count = 0

    for idx, item in enumerate(plan):
        b_idx = int(item.get("beat_index", idx))
        if not (0 <= b_idx < len(beats)):
            continue
        beat = beats[b_idx]
        ent = str(item.get("entity_key") or beat.get("visual_entity") or "").lower().strip()
        if ent:
            beat_entities[b_idx] = ent

        action = item.get("action", "use_existing")
        ex_id = str(item.get("existing_image_id") or "").strip()
        rec = existing_by_id.get(ex_id)
        if action == "use_existing" and rec:
            role = rec.get("asset_role", "other")
            if role in REPEATABLE_ROLES or ex_id not in used_non_repeatable_hints:
                beat_hints[b_idx] = ex_id
                if role not in REPEATABLE_ROLES:
                    used_non_repeatable_hints.add(ex_id)
                reused_count += 1
                continue

        vrole = str(beat.get("visual_role") or "topic").lower().strip()
        if vrole == "meme" or len(download_jobs) >= 14:
            continue

        q = _enforce_minecraft_query(str(item.get("search_query") or beat.get("visual_intent") or ent.replace("_", " ") or title))
        q_norm = q.lower().strip()
        if q_norm in seen_queries:
            # Never assign the exact same downloaded query to two beats (no non-meme repeats)
            continue
        seen_queries.add(q_norm)
        download_jobs.append({
            "b_idx": b_idx,
            "ent": ent,
            "q": q,
            "source_hint": item.get("source_hint"),
            "emos": [beat.get("emotion", "curious")],
            "kws": list(item.get("keywords") or beat.get("visual_keywords") or []),
            "cap": str(item.get("caption") or q),
        })

    if download_jobs:
        update_agent_state("Pixel", status_text=f"Parallel downloading {len(download_jobs)} Minecraft images...", badge_text="Parallel Scout", progress=55)
        sem = asyncio.Semaphore(6)

        async def _run_job(client: httpx.AsyncClient, job: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
            async with sem:
                q = job["q"]
                urls: list[str] = []
                wiki_coro = (
                    _search_minecraft_wiki(client, q)
                    if (job["source_hint"] == "minecraft_wiki" or job["ent"]) and "logo" not in q.lower()
                    else asyncio.sleep(0, result=[])
                )
                bing_coro = _search_bing_minecraft_images(client, q)
                wiki_urls, bing_urls = await asyncio.gather(wiki_coro, bing_coro, return_exceptions=True)
                if isinstance(wiki_urls, list):
                    urls.extend(wiki_urls)
                if isinstance(bing_urls, list):
                    urls.extend(bing_urls)
                for url in urls[:5]:
                    stored = await _download_and_store_image(client, url, q, job["cap"], job["emos"], job["kws"])
                    if stored:
                        return job["b_idx"], stored
                return job["b_idx"], None

        timeout = httpx.Timeout(6.5, connect=3.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            results = await asyncio.gather(*(_run_job(client, j) for j in download_jobs), return_exceptions=True)
            for res in results:
                if isinstance(res, tuple) and res[1]:
                    b_idx, stored = res
                    scouted_images.append(stored)
                    if stored["id"] not in used_non_repeatable_hints:
                        beat_hints[b_idx] = stored["id"]
                        used_non_repeatable_hints.add(stored["id"])

    _refresh_pack_counts(WEB_PACK_ID)
    record_agent_memory(
        "Pixel",
        "Fast Parallel MC Scouting & No-Repeat Pack Use",
        f"Reused {reused_count} pack assets (memes+characters+unique entities) and parallel-downloaded {len(scouted_images)} new Minecraft visuals",
        win_text=f"{len(download_jobs)} parallel queries finished cleanly",
        mastery_score=92.0,
        source="image_scout",
    )
    update_agent_state(
        "Pixel",
        status_text=f"Reused {reused_count} pack imgs · Added {len(scouted_images)} new MC imgs",
        badge_text="Pack Ready",
        progress=100,
    )
    log_activity(
        "Pixel",
        f'Reused {reused_count} existing pack images and parallel-downloaded {len(scouted_images)} new Minecraft images for "{title}"',
        project_id=project_id,
    )
    if scouted_images:
        from backend.services.supabase_backup import trigger_async_backup
        trigger_async_backup()
    return {"scouted_images": scouted_images, "beat_hints": beat_hints, "beat_entities": beat_entities}


async def scout_minecraft_words(words_or_script: str) -> dict[str, Any]:
    """Identify every Minecraft mob, structure, biome, tool, item in text/keywords, verify pack presence, and download missing assets."""
    _ensure_web_pack()
    raw = str(words_or_script or "").strip()
    if not raw:
        return {"subjects": [], "present_in_pack": [], "downloaded": []}

    subjects = extract_minecraft_subjects(raw)
    if not subjects:
        # Handle comma/newline separated custom Minecraft terms too
        parts = [p.strip() for p in re.split(r"[,;\n]+", raw) if len(p.strip()) >= 2][:10]
        subjects = [query_for_subject(p) for p in parts]

    catalog = _load_existing_pack_catalog(limit=300)
    topic_pool = [im for im in catalog if im.get("asset_role") not in ("character_sheet", "collage")]
    present_in_pack: list[dict[str, Any]] = []
    to_download: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    for sub in subjects:
        sid = sub["id"]
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        hit = next((im for im in topic_pool if _image_matches_entity(im, sid)), None)
        if hit:
            present_in_pack.append({**sub, "image_id": hit["id"], "file_name": hit["file_name"]})
        else:
            to_download.append(sub)

    downloaded: list[dict[str, Any]] = []
    if to_download:
        update_agent_state("Pixel", status_text=f"Scouting {len(to_download)} MC subjects...", badge_text="MC Lookup", progress=45, target_zone="scout")
        sem = asyncio.Semaphore(5)

        async def _dl_sub(client: httpx.AsyncClient, sub: dict[str, str]) -> dict[str, Any] | None:
            async with sem:
                q = _enforce_minecraft_query(sub["query"])
                urls: list[str] = []
                wiki_coro = _search_minecraft_wiki(client, q) if "logo" not in q.lower() else asyncio.sleep(0, result=[])
                bing_coro = _search_bing_minecraft_images(client, q)
                wiki_urls, bing_urls = await asyncio.gather(wiki_coro, bing_coro, return_exceptions=True)
                if isinstance(wiki_urls, list):
                    urls.extend(wiki_urls)
                if isinstance(bing_urls, list):
                    urls.extend(bing_urls)
                for url in urls[:5]:
                    stored = await _download_and_store_image(
                        client, url, q, f"{sub['label']} ({sub['mc_category']})", ["curious"], [sub["id"], sub["mc_category"], "minecraft"]
                    )
                    if stored:
                        return {**stored, "subject": sub}
                return None

        async with httpx.AsyncClient(timeout=httpx.Timeout(6.5, connect=3.0), follow_redirects=True) as client:
            res_list = await asyncio.gather(*(_dl_sub(client, s) for s in to_download[:10]), return_exceptions=True)
            for item in res_list:
                if isinstance(item, dict):
                    downloaded.append(item)

        _refresh_pack_counts(WEB_PACK_ID)
        retag_pack_minecraft_taxonomy()
        from backend.services.supabase_backup import trigger_async_backup
        trigger_async_backup()
        update_agent_state("Pixel", status_text=f"Downloaded {len(downloaded)} MC assets", badge_text="Pack Ready", progress=100)
        log_activity("Pixel", f"Identified {len(subjects)} MC concepts ({len(present_in_pack)} in pack, {len(downloaded)} newly downloaded)")

    return {
        "subjects": subjects,
        "present_in_pack": present_in_pack,
        "downloaded": downloaded,
    }
