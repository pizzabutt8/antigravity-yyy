"""Multi-Agent Autonomous Pipeline Orchestrator & Daily APScheduler."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from backend.db import get_conn, get_kairo_directives, get_setting, log_activity, update_agent_state, utc_now
from backend.services.channel_analyzer import research_next_topics
from backend.services.channel_strategist import analyze_channel_and_instruct_team
from backend.services.connectors import dispatch_custom_webhooks, get_connector_with_secrets
from backend.services.director_engine import reject_and_cleanup, review_finished_video
from backend.services.hr_director import roam_and_audit_employee, run_full_hr_studio_inspection
from backend.services.image_scout import scout_images_for_script
from backend.services.post_editor import polish_video_with_vex
from backend.services.script_writer import evaluate_script, record_max_rejection_analysis, write_hindi_script
from backend.services.video_editor import compose_parkour_short
from backend.services.visual_matcher import match_images_to_beats
from backend.services.voice_engine import synthesize_voiceover
from backend.services.upload_strategist import atlas_publish_approved_project, prepare_upload_strategy

_SCHEDULER = AsyncIOScheduler()
_RUNNING_TASKS: dict[str, asyncio.Task[Any]] = {}
_ACTIVE_CYCLE_TASKS: set[asyncio.Task[Any]] = set()
_CONTINUOUS_TASK: asyncio.Task[Any] | None = None
_CANCEL_EPOCH: int = 0
_WORKER_LOCKS: dict[str, asyncio.Lock] = {
    "Mika": asyncio.Lock(),
    "Rio": asyncio.Lock(),
}

_IDLE_AGENT_RESET = [
    ("Nova", "Monitoring channels & trending topics", "Topic Intel", "research"),
    ("Echo", "Ready to write Hinglish Shorts scripts", "Hinglish Writer", "research"),
    ("Max", "Reviewing script stack", "Quality Gate", "approver"),
    ("Kairo", "Auditing YT channel & coaching team", "YT Coach", "strategist"),
    ("Pixel", "Waiting for approved script to hunt web images", "Web Scout", "scout"),
    ("Mika", "Waiting for an approved script", "free", "production"),
    ("Rio", "Waiting for an approved script", "free", "production"),
    ("Vex", "Waiting for video to trim & add FX/SFX", "Post-FX & Trim", "editor"),
    ("Omar", "Waiting for a finished video", "Director", "director"),
    ("Atlas", "Ready to optimize SEO & publish on active time", "SEO & Timing", "publisher"),
    ("Zed", "Guarding Reject Corner", "Cleanup", "reject"),
    ("Mira", "Roaming studio · Monitoring experts", "HR Expert", "hr"),
]


def _kairo_needs_refresh(kairo: dict[str, Any], max_age_sec: int = 1200) -> bool:
    if not kairo or not kairo.get("nova_instruction"):
        return True
    ts_str = str(kairo.get("analyzed_at") or "").strip()
    if not ts_str:
        return True
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - dt).total_seconds()
        return age > max_age_sec
    except Exception:
        return True


def _reset_all_agents_idle() -> None:
    for name, status_text, badge, zone in _IDLE_AGENT_RESET:
        update_agent_state(name, status_text=status_text, badge_text=badge, progress=0, target_zone=zone, carrying="")


def track_cycle_task(task: asyncio.Task[Any]) -> asyncio.Task[Any]:
    _ACTIVE_CYCLE_TASKS.add(task)
    task.add_done_callback(lambda t: _ACTIVE_CYCLE_TASKS.discard(t))
    return task


def _pick_free_worker() -> str:
    for name, lock in _WORKER_LOCKS.items():
        if not lock.locked():
            return name
    return "Mika"


def _update_project(project_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = utc_now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [project_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE projects SET {cols} WHERE id = ?", vals)


def launch_production_task(project_id: str, auto_publish: bool = False) -> asyncio.Task[Any]:
    worker = _pick_free_worker()
    task = asyncio.create_task(run_production_stage(project_id, worker_name=worker, auto_publish=auto_publish))
    _RUNNING_TASKS[project_id] = task
    task.add_done_callback(lambda _t: _RUNNING_TASKS.pop(project_id, None))
    return task


async def run_production_stage(
    project_id: str,
    worker_name: str | None = None,
    auto_publish: bool = False,
    publish_mode: str = "auto",
    strict_uploaded_only: bool = False,
    background_source: str = "auto",
) -> None:
    """Take an approved project through Mika/Rio (Voice -> Match Images -> Edit Parkour) -> Omar -> Gallery/Publish."""
    wname = worker_name or _pick_free_worker()
    async with _WORKER_LOCKS[wname]:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            return
        proj = dict(row)
        title = proj["title"]
        script_obj = json.loads(proj.get("script_json") or "{}")
        start_epoch = _CANCEL_EPOCH

        try:
            def _check_not_cancelled() -> None:
                if _CANCEL_EPOCH != start_epoch:
                    raise asyncio.CancelledError()
            # 1. Pick from Max's stack
            _update_project(project_id, assigned_worker=wname, status="scouting", current_stage="Scout imgs", stage_progress=10)
            update_agent_state(wname, status_text="Picking from the stack", badge_text=title[:22], progress=10, target_zone="approver", carrying="script")
            await asyncio.sleep(0.6)
            update_agent_state(wname, status_text="Coordinating with Pixel...", progress=15, target_zone="production", carrying="script")
            log_activity(wname, f'{wname} is making "{title}"', project_id=project_id)

            # 1b. Pixel (Web Image Scout): Skip external web scouting in strict uploaded-library mode
            _check_not_cancelled()
            beat_hints: dict[int, str] = {}
            beat_entities: dict[int, str] = {}
            if strict_uploaded_only:
                _update_project(project_id, current_stage="Scout imgs", stage_progress=35, stage_detail="Strict 3-category mode: using uploaded Image Library only...")
                log_activity("Pixel", "Strict uploaded-library mode enabled — skipping random external web scouting.", project_id=project_id)
            else:
                _update_project(project_id, current_stage="Scout imgs", stage_progress=35, stage_detail="Pixel is analyzing Image Pack & hunting Minecraft images...")
                scout_res = await scout_images_for_script(project_id, title, script_obj)
                beat_hints = scout_res.get("beat_hints") or {}
                beat_entities = scout_res.get("beat_entities") or {}
                await roam_and_audit_employee(
                    "Pixel",
                    f"Scouted {len(scout_res.get('scouted_images', []))} MC imgs & mapped {len(beat_hints)} pack hits cleanly",
                    passed=True,
                    project_id=project_id,
                )

            # 2. Hinglish Voiceover + Voice Changer FX
            _check_not_cancelled()
            _update_project(project_id, status="voice", current_stage="Voice", stage_progress=40, stage_detail="Generating Hinglish voiceover...")
            update_agent_state(wname, status_text="Generating Hinglish voiceover...", badge_text="Voice 40%", progress=35, carrying="")
            voice_res = await synthesize_voiceover(project_id, script_obj, allow_fallback_tts=True)
            aligned_beats = voice_res["aligned_beats"]
            total_dur = float(voice_res["duration_sec"])
            _update_project(
                project_id,
                voice_path=voice_res["audio_path"],
                duration_sec=total_dur,
                word_timings_json=json.dumps(aligned_beats, ensure_ascii=False),
                current_stage="Images",
                stage_progress=15,
                stage_detail=f"Voice ready ({total_dur:.1f}s via {voice_res['provider']}). Selecting images...",
            )

            # 3. Match Images from Image Package (including Pixel's fresh web-scouted images!)
            update_agent_state(wname, status_text="Matching Image Package beats...", badge_text="Scenes 30%", progress=55)

            async def _on_beat(idx: int, total: int, beat: dict[str, Any]) -> None:
                pct = int((idx / max(1, total)) * 100)
                if idx % 3 == 0 or idx == total:
                    _update_project(
                        project_id,
                        current_stage="Images",
                        stage_progress=pct,
                        stage_detail=f"Matched image {idx} of {total} ({beat.get('emoji', '')} {beat.get('emotion', '')})",
                    )
                    update_agent_state(wname, status_text=f"Matching image {idx}/{total}", badge_text=f"Scenes {pct}%", progress=55 + int(pct * 0.15))

            matched_beats = await match_images_to_beats(
                aligned_beats,
                worker_name=wname,
                on_beat_progress=_on_beat,
                scouted_hints=beat_hints,
                beat_entities=beat_entities,
            )
            # Mira verifies visual non-repeat invariant & meme+character diversity live
            non_rep_ids = [
                b["image_id"]
                for b in matched_beats
                if b.get("image_id") and b.get("asset_role") not in ("main_character", "meme_reaction", "gameplay_only")
            ]
            has_dup_topic = len(non_rep_ids) != len(set(non_rep_ids))
            meme_cnt = sum(1 for b in matched_beats if b.get("asset_role") == "meme_reaction")
            await roam_and_audit_employee(
                wname,
                f"Matched {len(matched_beats)} beats ({meme_cnt} memes, {len(set(non_rep_ids))} unique MC topics)",
                passed=not has_dup_topic,
                issue_detail="Duplicate non-meme/non-character image detected in beats" if has_dup_topic else "",
                project_id=project_id,
            )
            _update_project(
                project_id,
                matched_beats_json=json.dumps(matched_beats, ensure_ascii=False),
                status="editing",
                current_stage="Edit",
                stage_progress=10,
                stage_detail="Rendering Hindi captions & parkour composite...",
            )

            # 4. Compose 9:16 Parkour Gameplay + Timed Image Overlays + Hindi Captions + Emojis
            async def _on_edit(pct: int, detail: str) -> None:
                _update_project(project_id, current_stage="Edit", stage_progress=pct, stage_detail=detail)
                update_agent_state(wname, status_text=detail[:36], badge_text=f"Edit {pct}%", progress=70 + int(pct * 0.25))

            comp = await compose_parkour_short(
                project_id,
                Path(voice_res["audio_path"]),
                total_dur,
                matched_beats,
                worker_name=wname,
                on_progress=_on_edit,
                background_source=background_source,
            )
            _update_project(
                project_id,
                video_path=comp["video_path"],
                thumb_path=comp["thumb_path"],
                gameplay_id=comp["gameplay_id"],
                current_stage="Polish",
                stage_progress=10,
                stage_detail="Delivering raw cut to Video Editor Vex...",
            )

            # 5. Deliver raw cut to Video Editor Vex for trimming, FX, smoothness & SFX
            update_agent_state(wname, status_text="Delivering cut to Vex", badge_text="Handing Off", progress=96, target_zone="editor", carrying="video")
            await asyncio.sleep(0.7)
            update_agent_state(wname, status_text="Waiting for an approved script", badge_text="free", progress=0, target_zone="production", carrying="")

            async def _on_polish(pct: int, detail: str) -> None:
                _update_project(project_id, current_stage="Polish", stage_progress=pct, stage_detail=detail)

            polished = await polish_video_with_vex(
                project_id,
                Path(comp["video_path"]),
                matched_beats,
                total_dur,
                on_progress=_on_polish,
            )
            await roam_and_audit_employee(
                "Vex",
                f"Fast-polished {polished['duration_sec']:.1f}s Short (-{polished.get('trimmed_sec', 0):.2f}s tail, {polished.get('sfx_count', 0)} SFX)",
                passed=True,
                project_id=project_id,
            )
            _update_project(
                project_id,
                video_path=polished["video_path"],
                thumb_path=polished["thumb_path"] or comp["thumb_path"],
                duration_sec=polished["duration_sec"],
                video_speed=polished.get("video_speed", 1.0),
                status="director_review",
                current_stage="Director",
                stage_progress=50,
                stage_detail="Vex polished FX & trim — delivering to Director Omar...",
            )
            await asyncio.sleep(0.5)
            update_agent_state("Vex", status_text="Waiting for video to trim & add FX/SFX", badge_text="Post-FX & Trim", progress=0, target_zone="editor", carrying="")

            # 6. Omar Reviews & Scores
            with get_conn() as conn:
                sched = conn.execute("SELECT * FROM schedule_config WHERE id = 'daily'").fetchone()
            min_score = float(sched["min_director_score"]) if sched else 6.5
            review = await review_finished_video(project_id, min_score=min_score)
            await roam_and_audit_employee(
                "Omar",
                f"Reviewed Short ({review['score']:.1f}/10 -> {review['status']})",
                passed=review["status"] == "gallery",
                issue_detail="" if review["status"] == "gallery" else str(review.get("notes", ""))[:120],
                project_id=project_id,
            )

            if review["status"] == "gallery":
                try:
                    await prepare_upload_strategy(project_id)
                except Exception:
                    pass
                await dispatch_custom_webhooks("on_video_ready", {"project_id": project_id, "title": title, "score": review["score"]})
                if auto_publish:
                    yt = get_connector_with_secrets("youtube")
                    if yt and yt["_secrets"].get("oauth_token_json"):
                        pub = await atlas_publish_approved_project(project_id, mode=publish_mode)
                        await dispatch_custom_webhooks("on_youtube_published", {"project_id": project_id, "title": title, **pub})
        except asyncio.CancelledError:
            _update_project(project_id, status="rejected", rejection_reason="Cancelled by user", stage_detail="Cancelled by user")
            update_agent_state(wname, status_text="Waiting for an approved script", badge_text="free", progress=0, target_zone="production", carrying="")
            update_agent_state("Vex", status_text="Waiting for video to trim & add FX/SFX", badge_text="Post-FX & Trim", progress=0, target_zone="editor", carrying="")
            log_activity(wname, f'Cancelled "{title}"', level="warn", project_id=project_id)
            raise
        except Exception as exc:
            _update_project(project_id, status="rejected", rejection_reason=f"Pipeline error: {exc}", stage_detail=str(exc))
            update_agent_state(wname, status_text="Waiting for an approved script", badge_text="free", progress=0, target_zone="production", carrying="")
            update_agent_state("Vex", status_text="Waiting for video to trim & add FX/SFX", badge_text="Post-FX & Trim", progress=0, target_zone="editor", carrying="")
            log_activity(wname, f'Failed "{title}": {exc}', level="error", project_id=project_id)


async def run_full_autonomous_cycle(
    category: str | None = None,
    custom_topic: str = "",
    auto_publish: bool = False,
    max_attempts: int = 4,
    wait_for_completion: bool = False,
    publish_mode: str = "auto",
    avoid_topics: list[str] | None = None,
    strict_uploaded_only: bool = False,
    background_source: str = "auto",
) -> dict[str, Any]:
    """Run Nova -> Echo -> Max (auto-retrying whenever a script is rejected) -> Pixel -> Mika/Rio -> Vex -> Omar -> Gallery."""
    from backend.db import set_setting
    cat = category or get_setting("selected_category", "Minecraft Mysteries")
    rejection_feedback = ""
    if avoid_topics:
        cleaned_avoid = [str(t).strip() for t in avoid_topics if str(t).strip()]
        if cleaned_avoid:
            rejection_feedback = (
                "IMPORTANT — User rejected previous videos. Pick a completely DIFFERENT topic and creative angle. "
                "Do NOT reuse any of these rejected topics/ideas: " + " | ".join(cleaned_avoid[-8:])
            )
    start_epoch = _CANCEL_EPOCH

    for attempt in range(1, max_attempts + 1):
        if _CANCEL_EPOCH != start_epoch:
            return {"status": "cancelled"}

        # 0. Kairo: Audit YT channel when stale (>20m), plus HR Mira quick health audit on startup
        if attempt == 1:
            try:
                if _kairo_needs_refresh(get_kairo_directives()):
                    await analyze_channel_and_instruct_team(force_rescan=True)
                else:
                    log_activity("Kairo", "Kairo channel directives cached (<20m) — skipping slow rescan for fast build.")
                await run_full_hr_studio_inspection()
            except Exception:
                pass
            if _CANCEL_EPOCH != start_epoch:
                return {"status": "cancelled"}

        project_id = "proj_" + uuid.uuid4().hex[:10]
        now = utc_now()

        # 1. Nova: Research Topic (incorporating Max rejection lessons if retrying)
        if custom_topic.strip():
            chosen_title = custom_topic.strip()
            chosen_core = custom_topic.strip()
        else:
            topics = await research_next_topics(category=cat, count=3, rejection_feedback=rejection_feedback)
            if _CANCEL_EPOCH != start_epoch:
                return {"status": "cancelled"}
            if not topics:
                raise RuntimeError("Nova could not generate topics.")
            pick_idx = min(attempt - 1, len(topics) - 1)
            best = topics[pick_idx]
            chosen_title = best.get("title_hindi") or best.get("topic_core") or "Minecraft Secret"
            chosen_core = best.get("topic_core") or chosen_title
            await roam_and_audit_employee("Nova", f"Selected topic '{chosen_title[:45]}'", passed=True, project_id=project_id)

        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, title, topic, category, status, current_stage, stage_progress, stage_detail, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'researching', 'Read script', 15, 'Echo is writing Hinglish script...', ?, ?)
                """,
                (project_id, chosen_title, chosen_core, cat, now, now),
            )

        try:
            # 2. Echo: Write Hinglish Script (incorporating any previous rejection feedback)
            script_obj = await write_hindi_script(chosen_title, chosen_core, cat, rejection_feedback=rejection_feedback)
            if _CANCEL_EPOCH != start_epoch:
                await reject_and_cleanup(project_id, "Cancelled by user", by_agent="Admin")
                return {"project_id": project_id, "status": "cancelled"}
            await roam_and_audit_employee(
                "Echo",
                f"Wrote {script_obj.get('word_count', 0)}-word Hinglish draft ({len(script_obj.get('beats', []))} rapid beats)",
                passed=len(script_obj.get("beats", [])) >= 12,
                project_id=project_id,
            )

            final_title = script_obj.get("title_hindi") or chosen_title
            _update_project(
                project_id,
                title=final_title,
                script_json=json.dumps(script_obj, ensure_ascii=False),
                status="script_pending",
                stage_progress=65,
                stage_detail="Max is reviewing script quality...",
            )

            # 3. Max: Quality Gate — if rejected, Zed cleans up and automatically starts creating a new one!
            verdict = await evaluate_script(script_obj)
            if _CANCEL_EPOCH != start_epoch:
                await reject_and_cleanup(project_id, "Cancelled by user", by_agent="Admin")
                return {"project_id": project_id, "status": "cancelled"}
            await roam_and_audit_employee(
                "Max",
                f"Verdict for '{final_title[:35]}': {verdict['score']:.1f}/10",
                passed=verdict["approved"],
                issue_detail="" if verdict["approved"] else str(verdict.get("reason", ""))[:120],
                project_id=project_id,
            )
        except asyncio.CancelledError:
            await reject_and_cleanup(project_id, "Cancelled by user", by_agent="Admin")
            return {"project_id": project_id, "status": "cancelled"}
        except Exception as exc:
            await reject_and_cleanup(project_id, f"Script generation error: {exc}", by_agent="Echo")
            _reset_all_agents_idle()
            if attempt < max_attempts and _CANCEL_EPOCH == start_epoch:
                log_activity("System", f"Retrying after LLM glitch (attempt {attempt + 1}/{max_attempts})...", level="warn")
                await asyncio.sleep(1.5)
                continue
            return {"project_id": project_id, "status": "rejected", "reason": str(exc)}

        if not verdict["approved"]:
            await reject_and_cleanup(project_id, verdict["reason"], by_agent="Max")
            lesson = await record_max_rejection_analysis(final_title, chosen_core, verdict["reason"], script_obj)
            rejection_feedback = (
                f"{verdict['reason']} | Root Cause: {lesson.get('root_cause', '')} | "
                f"Nova Fix: {lesson.get('nova_fix', '')} | Echo Fix: {lesson.get('echo_fix', '')}"
            )
            if attempt < max_attempts:
                log_activity("System", f'Max rejected script — Nova & Echo improvised lessons, creating improved draft (attempt {attempt + 1}/{max_attempts})...')
                await asyncio.sleep(0.5)
                continue
            return {"project_id": project_id, "status": "rejected", "reason": verdict["reason"]}

        # Optional manual approval gate before production
        manual_gate = get_setting("manual_approval_gate", "0") == "1"
        if manual_gate:
            _update_project(project_id, status="script_pending", stage_progress=100, stage_detail="Waiting for your ✓ Approve click...")
            log_activity("Max", f'"{final_title}" passed Max — waiting your manual Approve', project_id=project_id)
            if not wait_for_completion:
                return {"project_id": project_id, "status": "script_pending"}
            # Wait for user Approve / Reject / Cancel while continuous mode watches
            cur_st = "cancelled"
            while _CANCEL_EPOCH == start_epoch:
                await asyncio.sleep(1.0)
                with get_conn() as conn:
                    st_row = conn.execute("SELECT status FROM projects WHERE id = ?", (project_id,)).fetchone()
                cur_st = st_row["status"] if st_row else "rejected"
                if cur_st in ("gallery", "published"):
                    return {"project_id": project_id, "status": cur_st, "title": final_title}
                if cur_st == "rejected":
                    if get_setting("auto_continuous_mode", "0") == "1":
                        break
                    return {"project_id": project_id, "status": "rejected"}
            if cur_st == "rejected" and _CANCEL_EPOCH == start_epoch:
                continue
            return {"project_id": project_id, "status": "cancelled"}

        _update_project(project_id, status="approved", stage_progress=100, stage_detail="Queued for Pixel & Mika/Rio...")
        worker = _pick_free_worker()
        task = asyncio.create_task(
            run_production_stage(
                project_id,
                worker_name=worker,
                auto_publish=auto_publish,
                publish_mode=publish_mode,
                strict_uploaded_only=strict_uploaded_only,
                background_source=background_source,
            )
        )
        _RUNNING_TASKS[project_id] = task
        task.add_done_callback(lambda _t: _RUNNING_TASKS.pop(project_id, None))
        if wait_for_completion:
            await task
            return {"project_id": project_id, "status": "completed", "worker": worker, "title": final_title}
        return {"project_id": project_id, "status": "in_progress", "worker": worker, "title": final_title}

    return {"status": "rejected"}


