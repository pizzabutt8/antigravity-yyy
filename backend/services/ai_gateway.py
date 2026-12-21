"""Server-side multi-provider text and vision gateway."""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from backend.db import get_conn, utc_now
from backend.services.connectors import (
    get_connector_with_secrets,
    list_connectors,
    save_connector_credentials,
)

logger = logging.getLogger(__name__)

OMNIROUTE_BASE_URL = "https://omniroute-gateway-t6g8.onrender.com/v1"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-flash-latest")

PROVIDERS: dict[str, dict[str, str]] = {
    "gemini": {
        "name": "Google Gemini",
        "connector_id": "ai_provider_gemini",
        "key_env": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "kind": "gemini",
    },
    "groq": {
        "name": "Groq",
        "connector_id": "ai_provider_groq",
        "key_env": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1",
        "kind": "openai",
    },
    "cerebras": {
        "name": "Cerebras",
        "connector_id": "ai_provider_cerebras",
        "key_env": "CEREBRAS_API_KEY",
        "base_url": "https://api.cerebras.ai/v1",
        "kind": "openai",
    },
    "openrouter": {
        "name": "OpenRouter",
        "connector_id": "ai_provider_openrouter",
        "key_env": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "kind": "openai",
    },
    "omniroute": {
        "name": "OmniRoute AI Gateway (Optional Legacy)",
        "connector_id": "ai_provider_omniroute",
        "key_env": "OMNIROUTE_API_KEY",
        "base_url": OMNIROUTE_BASE_URL,
        "kind": "openai",
    },
}

_MODEL_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_MODEL_CACHE_SECONDS = 300
_PROVIDER_COOLDOWN_UNTIL: dict[str, float] = {}
_CONNECTOR_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CONNECTOR_CACHE_SECONDS = 15
_DASHBOARD_GEMINI_KEY_CACHE: tuple[float, str] | None = None
_DASHBOARD_GEMINI_KEY_TTL = 60


def get_dashboard_gemini_key() -> str:
    """Fetch optional admin-rotated Gemini API key from Supabase (`public.cloud_ai_keys`, service_role only)."""
    global _DASHBOARD_GEMINI_KEY_CACHE
    now = time.monotonic()
    if _DASHBOARD_GEMINI_KEY_CACHE is not None and now - _DASHBOARD_GEMINI_KEY_CACHE[0] < _DASHBOARD_GEMINI_KEY_TTL:
        return _DASHBOARD_GEMINI_KEY_CACHE[1]
    sb_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    sb_key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not sb_url or not sb_key:
        _DASHBOARD_GEMINI_KEY_CACHE = (now, "")
        return ""
    try:
        r = httpx.get(
            f"{sb_url}/rest/v1/cloud_ai_keys?id=eq.gemini&select=api_key&limit=1",
            headers={"apikey": sb_key, "Authorization": f"Bearer {sb_key}"},
            timeout=10.0,
        )
        if r.status_code == 200:
            rows = r.json()
            if isinstance(rows, list) and rows:
                val = str(rows[0].get("api_key") or "").strip()
                _DASHBOARD_GEMINI_KEY_CACHE = (now, val)
                return val
    except Exception:
        pass
    _DASHBOARD_GEMINI_KEY_CACHE = (now, "")
    return ""


def invalidate_provider_cache(provider_id: str) -> None:
    global _DASHBOARD_GEMINI_KEY_CACHE
    _CONNECTOR_CACHE.pop(provider_id, None)
    _MODEL_CACHE.pop(provider_id, None)
    _PROVIDER_COOLDOWN_UNTIL.pop(provider_id, None)
    if provider_id == "gemini":
        _DASHBOARD_GEMINI_KEY_CACHE = None


