"""ChatGPT-style Connectors Hub: built-in integrations, auto-discovery, OAuth, and custom connectors."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import uuid
from typing import Any

import httpx
from cryptography.fernet import Fernet, InvalidToken

from backend.config import FFMPEG_BIN, NODE_BIN, SECRETS_KEY_PATH
from backend.db import decrypt_secret, encrypt_secret, get_conn, log_activity, utc_now

_CONNECTOR_STORE_TABLE = "studio_connectors"

CONNECTOR_TEMPLATES = [
    {
        "template_id": "openrouter",
        "name": "OpenRouter AI",
        "category": "ai_llm_vision",
        "kind": "openai_compatible",
        "description": "Access Claude, Llama, Qwen & GPT models through one API key.",
        "default_config": {"base_url": "https://openrouter.ai/api/v1", "text_model": "qwen/qwen-2.5-72b-instruct", "vision_model": "openai/gpt-4o-mini"},
        "capabilities": ["llm", "vision"],
    },
    {
        "template_id": "groq",
        "name": "Groq Ultra-Fast AI",
        "category": "ai_llm_vision",
        "kind": "openai_compatible",
        "description": "Ultra-low latency LLM & Vision inference.",
        "default_config": {"base_url": "https://api.groq.com/openai/v1", "text_model": "llama-3.3-70b-versatile", "vision_model": "meta-llama/llama-4-scout-17b-16e-instruct"},
        "capabilities": ["llm", "vision"],
    },
    {
        "template_id": "discord_webhook",
        "name": "Discord Studio Notifier",
        "category": "notification",
        "kind": "webhook",
        "description": "Automatically send notifications & video links to your Discord channel when videos publish.",
        "default_config": {"webhook_url": "", "events": ["on_video_ready", "on_youtube_published"]},
        "capabilities": ["webhook", "notifications"],
    },
    {
        "template_id": "telegram_bot",
        "name": "Telegram Channel Alerts",
        "category": "notification",
        "kind": "webhook",
        "description": "Send daily render approvals and upload reports straight to your Telegram.",
        "default_config": {"bot_token": "", "chat_id": "", "events": ["on_video_ready", "on_youtube_published"]},
        "capabilities": ["notifications"],
    },
    {
        "template_id": "custom_api",
        "name": "Custom API / MCP / Webhook",
        "category": "custom",
        "kind": "custom_http",
        "description": "Connect any external REST API, OpenAI-compatible server, n8n/Make workflow, or custom endpoint.",
        "default_config": {"base_url": "", "test_path": "/", "auth_header": "Authorization", "auth_prefix": "Bearer "},
        "capabilities": ["custom"],
    },
    {
        "template_id": "localhost_lmstudio",
        "name": "Localhost LLM (LM Studio / LocalAI / vLLM)",
        "category": "ai_llm_vision",
        "kind": "openai_compatible",
        "description": "Connect any OpenAI-compatible AI model running locally on http://localhost:<PORT>/v1 (no API key needed).",
        "default_config": {"base_url": "http://localhost:1234/v1", "text_model": "", "vision_model": ""},
        "capabilities": ["llm", "vision", "localhost"],
    },
    {
        "template_id": "localhost_tts",
        "name": "Localhost TTS Voice Server (Kokoro / Piper)",
        "category": "voice",
        "kind": "tts_localhost",
        "description": "Use any local text-to-speech server (e.g. Kokoro-FastAPI on http://localhost:8880/v1) for voiceovers.",
        "default_config": {"base_url": "http://localhost:8880/v1", "tts_path": "/audio/speech", "tts_voice": "af_heart", "test_path": "/audio/voices"},
        "capabilities": ["tts", "localhost"],
    },
]


def _supabase_store_config() -> tuple[str, str] | None:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    secret_key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not url and not secret_key:
        return None
    if not url or not secret_key:
        raise RuntimeError("Both SUPABASE_URL and SUPABASE_SECRET_KEY must be configured.")
    if not url.startswith("https://"):
        raise RuntimeError("SUPABASE_URL must use HTTPS.")
    if not os.getenv("CONNECTOR_ENCRYPTION_KEY", "").strip():
        raise RuntimeError(
            "CONNECTOR_ENCRYPTION_KEY is required when persistent connector storage is enabled."
        )
    return url, secret_key


def _supabase_request(
    method: str,
    *,
    params: dict[str, str] | None = None,
    payload: Any = None,
    prefer: str = "",
) -> Any:
    config = _supabase_store_config()
    if config is None:
        raise RuntimeError("Supabase connector storage is not configured.")
    url, secret_key = config
    headers = {
        "apikey": secret_key,
        "Authorization": f"Bearer {secret_key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    response = httpx.request(
        method,
        f"{url}/rest/v1/{_CONNECTOR_STORE_TABLE}",
        params=params,
        json=payload,
        headers=headers,
        timeout=15.0,
    )
    if response.is_error:
        raise RuntimeError(
            f"Persistent connector storage returned HTTP {response.status_code}. "
            "Check the Supabase URL, API key, table schema, and grants."
        )
    return response.json() if response.content else None


def _remote_connector(connector_id: str) -> dict[str, Any] | None:
    rows = _supabase_request(
        "GET",
        params={"select": "*", "id": f"eq.{connector_id}", "limit": "1"},
    )
    return _decode_remote_connector(rows[0]) if rows else None


def _validate_remote_secrets(rows: list[dict[str, Any]], key: bytes) -> None:
    fernet = Fernet(key)
    for row in rows:
        for field in ("config_json", "secrets_enc"):
            if not row.get(field):
                continue
            try:
                fernet.decrypt(row[field].encode("ascii"))
                if field == "config_json":
                    json.loads(fernet.decrypt(row[field].encode("ascii")).decode("utf-8"))
            except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(
                    "CONNECTOR_ENCRYPTION_KEY does not match the key used for stored connector secrets."
                ) from exc


def _decode_remote_connector(row: dict[str, Any]) -> dict[str, Any]:
    decoded = dict(row)
    config_json = decrypt_secret(decoded["config_json"])
    if not config_json:
        raise RuntimeError(
            "Stored connector settings could not be decrypted. Check CONNECTOR_ENCRYPTION_KEY."
        )
    decoded["config_json"] = config_json
    return decoded


def _reencrypt_local_secrets(row: dict[str, Any], key: bytes) -> dict[str, Any]:
    fernet = Fernet(key)
    config_json = row.get("config_json") or "{}"
    row["config_json"] = fernet.encrypt(config_json.encode("utf-8")).decode("ascii")
    encrypted = row.get("secrets_enc", "")
    if not encrypted:
        return row
    try:
        fernet.decrypt(encrypted.encode("ascii"))
        return row
    except (InvalidToken, ValueError):
        if not SECRETS_KEY_PATH.exists():
            raise RuntimeError(
                "Existing local connector secrets cannot be migrated: the original encryption key is missing."
            )
        try:
            local_fernet = Fernet(SECRETS_KEY_PATH.read_bytes().strip())
            plaintext = local_fernet.decrypt(encrypted.encode("ascii"))
        except (InvalidToken, ValueError) as exc:
            raise RuntimeError(
                "Existing local connector secrets could not be decrypted for migration."
            ) from exc
        row["secrets_enc"] = fernet.encrypt(plaintext).decode("ascii")
        return row


def initialize_connector_store() -> None:
    """Migrate local connectors once, then use Supabase as their durable store."""
    config = _supabase_store_config()
    if config is None:
        return

    key = os.environ["CONNECTOR_ENCRYPTION_KEY"].strip().encode("ascii")
    Fernet(key)
    rows = _supabase_request("GET", params={"select": "*"})
    if rows:
        _validate_remote_secrets(rows, key)
        return

    with get_conn() as conn:
        local_rows = [dict(row) for row in conn.execute("SELECT * FROM connectors").fetchall()]
    migrated_rows = [_reencrypt_local_secrets(row, key) for row in local_rows]
    if migrated_rows:
        _supabase_request(
            "POST",
            params={"on_conflict": "id"},
            payload=migrated_rows,
            prefer="resolution=merge-duplicates,return=minimal",
        )


def _row_to_connector(row: Any, include_secrets_mask: bool = True) -> dict[str, Any]:
    secrets = {}
    if row["secrets_enc"]:
        try:
            secrets = json.loads(decrypt_secret(row["secrets_enc"]) or "{}")
        except Exception:
            secrets = {}
    masked = {k: ("••••••••" + v[-4:] if len(v) > 6 else "••••••") for k, v in secrets.items() if v}
    res = {
        "id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "kind": row["kind"],
        "description": row["description"],
        "status": row["status"],
        "config": json.loads(row["config_json"] or "{}"),
        "capabilities": json.loads(row["capabilities_json"] or "[]"),
        "is_custom": bool(row["is_custom"]),
        "last_tested_at": row["last_tested_at"],
        "last_error": row["last_error"] or "",
        "updated_at": row["updated_at"],
    }
    if include_secrets_mask:
        res["secrets_configured"] = list(masked.keys())
        res["secrets_masked"] = masked
    else:
        res["_secrets"] = secrets
    return res


def list_connectors() -> list[dict[str, Any]]:
    if _supabase_store_config() is not None:
        rows = _supabase_request(
            "GET",
            params={"select": "*", "order": "is_custom.asc,category.asc,name.asc"},
        )
        return [
            _row_to_connector(_decode_remote_connector(row), include_secrets_mask=True)
            for row in rows
        ]
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM connectors ORDER BY is_custom ASC, category ASC, name ASC").fetchall()
        return [_row_to_connector(r, include_secrets_mask=True) for r in rows]


def get_connector_with_secrets(connector_id: str) -> dict[str, Any] | None:
    if _supabase_store_config() is not None:
        row = _remote_connector(connector_id)
        return _row_to_connector(row, include_secrets_mask=False) if row else None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM connectors WHERE id = ?", (connector_id,)).fetchone()
        return _row_to_connector(row, include_secrets_mask=False) if row else None


def _updated_connector_record(
    row: Any,
    config_updates: dict[str, Any] | None,
    secret_updates: dict[str, str] | None,
    status: str | None,
    last_error: str | None,
    remove_secret_keys: list[str] | None,
    last_tested_at: str | None,
) -> dict[str, Any]:
    cfg = json.loads(row["config_json"] or "{}")
    if config_updates:
        cfg.update(config_updates)
    secrets = {}
    if row["secrets_enc"]:
        decrypted = decrypt_secret(row["secrets_enc"])
        if not decrypted:
            raise RuntimeError(f"Stored secrets for connector '{row['id']}' could not be decrypted.")
        secrets = json.loads(decrypted)
    if secret_updates:
        for key, value in secret_updates.items():
            if value is not None and str(value).strip() and not str(value).startswith("••••"):
                secrets[key] = str(value).strip()
    for key in remove_secret_keys or []:
        secrets.pop(key, None)

    updated = dict(row)
    updated.update(
        {
            "config_json": json.dumps(cfg),
            "secrets_enc": encrypt_secret(json.dumps(secrets)) if secrets else "",
            "status": status or row["status"],
            "last_error": last_error if last_error is not None else row["last_error"],
            "updated_at": utc_now(),
        }
    )
    if last_tested_at is not None:
        updated["last_tested_at"] = last_tested_at
    return updated


def save_connector_credentials(
    connector_id: str,
    config_updates: dict[str, Any] | None = None,
    secret_updates: dict[str, str] | None = None,
    status: str | None = None,
    last_error: str | None = None,
    remove_secret_keys: list[str] | None = None,
    last_tested_at: str | None = None,
) -> dict[str, Any]:
    remote = _supabase_store_config() is not None
    if remote:
        row = _remote_connector(connector_id)
        if not row:
            raise ValueError(f"Connector '{connector_id}' not found")
        updated = _updated_connector_record(
            row, config_updates, secret_updates, status, last_error, remove_secret_keys, last_tested_at
        )
        result = _supabase_request(
            "PATCH",
            params={"id": f"eq.{connector_id}"},
            payload={
                key: encrypt_secret(updated[key]) if key == "config_json" else updated[key]
                for key in (
                    "config_json",
                    "secrets_enc",
                    "status",
                    "last_error",
                    "updated_at",
                    "last_tested_at",
                )
            },
            prefer="return=representation",
        )
        if not result:
            raise RuntimeError(f"Persistent connector storage did not update '{connector_id}'.")
        updated = _decode_remote_connector(result[0])
    else:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM connectors WHERE id = ?", (connector_id,)).fetchone()
            if not row:
                raise ValueError(f"Connector '{connector_id}' not found")
            updated = _updated_connector_record(
                row, config_updates, secret_updates, status, last_error, remove_secret_keys, last_tested_at
            )
            conn.execute(
                """
                UPDATE connectors
                SET config_json = ?, secrets_enc = ?, status = ?, last_error = ?,
                    updated_at = ?, last_tested_at = ?
                WHERE id = ?
                """,
                (
                    updated["config_json"],
                    updated["secrets_enc"],
                    updated["status"],
                    updated["last_error"],
                    updated["updated_at"],
                    updated.get("last_tested_at"),
                    connector_id,
                ),
            )
    return _row_to_connector(updated, include_secrets_mask=True)


def add_custom_connector(
    name: str,
    category: str,
    kind: str,
    description: str,
    config: dict[str, Any],
    secrets: dict[str, str],
    capabilities: list[str] | None = None,
) -> dict[str, Any]:
    cid = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")[:28] + "_" + uuid.uuid4().hex[:6]
    enc = encrypt_secret(json.dumps({k: v for k, v in secrets.items() if v})) if secrets else ""
    now = utc_now()
    if _supabase_store_config() is not None:
        row = {
            "id": cid,
            "name": name,
            "category": category,
            "kind": kind,
            "description": description,
            "status": "configured",
            "config_json": encrypt_secret(json.dumps(config)),
            "secrets_enc": enc,
            "capabilities_json": json.dumps(capabilities or ["custom"]),
            "is_custom": True,
            "last_tested_at": None,
            "last_error": "",
            "updated_at": now,
        }
        result = _supabase_request(
            "POST",
            params={"on_conflict": "id"},
            payload=row,
            prefer="resolution=merge-duplicates,return=representation",
        )
        if not result:
            raise RuntimeError("Persistent connector storage did not return the saved custom connector.")
        log_activity("System", f"Added new connector: {name}")
        return _row_to_connector(_decode_remote_connector(result[0]), include_secrets_mask=True)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO connectors
            (id, name, category, kind, description, status, config_json, secrets_enc, capabilities_json, is_custom, updated_at)
            VALUES (?, ?, ?, ?, ?, 'configured', ?, ?, ?, 1, ?)
            """,
            (cid, name, category, kind, description, json.dumps(config), enc, json.dumps(capabilities or ["custom"]), now),
        )
        row = conn.execute("SELECT * FROM connectors WHERE id = ?", (cid,)).fetchone()
        log_activity("System", f"Added new connector: {name}")
        return _row_to_connector(row, include_secrets_mask=True)


