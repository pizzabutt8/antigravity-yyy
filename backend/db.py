"""SQLite persistence layer and secret encryption utilities."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from cryptography.fernet import Fernet

from backend.config import DB_PATH, DEFAULT_CATEGORIES, DEFAULT_EXAMPLE_CHANNEL, SECRETS_KEY_PATH

_DB_LOCK = threading.RLock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_fernet() -> Fernet:
    configured_key = os.getenv("CONNECTOR_ENCRYPTION_KEY", "").strip()
    if configured_key:
        return Fernet(configured_key.encode("ascii"))
    if SECRETS_KEY_PATH.exists():
        key = SECRETS_KEY_PATH.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        SECRETS_KEY_PATH.write_bytes(key)
    return Fernet(key)


def encrypt_secret(raw: str) -> str:
    if not raw:
        return ""
    return _get_fernet().encrypt(raw.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except Exception:
        return ""


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    with _DB_LOCK:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db() -> None:
    """Create all database tables and seed initial studio state."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS connectors (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                kind TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'disconnected',
                config_json TEXT NOT NULL DEFAULT '{}',
                secrets_enc TEXT NOT NULL DEFAULT '',
                capabilities_json TEXT NOT NULL DEFAULT '[]',
                is_custom INTEGER NOT NULL DEFAULT 0,
                last_tested_at TEXT,
                last_error TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS channels (
                id TEXT PRIMARY KEY,
                role TEXT NOT NULL, -- 'mine' | 'example'
                url_or_handle TEXT NOT NULL,
                channel_id TEXT DEFAULT '',
                title TEXT DEFAULT '',
                description TEXT DEFAULT '',
                subscriber_count INTEGER DEFAULT 0,
                video_count INTEGER DEFAULT 0,
                videos_json TEXT NOT NULL DEFAULT '[]',
                style_blueprint_json TEXT NOT NULL DEFAULT '{}',
                analytics_summary_json TEXT NOT NULL DEFAULT '{}',
                last_analyzed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS image_packs (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                source_type TEXT NOT NULL, -- 'folder' | 'upload'
                folder_path TEXT NOT NULL,
                total_images INTEGER DEFAULT 0,
                analyzed_images INTEGER DEFAULT 0,
                status TEXT DEFAULT 'idle',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS image_assets (
                id TEXT PRIMARY KEY,
                pack_id TEXT NOT NULL,
                file_path TEXT NOT NULL UNIQUE,
                file_name TEXT NOT NULL,
                file_hash TEXT NOT NULL,
                file_size INTEGER DEFAULT 0,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                thumb_path TEXT DEFAULT '',
                caption TEXT DEFAULT '',
                emotions_json TEXT NOT NULL DEFAULT '[]',
                keywords_json TEXT NOT NULL DEFAULT '[]',
                energy TEXT DEFAULT 'medium',
                asset_role TEXT DEFAULT 'other',
                mc_category TEXT DEFAULT '',
                is_transparent INTEGER NOT NULL DEFAULT 0,
                analyzed INTEGER NOT NULL DEFAULT 0,
                analysis_source TEXT DEFAULT 'pending',
                usage_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (pack_id) REFERENCES image_packs(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS gameplay_assets (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                file_path TEXT NOT NULL UNIQUE,
                source_type TEXT NOT NULL DEFAULT 'upload',
                drive_file_id TEXT DEFAULT '',
                file_size_bytes INTEGER NOT NULL DEFAULT 0,
                drive_modified_time TEXT DEFAULT '',
                drive_md5_checksum TEXT DEFAULT '',
                drive_web_view_link TEXT DEFAULT '',
                duration_sec REAL DEFAULT 0.0,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                fps REAL DEFAULT 30.0,
                thumb_path TEXT DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                topic TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Minecraft Mysteries',
                status TEXT NOT NULL DEFAULT 'researching',
                -- researching | script_pending | approved | voice | matching | editing | director_review | gallery | rejected | published
                assigned_worker TEXT DEFAULT '', -- 'Mika' | 'Rio'
                current_stage TEXT DEFAULT 'Read script',
                stage_progress INTEGER DEFAULT 0,
                stage_detail TEXT DEFAULT '',
                script_json TEXT NOT NULL DEFAULT '{}',
                voice_path TEXT DEFAULT '',
                word_timings_json TEXT NOT NULL DEFAULT '[]',
                matched_beats_json TEXT NOT NULL DEFAULT '[]',
                gameplay_id TEXT DEFAULT '',
                video_path TEXT DEFAULT '',
                thumb_path TEXT DEFAULT '',
                duration_sec REAL DEFAULT 0.0,
                video_speed REAL NOT NULL DEFAULT 1.0,
                quality_score REAL DEFAULT 0.0,
                quality_notes TEXT DEFAULT '',
                rejection_reason TEXT DEFAULT '',
                seo_json TEXT NOT NULL DEFAULT '{}',
                youtube_video_id TEXT DEFAULT '',
                youtube_url TEXT DEFAULT '',
                publish_status TEXT DEFAULT 'unpublished', -- unpublished | scheduled | published | failed
                scheduled_for TEXT,
                published_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_states (
                name TEXT PRIMARY KEY,
                role TEXT NOT NULL,
                zone TEXT NOT NULL,
                status_text TEXT NOT NULL DEFAULT 'Idle',
                badge_text TEXT DEFAULT '',
                progress INTEGER DEFAULT 0,
                target_zone TEXT DEFAULT '',
                carrying TEXT DEFAULT '', -- '' | 'script' | 'video' | 'reject'
                skill_score INTEGER NOT NULL DEFAULT 88,
                hr_note TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_name TEXT NOT NULL,
                skill_area TEXT NOT NULL,
                rule_text TEXT NOT NULL,
                avoid_text TEXT DEFAULT '',
                win_text TEXT DEFAULT '',
                mastery_score REAL DEFAULT 88.0,
                source TEXT DEFAULT 'hr_mira',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'info',
                message TEXT NOT NULL,
                project_id TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ai_usage_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model TEXT NOT NULL,
                outcome TEXT NOT NULL,
                status_code INTEGER,
                prompt_tokens INTEGER,
                completion_tokens INTEGER,
                total_tokens INTEGER,
                estimated_cost_usd REAL,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                error_code TEXT NOT NULL DEFAULT '',
                error_message TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'application'
            );
            CREATE INDEX IF NOT EXISTS idx_ai_usage_provider_created
                ON ai_usage_events(provider_id, created_at);

            CREATE TABLE IF NOT EXISTS schedule_config (
                id TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                daily_time_local TEXT NOT NULL DEFAULT '19:50',
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                privacy_status TEXT NOT NULL DEFAULT 'public',
                auto_approve_scripts INTEGER NOT NULL DEFAULT 1,
                auto_publish INTEGER NOT NULL DEFAULT 0,
                min_director_score REAL NOT NULL DEFAULT 7.0,
                categories_json TEXT NOT NULL DEFAULT '["Minecraft Mysteries","Gaming Facts","Shocking Experiments","Horror Lore"]',
                last_run_at TEXT,
                next_run_at TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cloud_scheduled_jobs (
                id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                job_type TEXT NOT NULL,
                project_id TEXT DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                category TEXT NOT NULL DEFAULT 'Minecraft Mysteries',
                privacy_status TEXT NOT NULL DEFAULT 'public',
                auto_publish INTEGER NOT NULL DEFAULT 0,
                video_storage_key TEXT NOT NULL DEFAULT '',
                review_video_storage_key TEXT NOT NULL DEFAULT '',
                thumbnail_storage_key TEXT NOT NULL DEFAULT '',
                duration_sec REAL NOT NULL DEFAULT 0,
                video_local_path TEXT NOT NULL DEFAULT '',
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                scheduled_for TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                attempt_count INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 4,
                next_retry_at TEXT,
                is_permanent_error INTEGER NOT NULL DEFAULT 0,
                error_code TEXT NOT NULL DEFAULT '',
                last_error TEXT NOT NULL DEFAULT '',
                rejection_reason TEXT NOT NULL DEFAULT '',
                replacement_count INTEGER NOT NULL DEFAULT 0,
                max_replacements INTEGER NOT NULL DEFAULT 3,
                parent_job_id TEXT NOT NULL DEFAULT '',
                previous_topics_json TEXT NOT NULL DEFAULT '[]',
                reviewed_at TEXT,
                approved_at TEXT,
                uploaded_at TEXT,
                generated_at TEXT,
                youtube_video_id TEXT NOT NULL DEFAULT '',
                youtube_url TEXT NOT NULL DEFAULT '',
                locked_by TEXT NOT NULL DEFAULT '',
                locked_at TEXT,
                lease_expires_at TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS gameplay_rotation_state (
                id TEXT PRIMARY KEY,
                cycle_number INTEGER NOT NULL DEFAULT 1,
                queue_json TEXT NOT NULL DEFAULT '[]',
                used_ids_json TEXT NOT NULL DEFAULT '[]',
                last_gameplay_id TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cloud_job_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                worker_id TEXT NOT NULL,
                attempt_number INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                error_code TEXT NOT NULL DEFAULT '',
                youtube_video_id TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT,
                FOREIGN KEY (job_id) REFERENCES cloud_scheduled_jobs(id) ON DELETE CASCADE
            );
            """
        )
        _ensure_schema_migrations(conn)
        _seed_defaults(conn)


def _ensure_schema_migrations(conn: sqlite3.Connection) -> None:
    """Safely migrate existing SQLite databases when new columns are added."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(image_assets)").fetchall()}
    if "asset_role" not in cols:
        conn.execute("ALTER TABLE image_assets ADD COLUMN asset_role TEXT DEFAULT 'other'")
    if "is_transparent" not in cols:
        conn.execute("ALTER TABLE image_assets ADD COLUMN is_transparent INTEGER NOT NULL DEFAULT 0")
    if "mc_category" not in cols:
        conn.execute("ALTER TABLE image_assets ADD COLUMN mc_category TEXT DEFAULT ''")
    proj_cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
    if "video_speed" not in proj_cols:
        conn.execute("ALTER TABLE projects ADD COLUMN video_speed REAL NOT NULL DEFAULT 1.0")
    if "seo_json" not in proj_cols:
        conn.execute("ALTER TABLE projects ADD COLUMN seo_json TEXT NOT NULL DEFAULT '{}'")
    ag_cols = {r["name"] for r in conn.execute("PRAGMA table_info(agent_states)").fetchall()}
    if "skill_score" not in ag_cols:
        conn.execute("ALTER TABLE agent_states ADD COLUMN skill_score INTEGER NOT NULL DEFAULT 88")
    if "hr_note" not in ag_cols:
        conn.execute("ALTER TABLE agent_states ADD COLUMN hr_note TEXT DEFAULT ''")
    gameplay_cols = {r["name"] for r in conn.execute("PRAGMA table_info(gameplay_assets)").fetchall()}
    if "drive_file_id" not in gameplay_cols:
        conn.execute("ALTER TABLE gameplay_assets ADD COLUMN drive_file_id TEXT DEFAULT ''")
    if "file_size_bytes" not in gameplay_cols:
        conn.execute("ALTER TABLE gameplay_assets ADD COLUMN file_size_bytes INTEGER NOT NULL DEFAULT 0")
    if "drive_modified_time" not in gameplay_cols:
        conn.execute("ALTER TABLE gameplay_assets ADD COLUMN drive_modified_time TEXT DEFAULT ''")
    if "drive_md5_checksum" not in gameplay_cols:
        conn.execute("ALTER TABLE gameplay_assets ADD COLUMN drive_md5_checksum TEXT DEFAULT ''")
    if "drive_web_view_link" not in gameplay_cols:
        conn.execute("ALTER TABLE gameplay_assets ADD COLUMN drive_web_view_link TEXT DEFAULT ''")

    # Safely migrate cloud_scheduled_jobs for mandatory Video Review & Approval workflow
    cj_cols = {r["name"] for r in conn.execute("PRAGMA table_info(cloud_scheduled_jobs)").fetchall()}
    for col_name, col_def in (
        ("review_video_storage_key", "TEXT NOT NULL DEFAULT ''"),
        ("thumbnail_storage_key", "TEXT NOT NULL DEFAULT ''"),
        ("duration_sec", "REAL NOT NULL DEFAULT 0"),
        ("rejection_reason", "TEXT NOT NULL DEFAULT ''"),
        ("replacement_count", "INTEGER NOT NULL DEFAULT 0"),
        ("max_replacements", "INTEGER NOT NULL DEFAULT 3"),
        ("parent_job_id", "TEXT NOT NULL DEFAULT ''"),
        ("previous_topics_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("reviewed_at", "TEXT"),
        ("approved_at", "TEXT"),
        ("uploaded_at", "TEXT"),
        ("generated_at", "TEXT"),
    ):
        if col_name not in cj_cols:
            conn.execute(f"ALTER TABLE cloud_scheduled_jobs ADD COLUMN {col_name} {col_def}")

    # Ensure new niche 'Minecraft Lores' is added safely into existing active_categories & schedule_config
    now = utc_now()
    row_cats = conn.execute("SELECT value FROM settings WHERE key = 'active_categories'").fetchone()
    if row_cats:
        try:
            cats = json.loads(row_cats["value"] or "[]")
            if isinstance(cats, list) and "Minecraft Lores" not in cats:
                insert_at = 1 if "Minecraft Mysteries" in cats else len(cats)
                cats.insert(insert_at, "Minecraft Lores")
                conn.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = 'active_categories'", (json.dumps(cats), now))
        except Exception:
            pass

    sched_row = conn.execute("SELECT categories_json FROM schedule_config WHERE id = 'daily'").fetchone()
    if sched_row:
        try:
            scats = json.loads(sched_row["categories_json"] or "[]")
            if isinstance(scats, list) and "Minecraft Lores" not in scats:
                insert_at = 1 if "Minecraft Mysteries" in scats else len(scats)
                scats.insert(insert_at, "Minecraft Lores")
                conn.execute("UPDATE schedule_config SET categories_json = ?, updated_at = ? WHERE id = 'daily'", (json.dumps(scats), now))
        except Exception:
            pass

    # Ensure 12th employee Atlas exists cleanly on existing studio databases
    conn.execute(
        """
        INSERT OR IGNORE INTO agent_states
        (name, role, zone, status_text, badge_text, progress, target_zone, carrying, skill_score, hr_note, updated_at)
        VALUES ('Atlas', 'YT Publisher & SEO', 'publisher', 'Ready to optimize SEO & publish on active time', 'SEO & Timing', 0, 'publisher', '', 91, '', ?)
        """,
        (now,),
    )
    atlas_mem = conn.execute("SELECT COUNT(*) FROM agent_memories WHERE agent_name = 'Atlas'").fetchone()[0]
    if atlas_mem == 0:
        conn.execute(
            """
            INSERT INTO agent_memories (agent_name, skill_area, rule_text, avoid_text, win_text, mastery_score, source, created_at)
            VALUES ('Atlas', 'seo_and_timing', ?, ?, ?, 91.0, 'hr_install', ?)
            """,
            (
                "Craft curiosity-driven <=95-char Shorts titles with #Shorts, keyword-rich Hinglish/English descriptions, and 10-15 high-intent Minecraft tags; inspect audience active hours before publishing.",
                "Never publish off-peak without checking audience active windows, never exceed 100 title chars, and never omit searchable Minecraft entity keywords.",
                "Publishing right inside peak viewer hours with entity-matched tags maximizes initial Shorts velocity.",
                now,
            ),
        )


def _seed_defaults(conn: sqlite3.Connection) -> None:
    now = utc_now()
    default_settings = {
        "caption_script_mode": "hinglish",  # 'hinglish' | 'devanagari'
        "voice_name": "hi-IN-MadhurNeural",
        "voice_preset": "normal",
        "voice_pitch_semitones": "0",
        "voice_speed": "1.06",
        "video_speed": "1.00",
        "manual_approval_gate": "0",
        "auto_continuous_mode": "0",
        "auto_cleanup_rejected": "1",
        "active_categories": json.dumps(DEFAULT_CATEGORIES),
        "selected_category": "Minecraft Mysteries",
    }
    for k, v in default_settings.items():
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            (k, v, now),
        )

    default_connectors = [
        (
            "vidiq",
            "VidIQ Growth & YT Analytics (0 Credits)",
            "publishing_analytics",
            "vidiq_growth",
            "Sign in or sign up to connect your channel for full YouTube analytics, outlier scoring, free keyword research, and video uploads without using VidIQ credits.",
            json.dumps({"account_email": "", "channel_url": "", "credit_free_mode": True, "vidiq_portal_url": "https://app.vidiq.com/"}),
            json.dumps(["channel_analytics", "seo_score", "keyword_research", "video_upload", "zero_credits"]),
        ),
        (
            "youtube",
            "YouTube Channel & Studio",
            "publishing_analytics",
            "oauth2",
            "Sign up/in with your YouTube channel or grant Google permissions for full channel analytics, editing, uploading, deleting videos, and audience stats.",
            json.dumps({"channel_url": "", "client_id": "", "client_type": "web", "redirect_uri": "http://localhost:8000/api/connectors/youtube/oauth/callback"}),
            json.dumps(["channel_analytics", "video_upload", "video_edit", "video_delete", "audience_analytics", "daily_publish"]),
        ),
        (
            "elevenlabs",
            "ElevenLabs & Hindi Voice Studio",
            "voice",
            "voice_studio",
            "Sign in or sign up to activate free neural Hindi voiceovers immediately (no API key required), or paste your ElevenLabs API key.",
            json.dumps({
                "account_email": "",
                "voice_mode": "free_signin",
                "free_voice": "hi-IN-MadhurNeural",
                "voice_id": "",
                "voice_name": "Hindi Neural (Madhur)",
                "model_id": "eleven_multilingual_v2",
                "stability": 0.45,
                "similarity_boost": 0.78,
            }),
            json.dumps(["tts_hindi", "word_timestamps", "free_signin_voice", "elevenlabs_api"]),
        ),
        (
            "localhost_api",
            "Localhost Custom API Bridge",
            "ai_llm_vision",
            "localhost_bridge",
            "Connect ANY server running on http://localhost:<PORT> (FreeLLMAPI, LM Studio, Kokoro TTS, LocalAI, vLLM, or custom REST APIs) with auto port scan.",
            json.dumps({
                "base_url": "http://localhost:5173/v1",
                "service_type": "llm_openai",
                "text_model": "auto",
                "vision_model": "auto",
                "tts_voice": "af_heart",
                "tts_path": "/audio/speech",
                "test_path": "/models",
                "auth_header": "Authorization",
                "auth_prefix": "Bearer ",
            }),
            json.dumps(["localhost", "llm", "vision", "tts", "custom"]),
        ),
        (
            "openai",
            "OpenAI GPT",
            "ai_llm_vision",
            "api_key",
            "Alternative or backup LLM & Vision engine (GPT-4o / GPT-4o-mini) for scripts and image analysis.",
            json.dumps({"text_model": "gpt-4o-mini", "vision_model": "gpt-4o-mini", "base_url": "https://api.openai.com/v1"}),
            json.dumps(["llm", "vision", "scoring"]),
        ),
        (
            "ai_provider_omniroute",
            "OmniRoute AI Gateway",
            "ai_llm_vision",
            "ai_provider",
            "OmniRoute AI Gateway (https://omniroute-gateway-t6g8.onrender.com/v1) for text and vision tasks.",
            json.dumps({"enabled": True, "priority": 1, "model": "auto/best-fast", "vision_model": "auto/best-fast"}),
            json.dumps(["llm", "vision"]),
        ),
        (
            "ai_provider_gemini",
            "Google Gemini",
            "ai_llm_vision",
            "ai_provider",
            "Gemini API provider for text and image analysis. API keys are encrypted when stored in connector settings.",
            json.dumps({"enabled": False, "priority": 2, "model": "", "vision_model": ""}),
            json.dumps(["llm", "vision"]),
        ),
        (
            "ai_provider_groq",
            "Groq",
            "ai_llm_vision",
            "ai_provider",
            "Groq API provider for text and image analysis. API keys are encrypted when stored in connector settings.",
            json.dumps({"enabled": False, "priority": 3, "model": "", "vision_model": ""}),
            json.dumps(["llm", "vision"]),
        ),
        (
            "ai_provider_cerebras",
            "Cerebras",
            "ai_llm_vision",
            "ai_provider",
            "Cerebras API provider for text and image analysis. API keys are encrypted when stored in connector settings.",
            json.dumps({"enabled": False, "priority": 4, "model": "", "vision_model": ""}),
            json.dumps(["llm", "vision"]),
        ),
        (
            "ai_provider_openrouter",
            "OpenRouter",
            "ai_llm_vision",
            "ai_provider",
            "OpenRouter API provider. The model catalog is limited to zero-priced text models.",
            json.dumps({"enabled": False, "priority": 5, "model": "", "vision_model": ""}),
            json.dumps(["llm", "vision"]),
        ),
        (
            "ollama",
            "Ollama Local Models",
            "ai_llm_vision",
            "local",
            "Auto-detects local models (Gemma, Qwen, LLaVA) running on localhost:11434 for zero-cost offline processing.",
            json.dumps({"base_url": "http://localhost:11434", "text_model": "", "vision_model": ""}),
            json.dumps(["llm", "vision", "local"]),
        ),
        (
            "yt_research",
            "YouTube & Trend Scraper",
            "research",
            "builtin",
            "Built-in yt-dlp + YouTube metadata/transcript analyzer for @catkincraft and competitor research (no key needed).",
            json.dumps({"status_note": "Ready via built-in yt-dlp"}),
            json.dumps(["channel_scrape", "transcripts", "trends"]),
        ),
    ]
    for cid, name, cat, kind, desc, cfg, caps in default_connectors:
        status = "connected" if kind == "builtin" else "disconnected"
        conn.execute(
            """
            INSERT OR IGNORE INTO connectors
            (id, name, category, kind, description, status, config_json, capabilities_json, is_custom, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (cid, name, cat, kind, desc, status, cfg, caps, now),
        )

    # Pre-seed @catkincraft channel record so the studio knows the reference blueprint right away
    catkincraft_blueprint = {
        "channel_name": "Catkin Craft",
        "format": "YouTube Shorts (9:16, 45-58s)",
        "upload_cadence": "Daily (~20:00 UTC)",
        "target_language": "Hindi (adapted from @catkincraft English style)",
        "hook_formula": "Instant shocking question or wild premise in first 2.5 seconds ('Kya aapko pata hai...', 'Ye Minecraft ka sabse...')",
        "visual_recipe": [
            "Full-screen fast-paced Minecraft parkour background",
            "Centered visual card (~78% width) swapping every 1.2-2.5s synced to spoken beats & emotions",
            "Top bold short captions (2-5 words per beat) with thick dark outline",
            "Large expressive reaction emoji right above the image card (😱 💀 🤔 😭 😎 😈)",
        ],
        "script_structure": [
            "1. Shocking Question / Claim Hook (0-4s)",
            "2. Relatable Player Contrast ('Jabki zyadatar players...', 4-10s)",
            "3. Investigation / Escalating Evidence (10-35s)",
            "4. Mind-Blowing Twist or Real-World Parallel (35-48s)",
            "5. Crisp Punchy Payoff / Loopable Ending (48-55s)",
        ],
        "top_winning_patterns": [
            "Hidden lore / creepy mysteries (Herobrine, Villager Religion, Secret Worlds)",
            "Absurd extremes / experiments (Most Expensive, Laggiest, Slowest, 2TB RAM)",
            "Weird real-life + Minecraft crossovers (Official Laptop Disaster, Priest Plays Minecraft)",
        ],
    }
    conn.execute(
        """
        INSERT OR IGNORE INTO channels (id, role, url_or_handle, channel_id, title, description, style_blueprint_json)
        VALUES (?, 'example', ?, 'UCGdadSWBDgydRin6IOfPs-Q', 'Catkin Craft', ?, ?)
        """,
        (
            "example_catkincraft",
            DEFAULT_EXAMPLE_CHANNEL,
            "Minecraft educational videos and news recap. Daily Shorts format.",
            json.dumps(catkincraft_blueprint),
        ),
    )

    agents = [
        ("Nova", "Researcher", "research", "Monitoring channels & trending topics", "Topic Intel", 0, "research", ""),
        ("Echo", "Scriptwriter", "research", "Ready to write Hinglish Shorts scripts", "Hinglish Writer", 0, "research", ""),
        ("Max", "Approver", "approver", "Reviewing script stack", "Quality Gate", 0, "approver", ""),
        ("Kairo", "Channel Strategist", "strategist", "Auditing YT channel & coaching team", "YT Coach", 0, "strategist", ""),
        ("Pixel", "Web Image Scout", "scout", "Waiting for approved script to hunt web images", "Web Scout", 0, "scout", ""),
        ("Mika", "Producer 1", "production", "Waiting for an approved script", "free", 0, "production", ""),
        ("Rio", "Producer 2", "production", "Waiting for an approved script", "free", 0, "production", ""),
        ("Vex", "Video Editor", "editor", "Waiting for video to trim & add FX/SFX", "Post-FX & Trim", 0, "editor", ""),
        ("Omar", "Director", "director", "Waiting for a finished video", "Director", 0, "director", ""),
        ("Atlas", "YT Publisher & SEO", "publisher", "Ready to optimize SEO & publish on active time", "SEO & Timing", 0, "publisher", ""),
        ("Mira", "Expert HR & Coach", "hr", "Roaming studio · Coaching all experts", "HR Expert", 0, "hr", ""),
        ("Zed", "Cleanup", "reject", "Guarding Reject Corner", "Cleanup", 0, "reject", ""),
    ]
    for name, role, zone, status_text, badge, prog, tzone, carrying in agents:
        conn.execute(
            """
            INSERT OR IGNORE INTO agent_states
            (name, role, zone, status_text, badge_text, progress, target_zone, carrying, skill_score, hr_note, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 90, '', ?)
            """,
            (name, role, zone, status_text, badge, prog, tzone, carrying, now),
        )

    # Install foundational expert skill knowledge in agent_memories if brand new
    mem_cnt = conn.execute("SELECT COUNT(*) FROM agent_memories").fetchone()[0]
    if mem_cnt == 0:
        starter_skills = [
            ("Nova", "topic_demand", "Choose visual Minecraft mysteries, mob secrets, or impossible experiments with an immediate curiosity gap.", "Avoid vague trivia without a visual payoff or sequel-only Part 1 setups.", "Curiosity gap + specific Minecraft mob/mechanic wins highest CTR.", 90.0),
            ("Echo", "hinglish_retention", "Open Beat 0 with a shocking 2-second Hindi/Hinglish question/claim, connect every line cleanly with magar/lekin/sach toh ye hai, use 2-4 words per beat, and assign character/meme/topic roles.", "Never use '...' ellipses, formal Hindi words, or slow multi-sentence intros before the hook.", "Hook (0-2s) -> Contrast (2-6s) -> Proof (6-18s) -> Twist (18-24s) -> Comment Payoff.", 90.0),
            ("Max", "calibrated_qa", "Judge scripts strictly as a TEXT STORYBOARD: verify strong opening hook, natural Hinglish coherence, 14-35 fast beats, and payoff.", "NEVER reject a good script just because rendered video frames/audio aren't attached yet — Mika/Vex handle rendering!", "Fair calibrated QA passes viral hooks cleanly while catching broken/boring drafts.", 90.0),
            ("Pixel", "visual_scouting", "Check Image Pack first (Main Character + Memes + Entities), download ONLY fresh Minecraft-specific images for missing topic nouns, never reuse non-meme scenes.", "Never download generic real-world stock photos or duplicate static Minecraft screenshots.", "Parallel Minecraft-specific scouting + rich pack utilization.", 90.0),
            ("Mika", "visual_director", "Balance Main Character (~30-35%), Memes (~20-25% matching emotional reactions), and Unique Topic Images (~40-50%) with ZERO repeats for non-meme/non-character assets.", "Never repeat Minecraft scene/entity images in the same video or leave pack memes unused.", "Dynamic 3-way alternation makes Shorts feel alive like creator edits.", 90.0),
            ("Vex", "post_fx_speed", "Trim dead trailing silence cleanly, layer punchy hook/twist/transition SFX (whoosh/boom/pop/chime), and encode in single fast pass without duplicate slow re-encodes.", "Never leave trailing dead air or waste 25s on redundant second x264 video passes.", "Crisp sub-0.2s tail trim + emotional SFX accents + fast remux.", 90.0),
            ("Omar", "director_qa", "Audit finished MP4 with PIL frame checks + Vision (or text-verified metrics fallback), confirming 9:16 quality, varied visuals, and strong pacing.", "Never reject a valid rendered MP4 with 2.0/10 just because a local Vision proxy lacked multimodal support.", "Accurate end-to-end QA verifying audio duration, frame variance, and visual variety.", 90.0),
            ("Atlas", "seo_and_timing", "Craft curiosity-driven <=95-char Shorts titles with #Shorts, keyword-rich Hinglish/English descriptions, and 10-15 high-intent Minecraft tags; inspect audience active hours before publishing.", "Never publish off-peak without checking audience active windows, never exceed 100 title chars, and never omit searchable Minecraft entity keywords.", "Publishing right inside peak viewer hours with entity-matched tags maximizes initial Shorts velocity.", 91.0),
        ]
        for ag, sa, rule, avoid, win, sc in starter_skills:
            conn.execute(
                """
                INSERT INTO agent_memories (agent_name, skill_area, rule_text, avoid_text, win_text, mastery_score, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'hr_install', ?)
                """,
                (ag, sa, rule, avoid, win, sc, now),
            )

    conn.execute(
        """
        INSERT OR IGNORE INTO schedule_config (id, enabled, daily_time_local, timezone, updated_at)
        VALUES ('daily', 1, '19:50', 'Asia/Kolkata', ?)
        """,
        (now,),
    )


def get_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def get_kairo_directives() -> dict[str, Any]:
    raw = get_setting("kairo_directives_json", "")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def get_rejection_lessons(limit: int = 8) -> list[dict[str, Any]]:
    raw = get_setting("rejection_lessons_json", "")
    if not raw:
        return []
    try:
        items = json.loads(raw)
        return items[-limit:] if isinstance(items, list) else []
    except Exception:
        return []


def append_rejection_lesson(lesson: dict[str, Any]) -> list[dict[str, Any]]:
    items = get_rejection_lessons(limit=30)
    items.append(lesson)
    items = items[-15:]
    set_setting("rejection_lessons_json", json.dumps(items, ensure_ascii=False))
    return items


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, utc_now()),
        )


def log_activity(agent: str, message: str, level: str = "info", project_id: str = "") -> dict[str, Any]:
    now = utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO activity_logs (agent, level, message, project_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (agent, level, message, project_id, now),
        )
        return {
            "id": cur.lastrowid,
            "agent": agent,
            "level": level,
            "message": message,
            "project_id": project_id,
            "created_at": now,
        }


def update_agent_state(
    name: str,
    *,
    status_text: str | None = None,
    badge_text: str | None = None,
    progress: int | None = None,
    target_zone: str | None = None,
    carrying: str | None = None,
    skill_score: int | None = None,
    hr_note: str | None = None,
) -> None:
    sets = ["updated_at = ?"]
    vals: list[Any] = [utc_now()]
    if status_text is not None:
        sets.append("status_text = ?")
        vals.append(status_text)
    if badge_text is not None:
        sets.append("badge_text = ?")
        vals.append(badge_text)
    if progress is not None:
        sets.append("progress = ?")
        vals.append(progress)
    if target_zone is not None:
        sets.append("target_zone = ?")
        vals.append(target_zone)
    if carrying is not None:
        sets.append("carrying = ?")
        vals.append(carrying)
    if skill_score is not None:
        sets.append("skill_score = ?")
        vals.append(max(40, min(100, int(skill_score))))
    if hr_note is not None:
        sets.append("hr_note = ?")
        vals.append(hr_note[:240])
    vals.append(name)
    with get_conn() as conn:
        conn.execute(f"UPDATE agent_states SET {', '.join(sets)} WHERE name = ?", vals)


def get_agent_memories(agent_name: str, limit: int = 6) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM agent_memories WHERE agent_name = ? ORDER BY id DESC LIMIT ?",
            (agent_name, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def record_agent_memory(
    agent_name: str,
    skill_area: str,
    rule_text: str,
    avoid_text: str = "",
    win_text: str = "",
    mastery_score: float = 88.0,
    source: str = "hr_mira",
) -> None:
    now = utc_now()
    # Normalize scores safely whether passed on 0-1, 1-10, or 0-100 scale
    sc = float(mastery_score or 88.0)
    if 0.0 < sc <= 1.0:
        sc *= 100.0
    elif 1.0 < sc <= 10.0:
        sc *= 10.0
    sc = max(65.0, min(99.0, sc))
    with get_conn() as conn:
        # Prevent excessive duplicate growth per agent (keep last 20 memories per employee)
        conn.execute(
            """
            INSERT INTO agent_memories (agent_name, skill_area, rule_text, avoid_text, win_text, mastery_score, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (agent_name, skill_area[:60], rule_text[:300], avoid_text[:250], win_text[:250], sc, source, now),
        )
        conn.execute(
            """
            DELETE FROM agent_memories WHERE agent_name = ? AND id NOT IN (
                SELECT id FROM agent_memories WHERE agent_name = ? ORDER BY id DESC LIMIT 20
            )
            """,
            (agent_name, agent_name),
        )
    update_agent_state(agent_name, skill_score=int(round(sc)), hr_note=rule_text[:200])


def get_all_agent_skills_overview() -> list[dict[str, Any]]:
    with get_conn() as conn:
        agents = [dict(r) for r in conn.execute("SELECT name, role, skill_score, hr_note, status_text, badge_text FROM agent_states").fetchall()]
        for a in agents:
            mems = conn.execute(
                "SELECT skill_area, rule_text, avoid_text, win_text, mastery_score, source, created_at FROM agent_memories WHERE agent_name = ? ORDER BY id DESC LIMIT 4",
                (a["name"],),
            ).fetchall()
            a["memories"] = [dict(m) for m in mems]
        return agents
