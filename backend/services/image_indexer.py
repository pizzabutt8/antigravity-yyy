"""Large Image Package Manager (100s of MB support) + Batch Vision AI Tagging."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

from backend.config import EMOTION_PALETTE, IMAGE_PACK_DIR, SUPPORTED_IMAGE_EXTS, THUMB_CACHE_DIR
from backend.db import get_conn, log_activity, utc_now
from backend.services.llm_router import analyze_image_with_vision, generate_json
from backend.services.minecraft_taxonomy import classify_minecraft_image_meta

# Keyword heuristics extracted from filenames/subfolders so even massive packs work instantaneously
FILENAME_EMOTION_HINTS = {
    "shock": "shocked", "surprise": "shocked", "omg": "shocked", "wtf": "shocked", "gasp": "shocked",
    "think": "curious", "hmm": "curious", "question": "curious", "mystery": "curious", "clue": "curious",
    "scary": "scared", "horror": "scared", "skull": "scared", "dead": "scared", "fear": "scared", "herobrine": "scared",
    "cry": "crying", "sad": "crying", "disaster": "crying", "rip": "crying", "fail": "crying", "lag": "crying",
    "laugh": "laughing", "funny": "laughing", "meme": "laughing", "troll": "laughing", "lol": "laughing", "comedy": "laughing",
    "evil": "evil", "devil": "evil", "villain": "evil", "trap": "evil", "smirk": "evil",
    "cool": "cool", "pro": "cool", "sigma": "cool", "chad": "cool", "sunglass": "cool", "smart": "cool",
    "angry": "angry", "mad": "angry", "rage": "angry", "ban": "angry",
    "money": "money", "rich": "money", "cash": "money", "stonk": "money", "dollar": "money", "diamond": "money",
    "confus": "confused", "sus": "confused", "weird": "confused", "glitch": "confused",
}


def _heuristic_metadata(img_path: Path, pack_root: Path) -> dict[str, Any]:
    rel = str(img_path.relative_to(pack_root)) if img_path.is_relative_to(pack_root) else img_path.name
    tokens = [t.lower() for t in re.split(r"[^a-zA-Z0-9\u0900-\u097F]+", rel) if len(t) >= 2]
    emotions: list[str] = []
    for tok in tokens:
        for hint, emo in FILENAME_EMOTION_HINTS.items():
            if hint in tok and emo not in emotions:
                emotions.append(emo)
    if not emotions:
        emotions = ["curious"]
    return {
        "caption": f"Asset image ({' '.join(tokens[:6])})",
        "emotions": emotions[:3],
        "keywords": list(dict.fromkeys(tokens))[:10],
        "energy": "intense" if any(e in emotions for e in ("shocked", "angry", "laughing", "scared")) else "medium",
    }


def _build_thumbnail(src: Path, file_hash: str) -> tuple[str, int, int, int]:
    """Generate compact 320px JPEG thumbnail and detect real PNG/WebP transparency."""
    thumb_path = THUMB_CACHE_DIR / f"{file_hash}.jpg"
    is_transparent = 0
    with Image.open(src) as im:
        w, h = im.size
        try:
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                alpha = im.convert("RGBA").getchannel("A")
                if alpha.getextrema()[0] < 235:
                    is_transparent = 1
        except Exception:
            is_transparent = 0
        if not thumb_path.exists():
            copy_im = im.copy()
            copy_im.thumbnail((320, 320))
            if copy_im.mode in ("RGBA", "LA", "P"):
                bg = Image.new("RGB", copy_im.size, (20, 22, 30))
                rgba = copy_im.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                bg.save(thumb_path, "JPEG", quality=84)
            else:
                copy_im.convert("RGB").save(thumb_path, "JPEG", quality=84)
    return str(thumb_path), w, h, is_transparent


def _fast_file_hash(p: Path) -> str:
    """Fast hash combining file size + head/tail chunks so 500MB packs scan in <1s."""
    h = hashlib.sha256()
    st = p.stat()
    h.update(f"{st.st_size}:{p.name}".encode("utf-8"))
    with open(p, "rb") as f:
        h.update(f.read(65536))
        if st.st_size > 65536:
            f.seek(max(0, st.st_size - 65536))
            h.update(f.read(65536))
    return h.hexdigest()[:24]


def scan_folder_into_pack(folder_path: str, pack_name: str = "") -> dict[str, Any]:
    """Index all images inside a local folder (supports 100s of MB without copying files)."""
    root = Path(folder_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Folder not found: {folder_path}")

    now = utc_now()
    with get_conn() as conn:
        existing_pack = conn.execute("SELECT * FROM image_packs WHERE folder_path = ?", (str(root),)).fetchone()
        if existing_pack:
            pack_id = existing_pack["id"]
        else:
            pack_id = "pack_" + uuid.uuid4().hex[:10]
            conn.execute(
                """
                INSERT INTO image_packs (id, name, source_type, folder_path, total_images, analyzed_images, status, created_at, updated_at)
                VALUES (?, ?, 'folder', ?, 0, 0, 'scanning', ?, ?)
                """,
                (pack_id, pack_name or root.name, str(root), now, now),
            )

    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTS]
    added = 0
    for p in files:
        try:
            fhash = _fast_file_hash(p)
            with get_conn() as conn:
                already = conn.execute("SELECT id FROM image_assets WHERE file_path = ?", (str(p),)).fetchone()
                if already:
                    continue
            thumb_path, w, h, is_transparent = _build_thumbnail(p, fhash)
            heur = _heuristic_metadata(p, root)
            tax = classify_minecraft_image_meta(heur["caption"], p.name, heur["keywords"])
            aid = "img_" + uuid.uuid4().hex[:12]
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO image_assets
                    (id, pack_id, file_path, file_name, file_hash, file_size, width, height, thumb_path,
                     caption, emotions_json, keywords_json, energy, asset_role, mc_category, is_transparent, analyzed, analysis_source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'heuristic', ?)
                    """,
                    (
                        aid, pack_id, str(p), p.name, fhash, p.stat().st_size, w, h, thumb_path,
                        heur["caption"], json.dumps(heur["emotions"]), json.dumps(tax["keywords"]), heur["energy"],
                        tax["asset_role"], tax["mc_category"], is_transparent, now,
                    ),
                )
                added += 1
        except Exception:
            continue

    _refresh_pack_counts(pack_id)
    log_activity("System", f"Indexed {len(files)} images ({added} new) from '{root.name}'")
    from backend.services.supabase_backup import trigger_async_backup
    trigger_async_backup()
    return get_pack(pack_id)


