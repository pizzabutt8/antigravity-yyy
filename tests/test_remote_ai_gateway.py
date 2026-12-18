import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import backend.db as db
from backend.services.ai_gateway import (
    PROVIDERS,
    ProviderRequestError,
    _catalog_model,
    _fetch_models,
    _generate,
    _provider_payload,
    _record_usage,
    _safe_provider_error,
    _wrap_transport_error,
    get_provider_settings,
    get_usage_history,
    list_provider_models,
    _CONNECTOR_CACHE,
    _MODEL_CACHE,
    _PROVIDER_COOLDOWN_UNTIL,
    _call_provider,
    _provider_candidates,
)
from backend.services.connectors import add_custom_connector, get_connector_with_secrets
from backend.services.google_drive import _metadata_to_asset, create_upload_session, upload_session_status
from backend.services.llm_router import _pick_ai_connector


class MultiProviderAIGatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _CONNECTOR_CACHE.clear()
        _MODEL_CACHE.clear()
        _PROVIDER_COOLDOWN_UNTIL.clear()

    def test_database_seeds_all_providers_disabled_until_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(db, "DB_PATH", Path(tmp) / "studio.sqlite"), patch.dict(
                os.environ, {}, clear=True
            ):
                db.init_db()
                settings = get_provider_settings()

        providers = {item["id"]: item for item in settings["providers"]}
        self.assertEqual(set(providers), set(PROVIDERS))
        self.assertTrue(all(not item["enabled"] and not item["configured"] for item in providers.values()))

    def test_legacy_groq_connector_is_migrated_to_gateway_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(db, "DB_PATH", Path(tmp) / "studio.sqlite"), patch.dict(
                os.environ, {}, clear=True
            ), patch("backend.services.connectors.log_activity"):
                db.init_db()
                add_custom_connector(
                    name="Groq",
                    category="ai",
                    kind="openai_compatible",
                    description="Existing Groq connection",
                    config={
                        "base_url": "https://api.groq.com/openai/v1/",
                        "text_model": "legacy-current-model",
                    },
                    secrets={"api_key": "test-key-not-for-logging"},
                )

                settings = get_provider_settings()
                groq = next(item for item in settings["providers"] if item["id"] == "groq")
                migrated = get_connector_with_secrets("ai_provider_groq")

        self.assertTrue(groq["configured"])
        self.assertTrue(groq["enabled"])
        self.assertEqual(groq["model"], "legacy-current-model")
        self.assertEqual(migrated["_secrets"]["api_key"], "test-key-not-for-logging")

    def test_openai_compatible_connector_is_available_to_the_gateway(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(db, "DB_PATH", Path(tmp) / "studio.sqlite"), patch.dict(
                os.environ, {}, clear=True
            ), patch("backend.services.connectors.log_activity"):
                db.init_db()
                connector = add_custom_connector(
                    name="OmniRoute",
                    category="ai",
                    kind="openai_compatible",
                    description="Hosted OpenAI-compatible gateway",
                    config={
                        "base_url": "https://gateway.example/v1",
                        "text_model": "provider/current-model",
                    },
                    secrets={"api_key": "test-key-not-for-logging"},
                )

                candidates = _provider_candidates(require_vision=False)
                settings = get_provider_settings()
                picked = _pick_ai_connector()
                request_url, _ = _provider_payload(
                    connector["id"], "provider/current-model", "hello", "", 0.2
                )

        candidate = next(item for item in candidates if item["id"] == connector["id"])
        provider = next(item for item in settings["providers"] if item["id"] == connector["id"])
        self.assertEqual(picked["id"], connector["id"])
        self.assertEqual(candidate["model"], "provider/current-model")
        self.assertEqual(request_url, "https://gateway.example/v1/chat/completions")
        self.assertTrue(provider["enabled"])
        self.assertTrue(provider["configured"])
        self.assertNotIn("test-key-not-for-logging", json.dumps(settings))

    async def test_openai_compatible_response_is_parsed_after_http_response(self):
        response = httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
            },
            request=httpx.Request("POST", "https://provider.test/v1/chat/completions"),
        )

        class StubClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def post(self, url, headers, json):
                self.url = url
                return response

        with patch(
            "backend.services.ai_gateway.list_provider_models",
            return_value=[{"id": "current-model", "supports_vision": None}],
        ), patch(
            "backend.services.ai_gateway.httpx.AsyncClient", return_value=StubClient()
        ), patch("backend.services.ai_gateway._record_usage"):
            result = await _call_provider(
                {
                    "id": "groq",
                    "name": "Groq",
                    "model": "current-model",
                    "api_key": "test-key",
                },
                "prompt",
            )

        self.assertEqual(result, "OK")

    def test_openrouter_catalog_only_returns_zero_priced_free_text_models(self):
        free_vision_model = {
            "id": "sample/model:free",
            "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
            "pricing": {"prompt": "0", "completion": "0"},
        }
        paid_model = {
            **free_vision_model,
            "id": "sample/paid",
            "pricing": {"prompt": "0.000001", "completion": "0.000002"},
        }
        legacy_free_price = {**free_vision_model, "id": "sample/not-marked-free"}

        model = _catalog_model("openrouter", free_vision_model)

        self.assertEqual(model["id"], "sample/model:free")
        self.assertTrue(model["supports_vision"])
        self.assertIsNone(_catalog_model("openrouter", paid_model))
        self.assertIsNone(_catalog_model("openrouter", legacy_free_price))

    async def test_provider_catalogs_are_loaded_from_each_official_endpoint(self):
        async def fetch(provider_id):
            if provider_id == "gemini":
                payload = {"models": [{"name": "models/gemini-current", "supportedGenerationMethods": ["generateContent"]}]}
            elif provider_id == "openrouter":
                payload = {
                    "data": [{
                        "id": "sample/model:free",
                        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                        "pricing": {"prompt": "0", "completion": "0"},
                    }]
                }
            else:
                payload = {"data": [{"id": f"{provider_id}-current"}]}
            response = httpx.Response(
                200,
                json=payload,
                request=httpx.Request("GET", "https://provider.test/models"),
            )

            class StubClient:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_args):
                    return None

                async def get(self, url, headers):
                    self.url = url
                    self.headers = headers
                    return response

            with patch("backend.services.ai_gateway.httpx.AsyncClient", return_value=StubClient()):
                models = await _fetch_models(provider_id, "server-key")
            return models

        catalogs = {}
        for provider_id in PROVIDERS:
            catalogs[provider_id] = await fetch(provider_id)

        self.assertEqual(catalogs["gemini"][0]["id"], "gemini-current")
        for provider_id in ("groq", "cerebras"):
            self.assertEqual(catalogs[provider_id][0]["id"], f"{provider_id}-current")
        self.assertEqual(catalogs["openrouter"][0]["id"], "sample/model:free")

    def test_native_and_openai_compatible_request_shapes(self):
        gemini_url, gemini_body = _provider_payload("gemini", "live-model", "hello", "system", 0.2)
        groq_url, groq_body = _provider_payload("groq", "live-model", "hello", "system", 0.2)
        cerebras_url, _ = _provider_payload("cerebras", "live-model", "hello", "", 0.2)
        openrouter_url, _ = _provider_payload("openrouter", "provider/model:free", "hello", "", 0.2)

        self.assertTrue(gemini_url.endswith("/models/live-model:generateContent"))
        self.assertEqual(gemini_body["systemInstruction"]["parts"][0]["text"], "system")
        self.assertTrue(groq_url.endswith("/chat/completions"))
        self.assertEqual(groq_body["messages"][0]["role"], "system")
        self.assertTrue(cerebras_url.startswith(PROVIDERS["cerebras"]["base_url"]))
        self.assertTrue(openrouter_url.startswith(PROVIDERS["openrouter"]["base_url"]))

    def test_auth_errors_stop_fallback_and_never_echo_api_key(self):
        secret = "private-provider-key"
        response = httpx.Response(
            401,
            json={"error": {"message": f"Invalid key {secret}"}},
            request=httpx.Request("GET", "https://provider.test/models"),
        )

        error = _safe_provider_error("gemini", response, secret)

        self.assertFalse(error.retryable)
        self.assertNotIn(secret, str(error))

    def test_rate_limit_uses_retry_after_and_is_retryable(self):
        response = httpx.Response(
            429,
            headers={"Retry-After": "3"},
            json={"error": {"message": "Rate limit exceeded"}},
            request=httpx.Request("POST", "https://provider.test/generate"),
        )

        error = _safe_provider_error("groq", response)

        self.assertTrue(error.retryable)
        self.assertEqual(error.retry_after, 3.0)

    def test_invalid_request_is_not_retryable(self):
        response = httpx.Response(
            400,
            json={"error": {"message": "Unsupported request format"}},
            request=httpx.Request("POST", "https://provider.test/generate"),
        )

        self.assertFalse(_safe_provider_error("groq", response).retryable)

    def test_timeout_is_classified_as_retryable(self):
        error = _wrap_transport_error("gemini", httpx.ReadTimeout("provider timed out"))

        self.assertTrue(error.retryable)
        self.assertIn("ReadTimeout", str(error))

    async def test_missing_api_key_fails_without_calling_provider(self):
        with patch(
            "backend.services.ai_gateway._provider_config", return_value=({}, "", "")
        ), patch("backend.services.ai_gateway._fetch_models") as fetch:
            with self.assertRaisesRegex(ValueError, "Add an API key"):
                await list_provider_models("gemini")

        fetch.assert_not_called()

    async def test_transient_primary_failure_falls_back_in_priority_order(self):
        candidates = [
            {"id": "gemini", "name": "Google Gemini"},
            {"id": "groq", "name": "Groq"},
        ]
        called = []

        async def fake_call(candidate, *_args, **_kwargs):
            called.append(candidate["id"])
            if candidate["id"] == "gemini":
                raise ProviderRequestError("gemini", "temporarily unavailable", retryable=True)
            return '{"ok": true}'

        with patch("backend.services.ai_gateway._provider_candidates", return_value=candidates), patch(
            "backend.services.ai_gateway._call_provider", side_effect=fake_call
        ):
            result = await _generate("prompt")

        self.assertEqual(result, '{"ok": true}')
        self.assertEqual(called, ["gemini", "groq"])

    async def test_auth_failure_does_not_try_later_provider(self):
        candidates = [
            {"id": "gemini", "name": "Google Gemini"},
            {"id": "groq", "name": "Groq"},
        ]
        called = []

        async def fake_call(candidate, *_args, **_kwargs):
            called.append(candidate["id"])
            raise ProviderRequestError("gemini", "invalid key", retryable=False, status_code=401)

        with patch("backend.services.ai_gateway._provider_candidates", return_value=candidates), patch(
            "backend.services.ai_gateway._call_provider", side_effect=fake_call
        ):
            with self.assertRaisesRegex(ProviderRequestError, "invalid key"):
                await _generate("prompt")

        self.assertEqual(called, ["gemini"])

    async def test_timeout_is_eligible_for_fallback(self):
        candidates = [
            {"id": "gemini", "name": "Google Gemini"},
            {"id": "cerebras", "name": "Cerebras"},
        ]
        called = []

        async def fake_call(candidate, *_args, **_kwargs):
            called.append(candidate["id"])
            if candidate["id"] == "gemini":
                raise ProviderRequestError("gemini", "request timed out", retryable=True)
            return '{"available": true}'

        with patch("backend.services.ai_gateway._provider_candidates", return_value=candidates), patch(
            "backend.services.ai_gateway._call_provider", side_effect=fake_call
        ):
            result = await _generate("prompt")

        self.assertEqual(result, '{"available": true}')
        self.assertEqual(called, ["gemini", "cerebras"])

    def test_provider_settings_never_return_secret_values(self):
        connector = {
            "config": {"enabled": True, "priority": 1, "model": "dynamic-model", "vision_model": ""},
            "_secrets": {"api_key": "do-not-return-this"},
            "last_error": "",
            "last_tested_at": None,
        }
        with patch.dict(os.environ, {}, clear=True), patch(
            "backend.services.ai_gateway._connector", return_value=connector
        ), patch(
            "backend.services.ai_gateway._usage_for_provider",
            return_value={
                "requests_today": 0,
                "tokens_today": 0,
                "estimated_cost_today_usd": None,
                "last_request": None,
            },
        ):
            settings = get_provider_settings()

        encoded = json.dumps(settings)
        self.assertNotIn("do-not-return-this", encoded)
        self.assertTrue(settings["providers"][0]["configured"])
        self.assertEqual(settings["providers"][0]["model"], "dynamic-model")

    def test_usage_history_persists_provider_and_model_without_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(db, "DB_PATH", Path(tmp) / "studio.sqlite"):
                db.init_db()
                _record_usage(
                    "gemini",
                    "dynamically-selected-model",
                    outcome="success",
                    duration_ms=120,
                    prompt_tokens=8,
                    completion_tokens=5,
                    total_tokens=13,
                )
                history = get_usage_history()

        self.assertEqual(len(history["events"]), 1)
        event = history["events"][0]
        self.assertEqual(event["provider_id"], "gemini")
        self.assertEqual(event["model"], "dynamically-selected-model")
        self.assertEqual(event["total_tokens"], 13)
        self.assertNotIn("prompt", event)