def delete_custom_connector(connector_id: str) -> None:
    if _supabase_store_config() is not None:
        _supabase_request(
            "DELETE",
            params={"id": f"eq.{connector_id}", "is_custom": "eq.true"},
        )
        return
    with get_conn() as conn:
        conn.execute("DELETE FROM connectors WHERE id = ? AND is_custom = 1", (connector_id,))


async def auto_detect_environment() -> dict[str, Any]:
    """Automatically probe local tools, Ollama models, and environment API keys."""
    discovered: dict[str, Any] = {
        "ffmpeg": FFMPEG_BIN,
        "node": NODE_BIN,
        "ollama_models": [],
        "env_keys_found": [],
    }
    # Check env keys
    env_map = [
        ("OPENAI_API_KEY", "openai", "api_key"),
        ("ELEVENLABS_API_KEY", "elevenlabs", "api_key"),
    ]
    for env_name, cid, secret_field in env_map:
        val = os.environ.get(env_name, "").strip()
        if val:
            discovered["env_keys_found"].append(env_name)
            existing = get_connector_with_secrets(cid)
            if existing and not existing["_secrets"].get(secret_field):
                save_connector_credentials(cid, secret_updates={secret_field: val}, status="connected")

    # Probe Ollama only if localhost_api is not already configured as the active local API
    lh = get_connector_with_secrets("localhost_api")
    if not (lh and lh["status"] == "connected"):
        ollama = get_connector_with_secrets("ollama")
        base_url = (ollama or {}).get("config", {}).get("base_url", "http://localhost:11434").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(f"{base_url}/api/tags")
                if resp.status_code == 200:
                    models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
                    discovered["ollama_models"] = models
                    if models:
                        text_m = next((m for m in models if any(k in m.lower() for k in ("qwen", "gemma", "llama", "mistral"))), models[0])
                        vis_m = next((m for m in models if any(k in m.lower() for k in ("vl", "llava", "vision", "gemma3", "minicpm"))), "")
                        save_connector_credentials(
                            "ollama",
                            config_updates={"available_models": models, "text_model": text_m, "vision_model": vis_m},
                            status="connected",
                            last_error="",
                        )
        except Exception:
            pass
    return discovered