class ProviderRequestError(RuntimeError):
    def __init__(
        self,
        provider_id: str,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        error_code: str = "",
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_id = provider_id
        self.retryable = retryable
        self.status_code = status_code
        self.error_code = error_code
        self.retry_after = retry_after


def _connector(provider_id: str) -> dict[str, Any] | None:
    definition = PROVIDERS.get(provider_id)
    if not definition:
        cached = _CONNECTOR_CACHE.get(provider_id)
        if cached and time.monotonic() - cached[0] < _CONNECTOR_CACHE_SECONDS:
            return cached[1]
        connector = get_connector_with_secrets(provider_id)
        if not connector or connector.get("kind") != "openai_compatible":
            raise ValueError(f"Unknown AI provider: {provider_id}")
        _CONNECTOR_CACHE[provider_id] = (time.monotonic(), connector)
        return connector
    cached = _CONNECTOR_CACHE.get(provider_id)
    if cached and time.monotonic() - cached[0] < _CONNECTOR_CACHE_SECONDS:
        return cached[1]
    try:
        connector = get_connector_with_secrets(definition["connector_id"])
    except Exception:
        connector = None
    if not connector:
        env_present = bool(os.getenv(definition["key_env"], "").strip())
        default_model = DEFAULT_GEMINI_MODEL if provider_id == "gemini" else ("auto/best-fast" if provider_id == "omniroute" else "")
        connector = {
            "id": definition["connector_id"],
            "name": definition["name"],
            "category": "ai_llm_vision",
            "kind": "ai_provider",
            "status": "configured" if env_present else "disconnected",
            "config": {
                "enabled": provider_id == "gemini" and env_present,
                "priority": list(PROVIDERS).index(provider_id) + 1,
                "model": default_model,
                "vision_model": default_model,
            },
            "_secrets": {},
        }
    _CONNECTOR_CACHE[provider_id] = (time.monotonic(), connector)
    return connector


def _valid_compatible_base_url(value: Any) -> bool:
    try:
        parsed = urlsplit(str(value or "").strip())
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and parsed.hostname.lower() not in {"localhost", "127.0.0.1", "::1"}
        )
    except ValueError:
        return False


def _dynamic_provider_ids() -> list[str]:
    static_connector_ids = {item["connector_id"] for item in PROVIDERS.values()}
    static_base_urls = {item["base_url"].rstrip("/").lower() for item in PROVIDERS.values()}
    return [
        str(item["id"])
        for item in list_connectors()
        if item.get("kind") == "openai_compatible"
        and item.get("id") not in static_connector_ids
        and _valid_compatible_base_url((item.get("config") or {}).get("base_url"))
        and str((item.get("config") or {}).get("base_url", "")).strip().rstrip("/").lower()
        not in static_base_urls
    ]


def _provider_ids() -> list[str]:
    return [*PROVIDERS, *_dynamic_provider_ids()]


def _provider_definition(
    provider_id: str, connector: dict[str, Any] | None = None
) -> dict[str, str]:
    definition = PROVIDERS.get(provider_id)
    if definition:
        return definition
    connector = connector or _connector(provider_id)
    config = (connector or {}).get("config") or {}
    base_url = str(config.get("base_url", "")).strip().rstrip("/")
    if not connector or connector.get("kind") != "openai_compatible" or not _valid_compatible_base_url(base_url):
        raise ValueError(f"{(connector or {}).get('name', provider_id)} needs a valid HTTPS OpenAI-compatible base URL.")
    return {
        "name": str(connector.get("name") or provider_id),
        "connector_id": provider_id,
        "key_env": "OPENAI_API_KEY" if provider_id == "openai" else "",
        "base_url": base_url,
        "kind": "openai",
    }


def _provider_config(
    provider_id: str, connector: dict[str, Any] | None = None
) -> tuple[dict[str, Any], str, str]:
    if connector is None:
        connector = _connector(provider_id)
    definition = _provider_definition(provider_id, connector)
    config = (connector or {}).get("config", {})
    secrets = (connector or {}).get("_secrets", {})
    env_key = os.getenv(definition["key_env"], "").strip()
    stored_key = str(secrets.get("api_key", "")).strip()
    dashboard_key = get_dashboard_gemini_key() if provider_id == "gemini" else ""
    key = dashboard_key or stored_key or env_key
    key_source = (
        "dashboard_override"
        if dashboard_key
        else "encrypted_storage"
        if stored_key
        else "environment"
        if env_key
        else ""
    )
    if provider_id not in PROVIDERS:
        config = {
            **config,
            "enabled": config.get(
                "ai_gateway_enabled", bool(key) and bool((connector or {}).get("is_custom"))
            ),
            "priority": config.get("ai_gateway_priority", len(PROVIDERS) + 1),
            "model": config.get("text_model", ""),
            "vision_model": config.get("vision_model", ""),
        }
    elif provider_id == "gemini" and key:
        # When GEMINI_API_KEY is supplied via dashboard override or Actions secret, auto-enable
        # direct Gemini API so cloud workers don't stay stuck on a disabled legacy DB seed.
        auto_enable = True if key_source in ("environment", "dashboard_override") else config.get("enabled", True)
        config = {
            **config,
            "enabled": auto_enable,
            "priority": 1 if key_source in ("environment", "dashboard_override") else config.get("priority", 1),
            "model": str(config.get("model", "")).strip() or DEFAULT_GEMINI_MODEL,
            "vision_model": str(config.get("vision_model", "")).strip() or DEFAULT_GEMINI_MODEL,
        }
    elif provider_id == "omniroute" and key:
        # Legacy optional fallback only; never prioritized above direct Gemini API.
        config = {
            **config,
            "enabled": bool(config.get("enabled", False)),
            "priority": config.get("priority", 5),
            "model": str(config.get("model", "")).strip() or "auto/best-fast",
            "vision_model": str(config.get("vision_model", "")).strip() or "auto/best-fast",
        }
    return config, key, key_source


