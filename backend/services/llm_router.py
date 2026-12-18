"""Application-facing structured text and vision calls through the AI provider gateway."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from backend.services.ai_gateway import (
    available_provider_configs,
    generate_text,
    generate_vision,
)
from backend.services.connectors import get_connector_with_secrets


def _pick_ai_connectors(require_vision: bool = False) -> list[dict[str, Any]]:
    """Compatibility helper used by health checks and the pipeline readiness gate."""
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "status": "connected",
            "config": {"text_model": item["model"], "vision_model": item["model"] if require_vision else ""},
            "_secrets": {},
        }
        for item in available_provider_configs(require_vision=require_vision)
    ]


def _pick_ai_connector(require_vision: bool = False) -> dict[str, Any] | None:
    connectors = _pick_ai_connectors(require_vision=require_vision)
    return connectors[0] if connectors else None


def active_model_summary() -> str:
    """Short status summary shown in the Studio status pill."""
    parts: list[str] = []
    try:
        ai = _pick_ai_connector()
        if ai:
            parts.append(ai["config"]["text_model"])
        else:
            parts.append("AI Provider Required")
    except RuntimeError:
        parts.append("AI Provider Configuration Error")

    elevenlabs = get_connector_with_secrets("elevenlabs")
    if elevenlabs and elevenlabs["status"] == "connected":
        mode = elevenlabs["config"].get("voice_mode", "free_signin")
        parts.append("ElevenLabs API" if mode == "api_key" else "Hindi Voice (Free)")
    youtube = get_connector_with_secrets("youtube")
    if youtube and youtube["status"] in ("connected", "partial"):
        parts.append("YouTube")
    return " · ".join(parts) if parts else "Setup Connectors"


def _extract_json_block(text: str) -> Any:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text, strict=False)
    except (json.JSONDecodeError, TypeError):
        pass
    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start == -1 or end <= start:
            continue
        snippet = text[start : end + 1]
        attempts = (
            snippet,
            re.sub(r",\s*([}\]])", r"\1", snippet),
            re.sub(
                r",\s*([}\]])",
                r"\1",
                re.sub(r'(["\d\]\}]|true|false|null)[ \t]*\r?\n[ \t]*(?=["\{\[])', r"\1,\n", snippet),
            ),
        )
        for candidate in attempts:
            try:
                return json.loads(candidate, strict=False)
            except json.JSONDecodeError:
                continue
    raise ValueError(f"Model did not return valid JSON: {text[:300]}")


async def generate_json(
    prompt: str,
    system_prompt: str = "",
    temperature: float = 0.7,
    timeout_sec: float = 45.0,
) -> Any:
    """Generate structured JSON using the configured provider priority and fallback."""
    text = await generate_text(
        prompt + "\n\nRespond ONLY with valid JSON.",
        system_prompt=system_prompt,
        temperature=temperature,
        timeout_sec=timeout_sec,
    )
    return _extract_json_block(text)


async def analyze_image_with_vision(
    image_paths: list[Path],
    prompt: str,
    labels: list[str] | None = None,
) -> Any:
    """Analyze images using explicitly selected image-capable provider models."""
    encoded: list[tuple[str, str]] = []
    for image_path in image_paths:
        raw = image_path.read_bytes()
        mime = (
            "image/png"
            if image_path.suffix.lower() == ".png"
            else "image/webp"
            if image_path.suffix.lower() == ".webp"
            else "image/jpeg"
        )
        encoded.append((mime, base64.b64encode(raw).decode("ascii")))

    image_prompt = prompt + "\n\nRespond ONLY with valid JSON."
    if labels:
        image_prompt += "\nImage labels: " + "; ".join(
            f"{index}: {label}" for index, label in enumerate(labels) if index < len(encoded)
        )
    text = await generate_vision(image_prompt, encoded, timeout_sec=60.0)
    return _extract_json_block(text)