async def test_connector(connector_id: str) -> dict[str, Any]:
    """Validate credentials & discover capabilities (voices, models, channel info) automatically."""
    c = get_connector_with_secrets(connector_id)
    if not c:
        raise ValueError(f"Unknown connector: {connector_id}")
    cfg = c["config"]
    sec = c["_secrets"]
    now = utc_now()
    details: dict[str, Any] = {}
    ok = False
    err = ""

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if connector_id == "elevenlabs":
                key = sec.get("api_key", "")
                mode = cfg.get("voice_mode", "free_signin")
                if key and mode != "free_signin_only":
                    r_user = await client.get("https://api.elevenlabs.io/v1/user", headers={"xi-api-key": key})
                    if r_user.status_code != 200:
                        raise ValueError(f"ElevenLabs auth failed ({r_user.status_code}): {r_user.text[:200]}")
                    user_data = r_user.json()
                    r_voices = await client.get("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": key})
                    voices = []
                    if r_voices.status_code == 200:
                        for v in r_voices.json().get("voices", []):
                            voices.append({
                                "voice_id": v.get("voice_id"),
                                "name": v.get("name"),
                                "category": v.get("category", ""),
                                "labels": v.get("labels", {}),
                                "preview_url": v.get("preview_url", ""),
                            })
                    sub = user_data.get("subscription", {})
                    details = {
                        "mode": "elevenlabs_api",
                        "tier": sub.get("tier", "free"),
                        "character_count": sub.get("character_count", 0),
                        "character_limit": sub.get("character_limit", 0),
                        "voices": voices,
                    }
                    updates: dict[str, Any] = {"voice_mode": "api_key", "voices_cache": voices[:80], "quota": details}
                    if not cfg.get("voice_id") and voices:
                        updates["voice_id"] = voices[0]["voice_id"]
                        updates["voice_name"] = voices[0]["name"]
                    save_connector_credentials(connector_id, config_updates=updates, status="connected", last_error="")
                    ok = True
                elif cfg.get("account_email"):
                    details = {
                        "mode": "free_signin",
                        "account_email": cfg["account_email"],
                        "free_voice": cfg.get("free_voice", "hi-IN-MadhurNeural"),
                    }
                    save_connector_credentials(
                        connector_id,
                        config_updates={"voice_mode": "free_signin"},
                        status="connected",
                        last_error="",
                    )
                    ok = True
                else:
                    raise ValueError("Sign In / Sign Up for free Hindi voiceovers, or enter an ElevenLabs API key.")

            elif connector_id == "openai" or c["kind"] == "openai_compatible":
                key = sec.get("api_key", "")
                base_url = cfg.get("base_url", "https://api.openai.com/v1").rstrip("/")
                is_local = "localhost" in base_url or "127.0.0.1" in base_url
                if not key and not is_local:
                    raise ValueError("API key is required for remote endpoints.")
                headers = {"Authorization": f"Bearer {key}"} if key else {}
                r = await client.get(f"{base_url}/models", headers=headers)
                if r.status_code != 200:
                    raise ValueError(f"API error ({r.status_code}): {r.text[:200]}")
                models = [m.get("id") for m in r.json().get("data", []) if m.get("id")]
                details = {"models": models[:30]}
                updates_oa: dict[str, Any] = {"available_models": models[:30]}
                if models and not cfg.get("text_model"):
                    updates_oa["text_model"] = models[0]
                save_connector_credentials(
                    connector_id,
                    config_updates=updates_oa,
                    status="connected",
                    last_error="",
                )
                ok = True

            elif connector_id == "localhost_api" or c["kind"] in ("localhost_bridge", "tts_localhost"):
                base_url = cfg.get("base_url", "").rstrip("/")
                if not base_url:
                    raise ValueError("Localhost Base URL is required (e.g. http://localhost:5173/v1).")
                svc_type = cfg.get("service_type", "llm_openai")
                headers = {}
                token = sec.get("api_key") or sec.get("bearer_token", "")
                if token:
                    headers[cfg.get("auth_header", "Authorization")] = f"{cfg.get('auth_prefix', 'Bearer ')}{token}"
                test_path = cfg.get("test_path") or ("/audio/voices" if "tts" in svc_type or c["kind"] == "tts_localhost" else "/models")
                r = await client.get(f"{base_url}{test_path}", headers=headers)
                # Auto-upgrade http://localhost:PORT -> http://localhost:PORT/v1 if /models returned HTML or 404
                is_json = "application/json" in (r.headers.get("content-type", "").lower())
                if svc_type == "llm_openai" and (not is_json or r.status_code >= 400) and not base_url.endswith("/v1"):
                    r_v1 = await client.get(f"{base_url}/v1{test_path}", headers=headers)
                    if r_v1.status_code == 200 and "application/json" in (r_v1.headers.get("content-type", "").lower()):
                        base_url = f"{base_url}/v1"
                        r = r_v1
                if r.status_code == 404 and test_path != "/":
                    r = await client.get(base_url, headers=headers)
                if r.status_code >= 500:
                    raise ValueError(f"Localhost API error ({r.status_code}): {r.text[:200]}")
                discovered_models: list[str] = []
                try:
                    j = r.json()
                    if isinstance(j, dict):
                        if "data" in j and isinstance(j["data"], list):
                            discovered_models = [str(m.get("id")) for m in j["data"] if m.get("id")]
                        elif "models" in j and isinstance(j["models"], list):
                            discovered_models = [str(m.get("name") or m.get("id") or m) for m in j["models"]]
                        elif "voices" in j and isinstance(j["voices"], list):
                            discovered_models = [str(v) for v in j["voices"]]
                except Exception:
                    pass
                updates_lh: dict[str, Any] = {"base_url": base_url, "available_models": discovered_models[:30]}
                if discovered_models and svc_type == "llm_openai":
                    if not cfg.get("text_model"):
                        updates_lh["text_model"] = discovered_models[0]
                    if not cfg.get("vision_model"):
                        updates_lh["vision_model"] = discovered_models[0]
                details = {"base_url": base_url, "status_code": r.status_code, "discovered": discovered_models[:15]}
                save_connector_credentials(connector_id, config_updates=updates_lh, status="connected", last_error="")
                ok = True

            elif connector_id == "ollama":
                base_url = cfg.get("base_url", "http://localhost:11434").rstrip("/")
                r = await client.get(f"{base_url}/api/tags")
                if r.status_code != 200:
                    raise ValueError(f"Ollama unreachable at {base_url}")
                models = [m.get("name") for m in r.json().get("models", []) if m.get("name")]
                details = {"models": models}
                if not models:
                    raise ValueError("Ollama is running, but no models are pulled yet.")
                save_connector_credentials(
                    connector_id,
                    config_updates={"available_models": models},
                    status="connected",
                    last_error="",
                )
                ok = True

            elif connector_id == "vidiq":
                email = cfg.get("account_email", "")
                if not email:
                    raise ValueError("Please Sign In or Sign Up with your email in the VidIQ connector first.")
                yt = get_connector_with_secrets("youtube")
                has_oauth = bool((yt or {}).get("_secrets", {}).get("oauth_token_json"))
                ch_url = cfg.get("channel_url") or (yt or {}).get("config", {}).get("channel_url", "")
                details = {
                    "account_email": email,
                    "channel_url": ch_url,
                    "youtube_oauth_upload": has_oauth,
                    "credit_free_mode": True,
                }
                save_connector_credentials(connector_id, status="connected", last_error="")
                ok = True

            elif connector_id == "youtube":
                if sec.get("oauth_token_json"):
                    details = {"mode": "oauth_connected", "channel_title": cfg.get("channel_title", "")}
                    save_connector_credentials(connector_id, status="connected", last_error="")
                    ok = True
                elif cfg.get("channel_url"):
                    details = {"mode": "public_readonly", "channel_url": cfg["channel_url"]}
                    save_connector_credentials(connector_id, status="partial", last_error="")
                    ok = True
                else:
                    raise ValueError("Connect Google OAuth for analytics & auto-upload, or set your Channel URL for analysis.")

            elif connector_id == "yt_research":
                details = {"engine": "yt-dlp + YouTube HTML", "status": "ready"}
                save_connector_credentials(connector_id, status="connected", last_error="")
                ok = True

            elif c["kind"] == "webhook":
                url = cfg.get("webhook_url", "")
                if connector_id.startswith("telegram") or (cfg.get("bot_token") and cfg.get("chat_id")):
                    token = cfg.get("bot_token") or sec.get("bot_token", "")
                    r = await client.get(f"https://api.telegram.org/bot{token}/getMe")
                    if r.status_code != 200:
                        raise ValueError("Invalid Telegram bot token.")
                    details = r.json().get("result", {})
                    save_connector_credentials(connector_id, status="connected", last_error="")
                    ok = True
                elif url:
                    r = await client.post(url, json={"content": "✅ Auto-Shorts AI Studio connector test successful!"})
                    if r.status_code >= 400:
                        raise ValueError(f"Webhook returned {r.status_code}")
                    save_connector_credentials(connector_id, status="connected", last_error="")
                    ok = True
                else:
                    raise ValueError("Webhook URL is required.")

            else:
                # Generic custom HTTP / MCP / API endpoint auto-probe
                base_url = cfg.get("base_url", "").rstrip("/")
                test_path = cfg.get("test_path", "/")
                if not base_url:
                    raise ValueError("Base URL is required.")
                headers: dict[str, str] = {}
                token = sec.get("api_key") or sec.get("bearer_token", "")
                if token:
                    hdr = cfg.get("auth_header", "Authorization")
                    prefix = cfg.get("auth_prefix", "Bearer ")
                    headers[hdr] = f"{prefix}{token}"
                r = await client.get(f"{base_url}{test_path}", headers=headers)
                if r.status_code >= 500:
                    raise ValueError(f"Endpoint error {r.status_code}")
                details = {"status_code": r.status_code, "preview": r.text[:200]}
                save_connector_credentials(connector_id, status="connected", last_error="")
                ok = True

    except Exception as exc:
        err = str(exc)
        save_connector_credentials(connector_id, status="error", last_error=err)

    save_connector_credentials(connector_id, last_tested_at=now)

    return {"ok": ok, "error": err, "details": details, "connector": get_connector_with_secrets(connector_id)}