def _safe_provider_error(provider_id: str, response: httpx.Response, api_key: str = "") -> ProviderRequestError:
    status = response.status_code
    error_code = ""
    message = f"{_provider_definition(provider_id)['name']} returned HTTP {status}."
    try:
        body = response.json()
        err = body.get("error", body) if isinstance(body, dict) else {}
        if isinstance(err, dict):
            error_code = str(err.get("code") or err.get("type") or "")
            detail = str(err.get("message") or "")
            if detail:
                message += " " + detail[:220]
        elif isinstance(err, str):
            message += " " + err[:220]
    except (ValueError, TypeError):
        pass
    message = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[redacted]", message)
    message = re.sub(r"(?i)(api[_ -]?key[=: ]+)[^\s,;]+", r"\1[redacted]", message)
    if api_key:
        message = message.replace(api_key, "[redacted]")
    lower_message = message.lower()
    retryable = status in (408, 413, 425, 429, 500, 502, 503, 504)
    if status == 402:
        retryable = True
    if status != 401 and any(
        term in lower_message
        for term in (
            "quota",
            "resource_exhausted",
            "rate limit",
            "too many requests",
            "insufficient credits",
            "tokens per minute",
            "request too large",
            "tpm",
            "too many tokens",
            "payload too large",
        )
    ):
        retryable = True

    retry_after: float | None = None
    retry_header = response.headers.get("Retry-After", "")
    if retry_header:
        try:
            retry_after = max(0.0, min(float(retry_header), 3600.0))
        except ValueError:
            try:
                retry_time = datetime.strptime(retry_header, "%a, %d %b %Y %H:%M:%S GMT").replace(
                    tzinfo=timezone.utc
                )
                retry_after = max(0.0, min((retry_time - datetime.now(timezone.utc)).total_seconds(), 3600.0))
            except ValueError:
                pass

    if status in (401, 403):
        cooldown = _cooldown_setting("AI_AUTH_ERROR_COOLDOWN_SECONDS", 900)
    elif status in (408, 425, 429, 500, 502, 503, 504, 402):
        cooldown = _cooldown_setting("AI_PROVIDER_COOLDOWN_SECONDS", 60)
    else:
        cooldown = 0
    if cooldown:
        _PROVIDER_COOLDOWN_UNTIL[provider_id] = time.monotonic() + (retry_after or cooldown)
    return ProviderRequestError(
        provider_id,
        message,
        retryable=retryable,
        status_code=status,
        error_code=error_code,
        retry_after=retry_after,
    )


def _cooldown_setting(name: str, default: int) -> int:
    try:
        return max(0, min(int(os.getenv(name, str(default))), 3600))
    except ValueError:
        return default


def _wrap_transport_error(provider_id: str, exc: Exception) -> ProviderRequestError:
    retryable = isinstance(exc, (httpx.TimeoutException, httpx.TransportError))
    if retryable:
        cooldown = _cooldown_setting("AI_PROVIDER_COOLDOWN_SECONDS", 60)
        if cooldown:
            _PROVIDER_COOLDOWN_UNTIL[provider_id] = time.monotonic() + cooldown
    return ProviderRequestError(
        provider_id,
        f"{_provider_definition(provider_id)['name']} request failed: {type(exc).__name__}.",
        retryable=retryable,
    )


