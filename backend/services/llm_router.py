"""Unified LLM & Vision AI Router across Localhost API (FreeLLMAPI/LM Studio), OpenAI-compatible, and Ollama."""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from pathlib import Path
from typing import Any

_CONNECTOR_COOLDOWN_UNTIL: dict[str, float] = {}

import httpx

from backend.services.connectors import get_connector_with_secrets, list_connectors


def _pick_ai_connectors(require_vision: bool = False) -> list[dict[str, Any]]:
    """Return ordered list of active AI connectors for clean failover."""
    priority = ["localhost_api", "openai"]
    all_conns = list_connectors()
    for c in all_conns:
        if c["id"] not in priority and c["category"] == "ai_llm_vision" and c["id"] != "ollama":
            priority.append(c["id"])
    priority.append("ollama")

    out: list[dict[str, Any]] = []
    for cid in priority:
        c = get_connector_with_secrets(cid)
        if not c or c["status"] != "connected":
            continue
        if cid == "localhost_api" and c["config"].get("service_type", "llm_openai") != "llm_openai":
            continue
        if cid == "openai" and not (c["_secrets"].get("api_key") or c["_secrets"].get("bearer_token")):
            continue
        if require_vision and cid == "ollama" and not c["config"].get("vision_model"):
            continue
        if require_vision and cid == "localhost_api" and not (c["config"].get("vision_model") or c["config"].get("text_model")):
            continue
        out.append(c)
    return out


def _pick_ai_connector(require_vision: bool = False) -> dict[str, Any] | None:
    """Pick the highest-priority connected AI connector (Localhost API first)."""
    cands = _pick_ai_connectors(require_vision=require_vision)
    return cands[0] if cands else None


def active_model_summary() -> str:
    """Short status summary shown in the top-right Studio status pill."""
    parts = []
    ai = _pick_ai_connector(require_vision=False)
    if ai:
        model = ai["config"].get("text_model") or ai["name"]
        parts.append(model)
    el = get_connector_with_secrets("elevenlabs")
    if el and el["status"] == "connected":
        mode = el["config"].get("voice_mode", "free_signin")
        parts.append("ElevenLabs API" if mode == "api_key" else "Hindi Voice (Free)")
    lh = get_connector_with_secrets("localhost_api")
    if lh and lh["status"] == "connected" and lh["config"].get("service_type") == "tts_localhost":
        parts.append("Localhost TTS")
    yt = get_connector_with_secrets("youtube")
    if yt and yt["status"] in ("connected", "partial"):
        parts.append("YouTube")
    if not parts:
        return "Setup Connectors"
    return " · ".join(parts)


def _extract_json_block(text: str) -> Any:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    for candidate in (text,):
        try:
            return json.loads(candidate, strict=False)
        except Exception:
            pass
    for open_ch, close_ch in [("{", "}"), ("[", "]")]:
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end > start:
            snippet = text[start : end + 1]
            for attempt_txt in (
                snippet,
                re.sub(r",\s*([}\]])", r"\1", snippet),
                re.sub(
                    r",\s*([}\]])",
                    r"\1",
                    re.sub(r'(["\d\]\}]|true|false|null)[ \t]*\r?\n[ \t]*(?=["\{\[])', r"\1,\n", snippet),
                ),
            ):
                try:
                    return json.loads(attempt_txt, strict=False)
                except Exception:
                    continue
    raise ValueError(f"Model did not return valid JSON: {text[:300]}")