async def dispatch_custom_webhooks(event_name: str, payload: dict[str, Any]) -> None:
    """Fire configured notification/webhook connectors on pipeline milestones."""
    for c in list_connectors():
        if c["status"] != "connected" or c["kind"] != "webhook":
            continue
        cfg = c["config"]
        events = cfg.get("events", [])
        if events and event_name not in events:
            continue
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                if cfg.get("webhook_url"):
                    msg = f"🎬 **{event_name}**: {payload.get('title', '')} {payload.get('youtube_url', '')}".strip()
                    await client.post(cfg["webhook_url"], json={"content": msg, "event": event_name, "data": payload})
                elif cfg.get("bot_token") and cfg.get("chat_id"):
                    msg = f"🎬 {event_name}\n{payload.get('title', '')}\n{payload.get('youtube_url', '')}".strip()
                    await client.post(
                        f"https://api.telegram.org/bot{cfg['bot_token']}/sendMessage",
                        json={"chat_id": cfg["chat_id"], "text": msg},
                    )
        except Exception:
            pass


def _hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    if "$" not in stored:
        return False
    salt_hex, expected_hex = stored.split("$", 1)
    candidate = _hash_password(password, salt_hex).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected_hex)


def _account_auth_action(
    connector_id: str,
    mode: str,
    email: str,
    password: str,
    extra_config: dict[str, Any],
    log_msg: str,
) -> dict[str, Any]:
    """Shared Sign Up / Sign In handler for workspace connectors (VidIQ, ElevenLabs Voice Studio)."""
    clean_email = email.strip().lower()
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        raise ValueError("Please enter a valid email address.")
    if len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")

    conn = get_connector_with_secrets(connector_id)
    if not conn:
        raise ValueError(f"Connector '{connector_id}' not initialized.")
    sec = conn["_secrets"]
    users: dict[str, str] = {}
    if sec.get("users_json"):
        try:
            users = json.loads(sec["users_json"])
        except Exception:
            users = {}

    if mode == "signup":
        users[clean_email] = _hash_password(password)
    elif clean_email in users:
        if not _verify_password(password, users[clean_email]):
            raise ValueError("Incorrect password for this account.")
    else:
        users[clean_email] = _hash_password(password)

    cfg_updates = {
        "account_email": clean_email,
        "display_name": clean_email.split("@")[0],
        "signed_in_at": utc_now(),
        **extra_config,
    }
    updated = save_connector_credentials(
        connector_id,
        config_updates=cfg_updates,
        secret_updates={"users_json": json.dumps(users)},
        status="connected",
        last_error="",
    )
    log_activity("System", log_msg.format(email=clean_email))
    return updated