def _model_id(raw: dict[str, Any]) -> str:
    value = str(raw.get("id") or raw.get("name") or "")
    return value.removeprefix("models/")


def _model_price(raw: dict[str, Any]) -> dict[str, float] | None:
    pricing = raw.get("pricing")
    if not isinstance(pricing, dict):
        return None
    try:
        return {
            "prompt": float(pricing["prompt"]),
            "completion": float(pricing["completion"]),
        }
    except (KeyError, TypeError, ValueError):
        return None


def _catalog_model(provider_id: str, raw: dict[str, Any]) -> dict[str, Any] | None:
    model_id = _model_id(raw)
    if not model_id:
        return None
    supports_vision: bool | None = None
    price = _model_price(raw)

    if provider_id == "gemini":
        if "generateContent" not in raw.get("supportedGenerationMethods", []):
            return None
    elif provider_id == "openrouter":
        architecture = raw.get("architecture") or {}
        inputs = architecture.get("input_modalities") or []
        outputs = architecture.get("output_modalities") or []
        if inputs and "text" not in inputs:
            return None
        if outputs and "text" not in outputs:
            return None
        supports_vision = "image" in inputs
        if not model_id.endswith(":free") or price is None or price["prompt"] != 0 or price["completion"] != 0:
            return None
    elif provider_id not in PROVIDERS:
        architecture = raw.get("architecture") or {}
        inputs = architecture.get("input_modalities") or raw.get("input_modalities") or []
        if inputs:
            supports_vision = "image" in inputs
    return {
        "id": model_id,
        "supports_vision": supports_vision,
        "pricing": price,
    }


async def _fetch_models(provider_id: str, api_key: str) -> list[dict[str, Any]]:
    definition = _provider_definition(provider_id)
    headers = {"Authorization": f"Bearer {api_key}"} if definition["kind"] == "openai" else {
        "x-goog-api-key": api_key
    }
    url = f"{definition['base_url']}/models"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(_timeout_setting(), connect=10.0)
        ) as client:
            response = await client.get(url, headers=headers)
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        raise _wrap_transport_error(provider_id, exc) from exc
    if response.is_error:
        raise _safe_provider_error(provider_id, response, api_key)
    try:
        body = response.json()
        data = body.get("models", []) if provider_id == "gemini" else body.get("data", [])
        models = [model for item in data if isinstance(item, dict) if (model := _catalog_model(provider_id, item))]
    except (ValueError, AttributeError, TypeError) as exc:
        raise ProviderRequestError(provider_id, f"{definition['name']} returned an invalid model catalog.") from exc
    if provider_id == "openrouter":
        models.sort(key=lambda item: item["id"])
    _MODEL_CACHE[provider_id] = (time.monotonic(), models)
    return models


async def list_provider_models(provider_id: str, *, refresh: bool = False) -> list[dict[str, Any]]:
    if provider_id not in _provider_ids():
        raise ValueError(f"Unknown AI provider: {provider_id}")
    _, api_key, _ = _provider_config(provider_id)
    if not api_key:
        raise ValueError(f"Add an API key for {_provider_definition(provider_id)['name']} first.")
    cached = _MODEL_CACHE.get(provider_id)
    if not refresh and cached and time.monotonic() - cached[0] < _MODEL_CACHE_SECONDS:
        return [dict(model) for model in cached[1]]
    return await _fetch_models(provider_id, api_key)


def _timeout_setting(requested: float | None = None) -> float:
    try:
        configured = float(os.getenv("AI_PROVIDER_REQUEST_TIMEOUT_SECONDS", "45"))
    except ValueError:
        configured = 45.0
    timeout = requested if requested is not None else configured
    return max(5.0, min(timeout, 180.0))