def ingest_zip_or_uploads(saved_paths: list[Path], pack_name: str = "Uploaded Pack") -> dict[str, Any]:
    """Handle uploaded ZIP archives (extracting all images) or individual image files."""
    pack_id = "pack_" + uuid.uuid4().hex[:10]
    target_dir = IMAGE_PACK_DIR / pack_id
    target_dir.mkdir(parents=True, exist_ok=True)

    for p in saved_paths:
        if p.suffix.lower() == ".zip":
            with zipfile.ZipFile(p, "r") as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    ext = Path(member.filename).suffix.lower()
                    if ext in SUPPORTED_IMAGE_EXTS:
                        # Flatten unsafe paths safely
                        safe_rel = Path(*[part for part in Path(member.filename).parts if part not in ("..", "/", "\\")])
                        dest = target_dir / safe_rel
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(member) as src, open(dest, "wb") as out:
                            out.write(src.read())
            p.unlink(missing_ok=True)
        elif p.suffix.lower() in SUPPORTED_IMAGE_EXTS:
            dest = target_dir / p.name
            if p.resolve() != dest.resolve():
                p.replace(dest)

    now = utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO image_packs (id, name, source_type, folder_path, total_images, analyzed_images, status, created_at, updated_at)
            VALUES (?, ?, 'upload', ?, 0, 0, 'scanning', ?, ?)
            """,
            (pack_id, pack_name, str(target_dir), now, now),
        )
    return scan_folder_into_pack(str(target_dir), pack_name=pack_name)


def _refresh_pack_counts(pack_id: str) -> None:
    with get_conn() as conn:
        tot = conn.execute("SELECT COUNT(*) FROM image_assets WHERE pack_id = ?", (pack_id,)).fetchone()[0]
        ana = conn.execute("SELECT COUNT(*) FROM image_assets WHERE pack_id = ? AND analyzed = 1", (pack_id,)).fetchone()[0]
        status = "ready" if tot > 0 and ana == tot else ("partial" if ana > 0 else "indexed")
        conn.execute(
            "UPDATE image_packs SET total_images = ?, analyzed_images = ?, status = ?, updated_at = ? WHERE id = ?",
            (tot, ana, status, utc_now(), pack_id),
        )


def get_pack(pack_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM image_packs WHERE id = ?", (pack_id,)).fetchone()
        if not r:
            raise ValueError("Image pack not found")
        return dict(r)


def list_packs_and_summary() -> dict[str, Any]:
    with get_conn() as conn:
        packs = [dict(r) for r in conn.execute("SELECT * FROM image_packs ORDER BY updated_at DESC").fetchall()]
        total_images = conn.execute("SELECT COUNT(*) FROM image_assets").fetchone()[0]
        analyzed_images = conn.execute("SELECT COUNT(*) FROM image_assets WHERE analyzed = 1").fetchone()[0]
        total_bytes = conn.execute("SELECT COALESCE(SUM(file_size), 0) FROM image_assets").fetchone()[0]
    return {
        "packs": packs,
        "total_images": total_images,
        "analyzed_images": analyzed_images,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


def list_images(
    pack_id: str = "",
    emotion: str = "",
    query: str = "",
    role: str = "",
    mc_category: str = "",
    limit: int = 120,
    offset: int = 0,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM image_assets WHERE 1=1"
    params: list[Any] = []
    if pack_id:
        sql += " AND pack_id = ?"
        params.append(pack_id)
    if emotion:
        sql += " AND emotions_json LIKE ?"
        params.append(f'%"{emotion.lower()}"%')
    if role:
        sql += " AND asset_role = ?"
        params.append(role.lower().strip())
    if mc_category:
        sql += " AND mc_category = ?"
        params.append(mc_category.lower().strip())
    if query:
        sql += " AND (LOWER(file_name) LIKE ? OR LOWER(caption) LIKE ? OR LOWER(keywords_json) LIKE ? OR LOWER(mc_category) LIKE ?)"
        q = f"%{query.lower()}%"
        params.extend([q, q, q, q])
    sql += " ORDER BY analyzed DESC, usage_count ASC, created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["emotions"] = json.loads(d.pop("emotions_json") or "[]")
        d["keywords"] = json.loads(d.pop("keywords_json") or "[]")
        out.append(d)
    return out


def retag_pack_minecraft_taxonomy(pack_id: str = "") -> dict[str, int]:
    """Classify every asset in SQLite with canonical Minecraft mob/structure/biome/tool/item taxonomy."""
    sql = "SELECT id, file_name, caption, keywords_json, asset_role, mc_category FROM image_assets"
    params: list[Any] = []
    if pack_id:
        sql += " WHERE pack_id = ?"
        params.append(pack_id)
    updated = 0
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
        for r in rows:
            kws = json.loads(r["keywords_json"] or "[]")
            tax = classify_minecraft_image_meta(r["caption"] or "", r["file_name"] or "", kws, r["asset_role"] or "")
            if tax["mc_category"] != (r["mc_category"] or "") or tax["asset_role"] != (r["asset_role"] or "") or tax["keywords"] != kws:
                conn.execute(
                    "UPDATE image_assets SET mc_category = ?, asset_role = ?, keywords_json = ? WHERE id = ?",
                    (tax["mc_category"], tax["asset_role"], json.dumps(tax["keywords"]), r["id"]),
                )
                updated += 1
    return {"checked": len(rows), "updated": updated}


VALID_ROLES = {
    "main_character",
    "character_sheet",
    "minecraft_entity",
    "minecraft_scene",
    "meme_reaction",
    "collage",
    "other",
}


def _check_alpha_file(path: Path) -> int:
    try:
        with Image.open(path) as im:
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                if im.convert("RGBA").getchannel("A").getextrema()[0] < 235:
                    return 1
    except Exception:
        pass
    return 0


def _is_opaque_filename(fname: str) -> bool:
    stem = Path(fname).stem.lower()
    return bool(
        re.match(r"^(screenshot|picsart|file|img|image|photo|whatsapp|pxl|dsc|dcim)[_\-\s0-9a-f]+$", stem)
        or re.match(r"^[0-9a-f]{8,}$", stem)
        or stem.startswith("images")
    )


async def analyze_unanalyzed_images(
    pack_id: str = "",
    batch_size: int = 5,
    max_items: int = 120,
    force_vision: bool = False,
) -> dict[str, Any]:
    """Run real Vision AI tagging in batches across uploaded/linked image pack."""
    valid_emotions = [e[0] for e in EMOTION_PALETTE]
    batch_size = max(1, min(6, batch_size))
    with get_conn() as conn:
        cond = "(analyzed = 0 OR analysis_source != 'vision_ai')" if force_vision else "analyzed = 0"
        sql = f"SELECT id, pack_id, file_name, file_path, width, height, thumb_path, is_transparent FROM image_assets WHERE {cond}"
        params: list[Any] = []
        if pack_id:
            sql += " AND pack_id = ?"
            params.append(pack_id)
        sql += " ORDER BY CASE WHEN analyzed = 0 THEN 0 ELSE 1 END, created_at DESC LIMIT ?"
        params.append(max_items)
        pending = [dict(r) for r in conn.execute(sql, params).fetchall()]

    if not pending:
        return {"analyzed_now": 0, "remaining": 0}

    analyzed_now = 0
    touched_packs: set[str] = set()
    for i in range(0, len(pending), batch_size):
        chunk = pending[i : i + batch_size]
        valid_chunk: list[dict[str, Any]] = []
        paths: list[Path] = []
        labels: list[str] = []
        for item in chunk:
            tp = Path(item["thumb_path"]) if item["thumb_path"] else Path("")
            if not tp.exists() and Path(item["file_path"]).exists():
                tp = Path(item["file_path"])
            if tp.exists():
                valid_chunk.append(item)
                paths.append(tp)
                labels.append(item["file_name"])
        if not paths:
            continue

        prompt = (
            f"Analyze these {len(paths)} YouTube Shorts visual assets in exact order (index 0 to {len(paths) - 1}).\n"
            "Look carefully for the creator's recurring MAIN CHARACTER: a blocky Minecraft-style boy avatar wearing black pixel sunglasses, a white coat/jacket, and a red tie.\n"
            f"Allowed emotions: {json.dumps(valid_emotions)}.\n"
            "Allowed roles:\n"
            "- 'main_character': single clear pose of the Minecraft boy avatar (white coat, sunglasses, red tie)\n"
            "- 'character_sheet': wide image showing 2 or more poses of that avatar side by side\n"
            "- 'minecraft_entity': specific Minecraft mob, item, block, or logo\n"
            "- 'minecraft_scene': Minecraft landscape, biome, structure, gameplay, or portal\n"
            "- 'meme_reaction': non-Minecraft funny/shocked/crying/confused reaction meme\n"
            "- 'collage': 4-panel or split multi-scene grid thumbnail\n"
            "Return ONLY a JSON object with key 'items': list of objects in exact order:\n"
            "- index: int\n"
            "- role: one of the Allowed roles\n"
            "- mc_category: one of ['mob', 'structure', 'biome', 'tool', 'item', 'dimension', 'character', 'meme', 'other']\n"
            "- caption: accurate 6-14 word description identifying exact Minecraft mob, structure, biome, tool/weapon, block/item, meme, or avatar pose\n"
            "- emotions: 1 to 3 matching emotions from Allowed emotions\n"
            "- keywords: 6 to 12 lowercase search keywords (exact Minecraft mob/structure/biome/tool/item names or pose/action)\n"
            "- energy: 'calm' | 'medium' | 'intense' | 'chaotic'"
        )
        source_used = "vision_ai"
        res = None
        try:
            res = await analyze_image_with_vision(paths, prompt, labels=labels)
        except Exception as exc:
            log_activity("System", f"Vision batch retry warning: {str(exc)[:110]}", level="warn")
            # Fallback to filename-only ONLY for clearly descriptive filenames (never poison Screenshot_/Picsart_ UUIDs)
            descriptive = [item for item in valid_chunk if not _is_opaque_filename(item["file_name"])]
            if descriptive:
                source_used = "llm_metadata"
                meta_prompt = (
                    f"Identify the exact Minecraft mob, entity, structure, biome, tool/weapon, item, or meme from these filenames.\n"
                    f"Assets: {json.dumps([{'index': idx, 'file_name': it['file_name']} for idx, it in enumerate(descriptive)], ensure_ascii=False)}\n"
                    f"Allowed emotions: {json.dumps(valid_emotions)}.\n"
                    "Return JSON object with key 'items': [{index, role, mc_category, caption, emotions, keywords, energy}]."
                )
                try:
                    res = await generate_json(meta_prompt, system_prompt="Return JSON only.", temperature=0.2)
                    valid_chunk = descriptive
                except Exception:
                    continue
            else:
                continue

        items = (res or {}).get("items", [])
        for idx, item in enumerate(valid_chunk):
            matched = next((x for x in items if x.get("index") == idx), items[idx] if idx < len(items) else None)
            if not matched:
                continue
            role = str(matched.get("role", "other")).lower().strip()
            if role not in VALID_ROLES:
                role = "other"
            # Heuristic upgrade: detect multi-pose vs single transparent character pose
            if role == "main_character" and item.get("width", 0) > item.get("height", 0) * 1.25 and "sheet" in str(matched.get("caption", "")).lower():
                role = "character_sheet"
            emos = [str(e).lower().strip() for e in (matched.get("emotions") or []) if str(e).lower().strip() in valid_emotions]
            if not emos:
                emos = ["curious"]
            kws = [str(k).lower().strip() for k in (matched.get("keywords") or []) if str(k).strip()]
            if role == "main_character" and "main_character" not in kws:
                kws.insert(0, "main_character")
            cap_str = str(matched.get("caption", item["file_name"]))[:240]
            tax = classify_minecraft_image_meta(cap_str, item["file_name"], kws, role)
            mc_cat = str(matched.get("mc_category") or "").lower().strip()
            if mc_cat not in ("mob", "structure", "biome", "tool", "item", "dimension", "character", "meme", "other"):
                mc_cat = tax["mc_category"]
            elif tax["mc_category"] in ("mob", "structure", "biome", "tool", "item", "dimension"):
                mc_cat = tax["mc_category"]
            final_kws = list(dict.fromkeys(tax["keywords"] + kws))[:16]
            transp = item.get("is_transparent")
            if not transp and Path(item["file_path"]).exists():
                transp = _check_alpha_file(Path(item["file_path"]))
            with get_conn() as conn:
                conn.execute(
                    """
                    UPDATE image_assets
                    SET caption = ?, emotions_json = ?, keywords_json = ?, energy = ?,
                        asset_role = ?, mc_category = ?, is_transparent = ?, analyzed = 1, analysis_source = ?
                    WHERE id = ?
                    """,
                    (
                        cap_str,
                        json.dumps(emos),
                        json.dumps(final_kws),
                        str(matched.get("energy", "medium")),
                        role,
                        mc_cat,
                        int(bool(transp)),
                        source_used,
                        item["id"],
                    ),
                )
            analyzed_now += 1
            touched_packs.add(item["pack_id"])
        await asyncio.sleep(0.4)

    for pid in touched_packs:
        _refresh_pack_counts(pid)
    retag_stats = retag_pack_minecraft_taxonomy(pack_id)

    with get_conn() as conn:
        rem = conn.execute("SELECT COUNT(*) FROM image_assets WHERE analyzed = 0").fetchone()[0]
    if analyzed_now:
        log_activity("System", f"Analyzed {analyzed_now} images with Minecraft taxonomy ({rem} remaining)")
        from backend.services.supabase_backup import trigger_async_backup
        trigger_async_backup()
    return {"analyzed_now": analyzed_now, "remaining": rem, "taxonomy_updated": retag_stats["updated"]}