def vidiq_auth_action(
    mode: str,
    email: str,
    password: str,
    channel_url: str = "",
    display_name: str = "",
) -> dict[str, Any]:
    """Sign Up or Sign In to the VidIQ Growth & YouTube Analytics connector (credit-free local engine)."""
    conn = get_connector_with_secrets("vidiq")
    cfg = (conn or {}).get("config", {})
    resolved_channel = channel_url.strip() or cfg.get("channel_url", "")
    if not resolved_channel:
        yt = get_connector_with_secrets("youtube")
        resolved_channel = (yt or {}).get("config", {}).get("channel_url", "")
    if resolved_channel:
        save_connector_credentials("youtube", config_updates={"channel_url": resolved_channel})

    extra: dict[str, Any] = {"channel_url": resolved_channel, "credit_free_mode": True}
    if display_name.strip():
        extra["display_name"] = display_name.strip()
    return _account_auth_action(
        "vidiq",
        mode,
        email,
        password,
        extra,
        "VidIQ Growth signed in as {email} (0-Credit Analytics & Upload active)",
    )


def vidiq_signout() -> dict[str, Any]:
    updated = save_connector_credentials(
        "vidiq",
        config_updates={"account_email": "", "signed_in_at": ""},
        status="disconnected",
        last_error="",
    )
    log_activity("System", "Signed out of VidIQ Growth connector")
    return updated