def _usage_counts(provider_id: str, payload: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
    if provider_id == "gemini":
        usage = payload.get("usageMetadata") or {}
        prompt = usage.get("promptTokenCount")
        completion = usage.get("candidatesTokenCount")
        total = usage.get("totalTokenCount")
    else:
        usage = payload.get("usage") or {}
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        total = usage.get("total_tokens")
    return prompt, completion, total


def _estimate_cost(provider_id: str, model_id: str, prompt: int | None, completion: int | None) -> float | None:
    cache = _MODEL_CACHE.get(provider_id)
    if provider_id != "openrouter" or not cache:
        return None
    model = next((item for item in cache[1] if item["id"] == model_id), None)
    pricing = (model or {}).get("pricing")
    if not pricing or prompt is None or completion is None:
        return None
    return prompt * pricing["prompt"] + completion * pricing["completion"]


def _record_usage(
    provider_id: str,
    model_id: str,
    *,
    outcome: str,
    duration_ms: int,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    status_code: int | None = None,
    error_code: str = "",
    error_message: str = "",
    source: str = "application",
) -> None:
    cost = _estimate_cost(provider_id, model_id, prompt_tokens, completion_tokens)
    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO ai_usage_events
                (created_at, provider_id, model, outcome, status_code, prompt_tokens,
                 completion_tokens, total_tokens, estimated_cost_usd, duration_ms,
                 error_code, error_message, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now(),
                    provider_id,
                    model_id,
                    outcome,
                    status_code,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    cost,
                    duration_ms,
                    error_code[:120],
                    error_message[:300],
                    source,
                ),
            )
    except Exception:
        logger.exception("Could not persist AI usage event for provider %s", provider_id)


def _provider_candidates(require_vision: bool) -> list[dict[str, Any]]:
    all_ready: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    provider_ids = _provider_ids()
    for provider_index, provider_id in enumerate(provider_ids):
        connector = _connector(provider_id)
        definition = _provider_definition(provider_id, connector)
        config, api_key, key_source = _provider_config(provider_id, connector)
        if not config.get("enabled", False) or not api_key:
            continue
        model_id = str(config.get("vision_model" if require_vision else "model", "")).strip()
        if not model_id:
            continue
        entry = {
            "id": provider_id,
            "name": definition["name"],
            "config": config,
            "api_key": api_key,
            "key_source": key_source,
            "model": model_id,
            "priority": int(config.get("priority", 99)),
            "provider_index": provider_index,
        }
        all_ready.append(entry)
        if _PROVIDER_COOLDOWN_UNTIL.get(provider_id, 0) <= time.monotonic():
            candidates.append(entry)
    chosen = candidates if candidates else all_ready
    return sorted(chosen, key=lambda item: (item["priority"], item["provider_index"]))


def available_provider_configs(require_vision: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "model": item["model"],
            "priority": item["priority"],
        }
        for item in _provider_candidates(require_vision)
    ]


def _provider_payload(
    provider_id: str,
    model_id: str,
    prompt: str,
    system_prompt: str,
    temperature: float,
    images: list[tuple[str, str]] | None = None,
    test: bool = False,
) -> tuple[str, dict[str, Any]]:
    definition = _provider_definition(provider_id)
    if definition["kind"] == "gemini":
        parts: list[dict[str, Any]] = [{"text": prompt}]
        for mime, encoded in images or []:
            parts.append({"inlineData": {"mimeType": mime, "data": encoded}})
        body: dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        if temperature is not None:
            body["generationConfig"] = {"temperature": temperature}
        url = f"{definition['base_url']}/models/{quote(model_id, safe='-_.:')}:generateContent"
        return url, body

    user_content: Any = prompt
    if images:
        user_content = [{"type": "text", "text": prompt}]
        for mime, encoded in images:
            user_content.append(
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}", "detail": "low"}}
            )
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})
    body = {"model": model_id, "messages": messages}
    if temperature is not None:
        body["temperature"] = temperature
    if provider_id == "cerebras":
        body["max_completion_tokens"] = 16 if test else _cerebras_output_limit()
    elif test:
        body["max_tokens"] = 16
    return f"{definition['base_url']}/chat/completions", body


def _cerebras_output_limit() -> int:
    try:
        return max(1, min(int(os.getenv("AI_CEREBRAS_MAX_COMPLETION_TOKENS", "4096")), 32768))
    except ValueError:
        return 4096


def _response_text(provider_id: str, payload: dict[str, Any]) -> str:
    if provider_id == "gemini":
        candidates = payload.get("candidates") or []
        if not candidates:
            raise ProviderRequestError(provider_id, "Gemini returned no candidate response.")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
    choices = payload.get("choices") or []
    if not choices:
        raise ProviderRequestError(provider_id, f"{_provider_definition(provider_id)['name']} returned no completion.")
    content = (choices[0].get("message") or {}).get("content", "")
    if isinstance(content, list):
        return "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
    return str(content)