async def _call_connector_json(
    conn: dict[str, Any],
    prompt: str,
    system_prompt: str = "",
    temperature: float = 0.7,
    timeout_sec: float = 45.0,
) -> Any:
    cid = conn["id"]
    cfg = conn["config"]
    sec = conn["_secrets"]

    eff_timeout = max(180.0, timeout_sec) if cid == "ollama" else timeout_sec
    async with httpx.AsyncClient(timeout=httpx.Timeout(eff_timeout, connect=5.0)) as client:
        if cid == "ollama":
            base_url = cfg.get("base_url", "http://localhost:11434").rstrip("/")
            model = cfg.get("text_model")
            msgs = []
            if system_prompt:
                msgs.append({"role": "system", "content": system_prompt})
            msgs.append({"role": "user", "content": prompt + "\n\nRespond ONLY with valid JSON."})
            payload: dict[str, Any] = {
                "model": model,
                "messages": msgs,
                "stream": False,
                "format": "json",
                "think": False,
                "options": {"temperature": temperature, "num_predict": 3200},
            }
            r = await client.post(f"{base_url}/api/chat", json=payload, timeout=httpx.Timeout(eff_timeout, connect=5.0))
            if r.status_code == 400 and "think" in r.text:
                payload.pop("think", None)
                r = await client.post(f"{base_url}/api/chat", json=payload, timeout=httpx.Timeout(eff_timeout, connect=5.0))
            if r.status_code != 200:
                raise RuntimeError(f"Ollama error {r.status_code}: {r.text[:300]}")
            text = r.json()["message"]["content"]
            try:
                return _extract_json_block(text)
            except Exception:
                payload["options"] = {"temperature": 0.3, "num_predict": 3200}
                r2 = await client.post(f"{base_url}/api/chat", json=payload, timeout=httpx.Timeout(eff_timeout, connect=5.0))
                if r2.status_code == 200:
                    return _extract_json_block(r2.json()["message"]["content"])
                raise

        # OpenAI-compatible & Localhost API (FreeLLMAPI / LM Studio / OpenAI / OpenRouter)
        base_url = cfg.get("base_url", "http://localhost:5173/v1").rstrip("/")
        model = cfg.get("text_model") or "auto"
        key = sec.get("api_key") or sec.get("bearer_token", "")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": prompt + "\n\nRespond ONLY with valid JSON."})
        body: dict[str, Any] = {
            "model": model,
            "messages": msgs,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
        }
        avail = cfg.get("available_models") or []
        fallback_order = [model]
        if cid == "localhost_api":
            for cand in ("auto/gpt", "auto", "auto/smart", "auto/best-fast", "auto/best-chat"):
                if cand not in fallback_order and (cand in ("auto", "auto/gpt") or cand in avail):
                    fallback_order.append(cand)

        r = None
        last_exc: Exception | None = None
        for idx_try, try_model in enumerate(fallback_order[:4]):
            body["model"] = try_model
            try:
                r = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
                if r.status_code == 400 and "response_format" in body:
                    body.pop("response_format", None)
                    r = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
                if r.status_code == 200:
                    break
                if r.status_code not in (429, 502, 503, 504):
                    break
            except httpx.ConnectError as exc:
                # Port offline — fail out immediately to try next AI connector (e.g. Ollama)
                raise RuntimeError(f"{cid} offline ({exc})") from exc
            except httpx.TimeoutException as exc:
                last_exc = exc
            if idx_try + 1 < min(4, len(fallback_order)):
                await asyncio.sleep(0.4)

        if r is None:
            raise RuntimeError(f"LLM request timed out after failover ({last_exc})")
        if r.status_code != 200:
            raise RuntimeError(f"API error {r.status_code}: {r.text[:300]}")
        text = r.json()["choices"][0]["message"]["content"]
        try:
            return _extract_json_block(text)
        except Exception:
            await asyncio.sleep(0.6)
            r2 = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
            if r2.status_code == 200:
                return _extract_json_block(r2.json()["choices"][0]["message"]["content"])
            raise


async def generate_json(prompt: str, system_prompt: str = "", temperature: float = 0.7, timeout_sec: float = 45.0) -> Any:
    """Generate structured JSON using the active connected LLM with automatic connector failover."""
    cands = _pick_ai_connectors(require_vision=False)
    if not cands:
        raise RuntimeError("No AI LLM connector is connected. Open Connectors to configure your Localhost API or Ollama.")

    now = time.monotonic()
    active_cands = [c for c in cands if _CONNECTOR_COOLDOWN_UNTIL.get(c["id"], 0.0) <= now]
    if not active_cands:
        active_cands = cands

    last_err: Exception | None = None
    for conn in active_cands:
        cid = conn["id"]
        try:
            res = await _call_connector_json(conn, prompt, system_prompt=system_prompt, temperature=temperature, timeout_sec=timeout_sec)
            _CONNECTOR_COOLDOWN_UNTIL.pop(cid, None)
            return res
        except Exception as exc:
            last_err = exc
            err_low = str(exc).lower()
            if "offline" in err_low or "insufficient_quota" in err_low or "401" in err_low:
                _CONNECTOR_COOLDOWN_UNTIL[cid] = time.monotonic() + 30.0
            continue
    raise RuntimeError(f"{type(last_err).__name__}: {last_err}" if last_err else "All connected LLM endpoints failed")