async def _continuous_auto_loop(epoch: int) -> None:
    """Keep employees working continuously when Auto ON, stopping cleanly when Auto turns OFF or Cancel All is clicked."""
    from backend.db import set_setting
    log_activity("System", "Auto Mode ON — employees are now working continuously!")
    try:
        while _CANCEL_EPOCH == epoch and get_setting("auto_continuous_mode", "0") == "1":
            cat = get_setting("selected_category", "Minecraft Mysteries")
            try:
                res = await run_full_autonomous_cycle(
                    category=cat,
                    auto_publish=False,
                    wait_for_completion=True,
                )
                if _CANCEL_EPOCH != epoch or get_setting("auto_continuous_mode", "0") != "1":
                    break
                if res.get("status") == "cancelled":
                    break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log_activity("System", f"Auto loop paused briefly after error: {exc}", level="warn")
                await asyncio.sleep(4.0)
            await asyncio.sleep(1.5)
    finally:
        if _CANCEL_EPOCH != epoch or get_setting("auto_continuous_mode", "0") != "1":
            log_activity("System", "Auto continuous worker loop stopped.")


async def cancel_all_tasks(turn_off_auto: bool = True) -> dict[str, Any]:
    """Cancel ALL active employee tasks, stop Auto loop, mark in-progress projects cancelled, and reset agents."""
    global _CANCEL_EPOCH, _CONTINUOUS_TASK
    import shutil
    from backend.config import TEMP_DIR
    from backend.db import set_setting

    _CANCEL_EPOCH += 1
    if turn_off_auto:
        set_setting("auto_continuous_mode", "0")

    cancelled_tasks = 0
    if _CONTINUOUS_TASK and not _CONTINUOUS_TASK.done():
        _CONTINUOUS_TASK.cancel()
        cancelled_tasks += 1
    _CONTINUOUS_TASK = None

    for t in list(_ACTIVE_CYCLE_TASKS):
        if not t.done():
            t.cancel()
            cancelled_tasks += 1
    _ACTIVE_CYCLE_TASKS.clear()

    for pid, t in list(_RUNNING_TASKS.items()):
        if not t.done():
            t.cancel()
            cancelled_tasks += 1
    _RUNNING_TASKS.clear()

    cancelled_projects = 0
    with get_conn() as conn:
        active_rows = conn.execute(
            "SELECT id, video_path, voice_path FROM projects WHERE status NOT IN ('gallery', 'published', 'rejected')"
        ).fetchall()
        for r in active_rows:
            pid = r["id"]
            for col in ("video_path", "voice_path"):
                p_str = r[col] or ""
                if p_str:
                    Path(p_str).unlink(missing_ok=True)
            shutil.rmtree(TEMP_DIR / pid, ignore_errors=True)
            conn.execute(
                """
                UPDATE projects
                SET status = 'rejected', rejection_reason = 'Cancelled all tasks by user',
                    stage_detail = 'Cancelled by user', stage_progress = 0,
                    video_path = '', voice_path = '', updated_at = ?
                WHERE id = ?
                """,
                (utc_now(), pid),
            )
            cancelled_projects += 1

    _reset_all_agents_idle()
    log_activity(
        "Admin",
        f"Cancelled all employee tasks ({cancelled_tasks} active task(s), {cancelled_projects} project(s) stopped).",
        level="warn",
    )
    return {
        "ok": True,
        "cancelled_tasks": cancelled_tasks,
        "cancelled_projects": cancelled_projects,
        "auto_continuous_mode": get_setting("auto_continuous_mode", "0") == "1",
    }