async def _call_provider(
    candidate: dict[str, Any],
    prompt: str,
    *,
    system_prompt: str = "",
    temperature: float = 0.7,
    timeout_sec: float | None = None,
    images: list[tuple[str, str]] | None = None,
    source: str = "application",
) -> str:
    provider_id = candidate["id"]
    model_id = candidate["model"]
    if provider_id != "omniroute":
        available = await list_provider_models(provider_id)
        model_data = next((item for item in available if item["id"] == model_id), None)
        if not model_data:
            raise ProviderRequestError(
                provider_id,
                f"Selected model '{model_id}' is not currently listed for {candidate['name']}. Refresh models and select an available model.",
            )
        if images and model_data.get("supports_vision") is False:
            raise ProviderRequestError(
                provider_id,
                f"Selected model '{model_id}' does not advertise image input support.",
            )

    definition = _provider_definition(provider_id)
    url, body = _provider_payload(
        provider_id,
        model_id,
        prompt,
        system_prompt,
        temperature,
        images,
        source == "connection_test",
    )
    headers = (
        {"x-goog-api-key": candidate["api_key"]}
        if definition["kind"] == "gemini"
        else {"Authorization": f"Bearer {candidate['api_key']}"}
    )
    start = time.monotonic()
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(_timeout_setting(timeout_sec), connect=10.0)
        ) as client:
            response = await client.post(url, headers=headers, json=body)
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        error = _wrap_transport_error(provider_id, exc)
        _record_usage(
            provider_id, model_id, outcome="error", duration_ms=int((time.monotonic() - start) * 1000),
            error_code=type(exc).__name__, error_message=str(error), source=source,
        )
        raise error from exc
    duration_ms = int((time.monotonic() - start) * 1000)
    if response.is_error:
        error = _safe_provider_error(provider_id, response, candidate["api_key"])
        _record_usage(
            provider_id, model_id, outcome="error", duration_ms=duration_ms,
            status_code=response.status_code, error_code=error.error_code,
            error_message=str(error), source=source,
        )
        raise error
    try:
        payload = response.json()
    except (ValueError, TypeError, KeyError) as exc:
        error = ProviderRequestError(provider_id, f"{candidate['name']} returned an unreadable response.")
        _record_usage(
            provider_id, model_id, outcome="error", duration_ms=duration_ms,
            status_code=response.status_code, error_code=type(exc).__name__,
            error_message=str(error), source=source,
        )
        raise error from exc

    try:
        text = _response_text(provider_id, payload)
    except ProviderRequestError as error:
        prompt_tokens, completion_tokens, total_tokens = _usage_counts(provider_id, payload)
        _record_usage(
            provider_id, model_id, outcome="error", duration_ms=duration_ms,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            total_tokens=total_tokens, status_code=response.status_code,
            error_code="empty_response", error_message=str(error), source=source,
        )
        raise

    prompt_tokens, completion_tokens, total_tokens = _usage_counts(provider_id, payload)
    _record_usage(
        provider_id, model_id, outcome="success", duration_ms=duration_ms,
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, total_tokens=total_tokens,
        status_code=response.status_code, source=source,
    )
    _PROVIDER_COOLDOWN_UNTIL.pop(provider_id, None)
    return text


def _compact_for_tpm(prompt: str, system_prompt: str) -> tuple[str, str]:
    c_sys = system_prompt[:1100] + ("\n...[truncated]" if len(system_prompt) > 1100 else "")
    if len(prompt) > 3400:
        c_prompt = prompt[:2100] + "\n...[trimmed for token limit]...\n" + prompt[-1200:]
    else:
        c_prompt = prompt
    return c_prompt, c_sys