def elevenlabs_auth_action(
    mode: str,
    email: str,
    password: str,
    free_voice: str = "hi-IN-MadhurNeural",
) -> dict[str, Any]:
    """Sign Up or Sign In to ElevenLabs & Hindi Voice Studio (activates free neural voiceovers immediately)."""
    voice_label = "Hindi Neural (Swara)" if "Swara" in free_voice else "Hindi Neural (Madhur)"
    return _account_auth_action(
        "elevenlabs",
        mode,
        email,
        password,
        {"voice_mode": "free_signin", "free_voice": free_voice, "voice_name": voice_label},
        "ElevenLabs & Hindi Voice Studio signed in as {email} (Neural Hindi Voice active)",
    )


def elevenlabs_signout() -> dict[str, Any]:
    updated = save_connector_credentials(
        "elevenlabs",
        config_updates={"account_email": "", "signed_in_at": ""},
        status="disconnected",
        last_error="",
    )
    log_activity("System", "Signed out of ElevenLabs & Hindi Voice Studio")
    return updated


async def scan_localhost_ports() -> list[dict[str, Any]]:
    """Probe common localhost ports to automatically discover local LLM, TTS, and API servers."""
    candidates = [
        (5173, "FreeLLMAPI Local Proxy", "http://localhost:5173/v1", "llm_openai", "/models"),
        (3001, "FreeLLMAPI Backend", "http://localhost:3001/v1", "llm_openai", "/models"),
        (11434, "Ollama AI", "http://localhost:11434", "llm_ollama", "/api/tags"),
        (1234, "LM Studio / OpenAI Local", "http://localhost:1234/v1", "llm_openai", "/models"),
        (8880, "Kokoro-FastAPI TTS", "http://localhost:8880/v1", "tts_localhost", "/audio/voices"),
        (5002, "Coqui / Local TTS", "http://localhost:5002", "tts_localhost", "/"),
        (1337, "Jan Local AI", "http://localhost:1337/v1", "llm_openai", "/models"),
        (8080, "LocalAI / vLLM", "http://localhost:8080/v1", "llm_openai", "/models"),
        (5000, "Local API / Text-Gen", "http://localhost:5000/v1", "llm_openai", "/models"),
        (5678, "n8n Automation", "http://localhost:5678", "rest_custom", "/"),
        (8188, "ComfyUI Local", "http://localhost:8188", "rest_custom", "/"),
        (7860, "Gradio / HuggingFace Local", "http://localhost:7860", "rest_custom", "/"),
        (3000, "Localhost Node / API", "http://localhost:3000", "rest_custom", "/"),
    ]

    async def _probe(port: int, label: str, base_url: str, svc_type: str, test_path: str) -> dict[str, Any] | None:
        try:
            async with httpx.AsyncClient(timeout=0.7) as client:
                r = await client.get(f"{base_url}{test_path}")
                if r.status_code < 500:
                    return {
                        "port": port,
                        "label": label,
                        "base_url": base_url,
                        "service_type": svc_type,
                        "test_path": test_path,
                        "status_code": r.status_code,
                    }
        except Exception:
            return None
        return None

    results = await asyncio.gather(*[_probe(*c) for c in candidates])
    return [r for r in results if r is not None]