class GoogleDriveRegressionTests(unittest.TestCase):
    def test_upload_status_rejects_non_google_upload_urls(self):
        with self.assertRaisesRegex(ValueError, "Invalid Google Drive upload session"):
            upload_session_status("https://example.com/upload", 1024)

    def test_duplicate_drive_video_does_not_create_an_upload_session(self):
        existing = {"id": "gp_drive_existing", "title": "clip.mp4"}
        with patch(
            "backend.services.google_drive._video_files",
            return_value=[{"id": "file-id", "name": "clip.mp4", "size": "4096"}],
        ), patch(
            "backend.services.google_drive._metadata_to_asset", return_value=existing
        ), patch("backend.services.google_drive.httpx.Client") as client:
            result = create_upload_session("clip.mp4", 4096, "video/mp4")

        self.assertTrue(result["duplicate"])
        self.assertEqual(result["existing"], existing)
        client.assert_not_called()

    def test_drive_metadata_sync_persists_file_revision_and_size(self):
        metadata = {
            "id": "drive-file-id",
            "name": "gameplay.mp4",
            "size": "4096",
            "mimeType": "video/mp4",
            "createdTime": "2026-01-01T00:00:00Z",
            "modifiedTime": "2026-01-02T00:00:00Z",
            "md5Checksum": "checksum",
        }
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(db, "DB_PATH", Path(tmp) / "studio.sqlite"):
                db.init_db()
                asset = _metadata_to_asset(metadata)

        self.assertEqual(asset["source_type"], "google_drive")
        self.assertEqual(asset["file_size_bytes"], 4096)
        self.assertEqual(asset["drive_md5_checksum"], "checksum")
        self.assertEqual(asset["file_path"], "gdrive:drive-file-id")


if __name__ == "__main__":
    unittest.main()