async def _generate(
    prompt: str,
    *,
    system_prompt: str = "",
    temperature: float = 0.7,
    timeout_sec: float | None = None,
    images: list[tuple[str, str]] | None = None,
) -> str:
    candidates = _provider_candidates(require_vision=bool(images))
    if not candidates:
        task = "vision-capable " if images else ""
        raise RuntimeError(
            f"No enabled, configured {task}AI provider is available. Add a provider API key, enable it, "
            "select a current model, and set a vision model for image requests."
        )
    failures: list[str] = []
    cur_prompt = prompt
    cur_sys = system_prompt
    for candidate in candidates:
        models_to_try = [candidate["model"]]
        if candidate["id"] == "gemini":
            for fb in GEMINI_FALLBACK_MODELS:
                if fb not in models_to_try:
                    models_to_try.append(fb)
        # Allow a second quick pass over Gemini models when ALL hit temporary HTTP 503/429 spikes
        rounds = 2 if candidate["id"] == "gemini" else 1
        for round_idx in range(rounds):
            saw_transient = False
            for idx_m, model_id in enumerate(models_to_try):
                cur_candidate = {**candidate, "model": model_id} if model_id != candidate["model"] else candidate
                try:
                    return await _call_provider(
                        cur_candidate,
                        cur_prompt,
                        system_prompt=cur_sys,
                        temperature=temperature,
                        timeout_sec=timeout_sec,
                        images=images,
                    )
                except ProviderRequestError as exc:
                    failures.append(f"{candidate['name']} ({model_id}): {exc}")
                    if exc.status_code in (429, 500, 502, 503, 504):
                        saw_transient = True
                    if exc.status_code == 413 or "tokens per minute" in str(exc).lower() or "request too large" in str(exc).lower():
                        comp_p, comp_s = _compact_for_tpm(cur_prompt, cur_sys)
                        if comp_p != cur_prompt or comp_s != cur_sys:
                            cur_prompt, cur_sys = comp_p, comp_s
                            try:
                                return await _call_provider(
                                    cur_candidate,
                                    cur_prompt,
                                    system_prompt=cur_sys,
                                    temperature=temperature,
                                    timeout_sec=timeout_sec,
                                    images=images,
                                )
                            except ProviderRequestError as exc2:
                                failures.append(f"{candidate['name']} ({model_id} compacted): {exc2}")
                    # Allow Gemini model fallback on 404 (deprecated) or transient 429/500/502/503/504
                    can_try_next_model = (
                        candidate["id"] == "gemini"
                        and idx_m + 1 < len(models_to_try)
                        and (exc.retryable or exc.status_code == 404)
                    )
                    if can_try_next_model:
                        if exc.status_code != 404:
                            import asyncio as _asyncio
                            await _asyncio.sleep(1.5 if round_idx == 0 else 3.0)
                        continue
                    if not exc.retryable:
                        raise
                    break
            if round_idx + 1 < rounds and saw_transient:
                import asyncio as _asyncio
                await _asyncio.sleep(4.0)
                continue
            break
    raise RuntimeError("All configured AI providers are unavailable. " + " | ".join(failures))


async def generate_text(
    prompt: str,
    *,
    system_prompt: str = "",
    temperature: float = 0.7,
    timeout_sec: float | None = None,
) -> str:
    return await _generate(
        prompt, system_prompt=system_prompt, temperature=temperature, timeout_sec=timeout_sec
    )


async def generate_vision(
    prompt: str,
    images: list[tuple[str, str]],
    *,
    system_prompt: str = "",
    timeout_sec: float | None = None,
) -> str:
    return await _generate(
        prompt,
        system_prompt=system_prompt,
        temperature=0.2,
        timeout_sec=timeout_sec,
        images=images,
    )


async def test_provider(provider_id: str) -> dict[str, Any]:
    definition = _provider_definition(provider_id)
    config, api_key, _ = _provider_config(provider_id)
    if not api_key:
        raise ValueError(f"Add an API key for {definition['name']} first.")
    models = await list_provider_models(provider_id, refresh=True)
    model_id = str(config.get("model", "")).strip()
    if not model_id:
        raise ValueError(f"Select and save a model for {definition['name']} before testing.")
    if model_id not in {item["id"] for item in models}:
        raise ValueError(f"Selected model '{model_id}' is not currently available to this API key.")
    candidate = {
        "id": provider_id,
        "name": definition["name"],
        "api_key": api_key,
        "model": model_id,
    }
    text = await _call_provider(
        candidate,
        "Reply with OK only.",
        temperature=0,
        timeout_sec=20,
        source="connection_test",
    )
    connector = _connector(provider_id)
    if connector:
        save_connector_credentials(
            definition["connector_id"],
            status="connected",
            last_error="",
            last_tested_at=utc_now(),
        )
        _CONNECTOR_CACHE.pop(provider_id, None)
    return {"ok": True, "provider": provider_id, "model": model_id, "response": text[:80]}