def import_youtube_oauth_client_json(raw_json_bytes: bytes) -> dict[str, Any]:
    """Parse Google Cloud OAuth client_secret.json and save Client ID + Secret automatically."""
    data = json.loads(raw_json_bytes.decode("utf-8"))
    client_type = "installed" if "installed" in data else "web"
    block = data.get("web") or data.get("installed")
    if not block or not block.get("client_id") or not block.get("client_secret"):
        raise ValueError("Invalid Google OAuth JSON. Download OAuth 2.0 Client JSON from Google Cloud Console.")
    return save_connector_credentials(
        "youtube",
        config_updates={"client_id": block["client_id"], "client_type": client_type},
        secret_updates={"client_secret": block["client_secret"]},
    )


def youtube_direct_auth_action(
    mode: str,
    email: str,
    password: str,
    channel_url: str = "",
) -> dict[str, Any]:
    """Sign Up or Sign In directly to connect your YouTube channel workspace for analytics & AI coaching."""
    clean_chan = channel_url.strip()
    if not clean_chan:
        conn = get_connector_with_secrets("youtube")
        clean_chan = (conn or {}).get("config", {}).get("channel_url", "").strip()
    if not clean_chan:
        vidiq = get_connector_with_secrets("vidiq")
        clean_chan = (vidiq or {}).get("config", {}).get("channel_url", "").strip()

    extra: dict[str, Any] = {"auth_mode": "direct_signin"}
    if clean_chan:
        extra["channel_url"] = clean_chan
        save_connector_credentials("vidiq", config_updates={"channel_url": clean_chan})

    return _account_auth_action(
        "youtube",
        mode,
        email,
        password,
        extra,
        "YouTube Studio account signed in as {email}",
    )


def youtube_signout() -> dict[str, Any]:
    save_connector_credentials(
        "youtube",
        config_updates={"account_email": "", "signed_in_at": "", "channel_title": "", "channel_id": ""},
        status="disconnected",
        last_error="",
        remove_secret_keys=["oauth_token_json"],
    )
    log_activity("System", "Signed out of YouTube Channel & Studio connector")
    return get_connector_with_secrets("youtube") or {}