_WORKING_VISION_MODEL: str | None = None
_DISABLED_VISION_MODELS: set[str] = set()
_VISION_FALLBACK_MODELS = [
    "auto/best-vision",
    "auto/vision",
    "auto/pro-vision",
    "auto/multimodal",
    "claude-haiku-4-5",
    "qwen2.5-vl-72b",
    "gpt-4o-mini",
]


async def _call_openai_vision_once(
    client: httpx.AsyncClient,
    base_url: str,
    model: str,
    headers: dict[str, str],
    content: list[dict[str, Any]],
) -> Any:
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }
    r = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
    if r.status_code == 400:
        body.pop("response_format", None)
        r = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
    if r.status_code == 429 and "more than" in r.text.lower():
        await asyncio.sleep(2.5)
        r = await client.post(f"{base_url}/chat/completions", headers=headers, json=body)
    if r.status_code != 200:
        txt = r.text[:240]
        if (
            r.status_code in (422, 502, 503)
            or "no provider key" in txt.lower()
            or "text-only" in txt.lower()
            or "spawn" in txt.lower()
        ):
            _DISABLED_VISION_MODELS.add(model)
        raise RuntimeError(f"Vision API error ({model}) {r.status_code}: {txt}")
    return _extract_json_block(r.json()["choices"][0]["message"]["content"])


async def analyze_image_with_vision(
    image_paths: list[Path],
    prompt: str,
    labels: list[str] | None = None,
) -> Any:
    """Analyze a small batch of images (1-6 images) using Vision AI."""
    global _WORKING_VISION_MODEL
    conn = _pick_ai_connector(require_vision=True)
    if not conn:
        raise RuntimeError("No Vision-capable AI connector available.")

    cid = conn["id"]
    cfg = conn["config"]
    sec = conn["_secrets"]

    encoded: list[tuple[str, str]] = []
    for p in image_paths:
        raw = p.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        ext = p.suffix.lower()
        mime = "image/png" if ext == ".png" else "image/webp" if ext == ".webp" else "image/jpeg"
        encoded.append((mime, b64))

    async with httpx.AsyncClient(timeout=60.0) as client:
        if cid == "ollama":
            base_url = cfg.get("base_url", "http://localhost:11434").rstrip("/")
            model = cfg.get("vision_model")
            r = await client.post(
                f"{base_url}/api/chat",
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt + "\nRespond ONLY in JSON.", "images": [b for _, b in encoded]}],
                    "stream": False,
                    "format": "json",
                },
            )
            if r.status_code != 200:
                raise RuntimeError(f"Ollama vision error {r.status_code}: {r.text[:300]}")
            return _extract_json_block(r.json()["message"]["content"])

        # OpenAI-compatible & Localhost API vision
        base_url = cfg.get("base_url", "http://localhost:5173/v1").rstrip("/")
        configured_model = (cfg.get("vision_model") or "").strip()
        if configured_model.lower() == "auto":
            configured_model = ""
        key = sec.get("api_key") or sec.get("bearer_token", "")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt + "\n\nRespond ONLY with valid JSON."}]
        for idx, (mime, b64) in enumerate(encoded):
            if labels and idx < len(labels):
                content.append({"type": "text", "text": f"Image {idx} ({labels[idx]}):"})
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "low"}})

        avail_set = set(cfg.get("available_models") or [])
        candidates: list[str] = []
        if configured_model:
            candidates.append(configured_model)
        if _WORKING_VISION_MODEL and _WORKING_VISION_MODEL not in candidates and (not avail_set or _WORKING_VISION_MODEL in avail_set):
            candidates.append(_WORKING_VISION_MODEL)
        for m in _VISION_FALLBACK_MODELS:
            if avail_set and m not in avail_set:
                continue
            if m not in candidates and m not in _DISABLED_VISION_MODELS:
                candidates.append(m)
        if not candidates and not avail_set:
            _DISABLED_VISION_MODELS.clear()
            candidates = list(_VISION_FALLBACK_MODELS)
        if not candidates:
            raise RuntimeError("No working Vision model available on configured provider.")

        last_err: Exception | None = None
        for model in candidates:
            try:
                res = await _call_openai_vision_once(client, base_url, model, headers, content)
                _WORKING_VISION_MODEL = model
                return res
            except Exception as exc:
                last_err = exc
                continue
        raise RuntimeError(str(last_err or "All vision models failed"))