def update_provider(
    provider_id: str,
    *,
    enabled: bool,
    priority: int,
    model: str,
    vision_model: str,
    api_key: str | None = None,
) -> dict[str, Any]:
    definition = _provider_definition(provider_id)
    max_priority = max(len(PROVIDERS), len(_provider_ids()))
    if priority < 1 or priority > max_priority:
        raise ValueError(f"Priority must be between 1 and {max_priority}.")
    connector_id = definition["connector_id"]
    connector = _connector(provider_id)
    if not connector:
        raise RuntimeError(f"Provider connector storage '{connector_id}' is not initialized.")
    env_key = os.getenv(definition["key_env"], "").strip()
    secret_updates: dict[str, str] = {}
    if api_key is not None and api_key.strip():
        if len(api_key.strip()) > 4096:
            raise ValueError("API key is too long.")
        secret_updates["api_key"] = api_key.strip()
    if provider_id in PROVIDERS:
        config_updates = {
            "enabled": bool(enabled),
            "priority": priority,
            "model": model.strip(),
            "vision_model": vision_model.strip(),
        }
    else:
        config_updates = {
            "ai_gateway_enabled": bool(enabled),
            "ai_gateway_priority": priority,
            "text_model": model.strip(),
            "vision_model": vision_model.strip(),
        }
    configured_key = (api_key.strip() if api_key and api_key.strip() else "") or str((connector.get("_secrets") or {}).get("api_key", "")).strip() or env_key
    save_connector_credentials(
        connector_id,
        config_updates=config_updates,
        secret_updates=secret_updates,
        status="configured" if configured_key else "disconnected",
        last_error="",
    )
    invalidate_provider_cache(provider_id)
    return next(item for item in get_provider_settings()["providers"] if item["id"] == provider_id)


def _usage_for_provider(provider_id: str) -> dict[str, Any]:
    today = datetime.now(timezone.utc).date().isoformat()
    with get_conn() as conn:
        today_row = conn.execute(
            """
            SELECT COUNT(*) AS requests, COALESCE(SUM(total_tokens), 0) AS tokens,
                   SUM(estimated_cost_usd) AS cost
            FROM ai_usage_events WHERE provider_id = ? AND substr(created_at, 1, 10) = ?
            """,
            (provider_id, today),
        ).fetchone()
        latest = conn.execute(
            """
            SELECT outcome, status_code, error_message, created_at
            FROM ai_usage_events WHERE provider_id = ? ORDER BY id DESC LIMIT 1
            """,
            (provider_id,),
        ).fetchone()
    return {
        "requests_today": int(today_row["requests"] or 0),
        "tokens_today": int(today_row["tokens"] or 0),
        "estimated_cost_today_usd": today_row["cost"],
        "last_request": dict(latest) if latest else None,
    }


def get_provider_settings() -> dict[str, Any]:
    providers = []
    provider_ids = _provider_ids()
    for provider_index, provider_id in enumerate(provider_ids):
        connector = _connector(provider_id)
        definition = _provider_definition(provider_id, connector)
        config, api_key, key_source = _provider_config(provider_id, connector)
        cooldown = max(0, int(_PROVIDER_COOLDOWN_UNTIL.get(provider_id, 0) - time.monotonic()))
        usage = _usage_for_provider(provider_id)
        providers.append(
            {
                "id": provider_id,
                "name": definition["name"],
                "enabled": bool(config.get("enabled", False)),
                "priority": int(config.get("priority", provider_index + 1)),
                "model": str(config.get("model", "")),
                "vision_model": str(config.get("vision_model", "")),
                "configured": bool(api_key),
                "key_source": key_source,
                "last_tested_at": (connector or {}).get("last_tested_at"),
                "last_error": (connector or {}).get("last_error", ""),
                "cooldown_seconds": cooldown,
                "usage": usage,
            }
        )
    provider_order = {provider_id: index for index, provider_id in enumerate(provider_ids)}
    providers.sort(key=lambda item: (item["priority"], provider_order[item["id"]]))
    return {"providers": providers}


def get_usage_history(days: int = 7) -> dict[str, Any]:
    days = max(1, min(days, 90))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT provider_id, model, outcome, status_code, prompt_tokens, completion_tokens,
                   total_tokens, estimated_cost_usd, duration_ms, error_code, error_message,
                   source, created_at
            FROM ai_usage_events WHERE created_at >= ? ORDER BY id DESC LIMIT 200
            """,
            (cutoff,),
        ).fetchall()
    return {"days": days, "events": [dict(row) for row in rows]}