async def set_auto_continuous_mode(enabled: bool) -> dict[str, Any]:
    """Toggle Auto ON/OFF: ON runs employees continuously; OFF stops all auto tasks immediately."""
    global _CONTINUOUS_TASK
    from backend.db import set_setting
    from backend.services.llm_router import _pick_ai_connector

    if not enabled:
        res = await cancel_all_tasks(turn_off_auto=True)
        log_activity("System", "Auto Mode turned OFF — all automatic employee tasks stopped.")
        return {"ok": True, "auto_continuous_mode": False, **res}

    if not _pick_ai_connector(require_vision=False):
        raise RuntimeError(
            "No AI provider is ready. Open Connectors → Multi-provider AI Gateway, "
            "enable a provider with a saved API key, load its current model catalog, "
            "select a text model, and save the settings. If providers are cooling down, retry later."
        )

    set_setting("auto_continuous_mode", "1")
    if not _CONTINUOUS_TASK or _CONTINUOUS_TASK.done():
        epoch = _CANCEL_EPOCH
        _CONTINUOUS_TASK = asyncio.create_task(_continuous_auto_loop(epoch))
    return {"ok": True, "auto_continuous_mode": True}


async def _daily_cron_job() -> None:
    with get_conn() as conn:
        cfg = conn.execute("SELECT * FROM schedule_config WHERE id = 'daily'").fetchone()
    if not cfg or not cfg["enabled"]:
        return
    cats = json.loads(cfg["categories_json"] or '["Minecraft Mysteries"]')
    import random
    cat = random.choice(cats) if cats else "Minecraft Mysteries"
    log_activity("System", f"Daily Auto-Studio triggered ({cat})")
    with get_conn() as conn:
        conn.execute("UPDATE schedule_config SET last_run_at = ?, updated_at = ? WHERE id = 'daily'", (utc_now(), utc_now()))
    # Mandatory review: scheduled daily runs generate into Gallery/Review, never auto-publish.
    await run_full_autonomous_cycle(category=cat, auto_publish=False)


def sync_daily_scheduler() -> dict[str, Any]:
    """Read schedule_config from SQLite and register/update the daily cron trigger."""
    with get_conn() as conn:
        cfg = dict(conn.execute("SELECT * FROM schedule_config WHERE id = 'daily'").fetchone())
    if _SCHEDULER.get_job("daily_auto_short"):
        _SCHEDULER.remove_job("daily_auto_short")

    next_run = None
    if cfg["enabled"]:
        hh, mm = [int(x) for x in cfg["daily_time_local"].split(":")]
        tz = ZoneInfo(cfg["timezone"] or "Asia/Kolkata")
        job = _SCHEDULER.add_job(
            _daily_cron_job,
            CronTrigger(hour=hh, minute=mm, timezone=tz),
            id="daily_auto_short",
            replace_existing=True,
        )
        next_run = job.next_run_time.isoformat() if job.next_run_time else None

    with get_conn() as conn:
        conn.execute("UPDATE schedule_config SET next_run_at = ? WHERE id = 'daily'", (next_run,))
    cfg["next_run_at"] = next_run
    cfg["categories"] = json.loads(cfg.pop("categories_json") or "[]")
    try:
        from backend.services.cloud_scheduler import sync_config_to_cloud
        sync_config_to_cloud(cfg)
    except Exception:
        pass
    return cfg


def start_scheduler() -> None:
    if not _SCHEDULER.running:
        _SCHEDULER.start()
    sync_daily_scheduler()
