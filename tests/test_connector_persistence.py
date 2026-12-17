import json
import os
import sqlite3
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import httpx
from cryptography.fernet import Fernet

from backend.services.connectors import _reencrypt_local_secrets, save_connector_credentials


class ConnectorPersistenceTests(unittest.TestCase):
    def test_migration_encrypts_config_values_as_well_as_secrets(self):
        encryption_key = Fernet.generate_key()
        local_row = {
            "config_json": json.dumps({"webhook_url": "https://example.test/secret"}),
            "secrets_enc": "",
        }

        migrated = _reencrypt_local_secrets(local_row, encryption_key)

        config_json = Fernet(encryption_key).decrypt(migrated["config_json"].encode()).decode()
        self.assertEqual(json.loads(config_json), {"webhook_url": "https://example.test/secret"})

    def test_saves_connector_secrets_encrypted_to_supabase(self):
        encryption_key = Fernet.generate_key()
        connector = {
            "id": "openai",
            "name": "OpenAI",
            "category": "ai_llm_vision",
            "kind": "api_key",
            "description": "OpenAI connector",
            "status": "disconnected",
            "config_json": Fernet(encryption_key).encrypt(b"{}").decode("ascii"),
            "secrets_enc": "",
            "capabilities_json": "[]",
            "is_custom": False,
            "last_tested_at": None,
            "last_error": "",
            "updated_at": "2025-01-01T00:00:00+00:00",
        }
        def supabase_request(method, url, *, params, json, headers, timeout):
            if method == "GET":
                return httpx.Response(200, json=[connector])
            updated_connector = dict(connector)
            updated_connector.update(json)
            return httpx.Response(200, json=[updated_connector])

        with patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://project.supabase.co",
                "SUPABASE_SECRET_KEY": "server-secret",
                "CONNECTOR_ENCRYPTION_KEY": encryption_key.decode("ascii"),
            },
            clear=False,
        ), patch(
            "backend.services.connectors.httpx.request",
            side_effect=supabase_request,
        ) as request:
            result = save_connector_credentials(
                "openai",
                config_updates={"text_model": "gpt-4o-mini"},
                secret_updates={"api_key": "test-provider-key"},
                status="connected",
            )

        patch_call = request.call_args_list[1]
        payload = patch_call.kwargs["json"]
        decrypted = Fernet(encryption_key).decrypt(payload["secrets_enc"].encode()).decode()
        self.assertEqual(json.loads(decrypted), {"api_key": "test-provider-key"})
        self.assertNotIn("test-provider-key", payload["secrets_enc"])
        encrypted_config = Fernet(encryption_key).decrypt(payload["config_json"].encode()).decode()
        self.assertEqual(json.loads(encrypted_config), {"text_model": "gpt-4o-mini"})
        self.assertEqual(result["status"], "connected")
        self.assertEqual(result["config"]["text_model"], "gpt-4o-mini")

    def test_local_sqlite_connector_saves_still_work_without_supabase(self):
        encryption_key = Fernet.generate_key()
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            CREATE TABLE connectors (
                id TEXT PRIMARY KEY, name TEXT, category TEXT, kind TEXT, description TEXT,
                status TEXT, config_json TEXT, secrets_enc TEXT, capabilities_json TEXT,
                is_custom INTEGER, last_tested_at TEXT, last_error TEXT, updated_at TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO connectors VALUES
            ('openai', 'OpenAI', 'ai_llm_vision', 'api_key', 'OpenAI connector',
             'disconnected', '{}', '', '[]', 0, NULL, '', '2025-01-01T00:00:00+00:00')
            """
        )

        @contextmanager
        def fake_get_conn():
            yield connection
            connection.commit()

        with patch.dict(
            os.environ,
            {"CONNECTOR_ENCRYPTION_KEY": encryption_key.decode("ascii")},
            clear=True,
        ), patch("backend.services.connectors.get_conn", fake_get_conn):
            result = save_connector_credentials(
                "openai",
                secret_updates={"api_key": "local-provider-key"},
                status="connected",
            )

        self.assertEqual(result["status"], "connected")
        stored = connection.execute(
            "SELECT secrets_enc FROM connectors WHERE id = 'openai'"
        ).fetchone()["secrets_enc"]
        decrypted = Fernet(encryption_key).decrypt(stored.encode())
        self.assertEqual(json.loads(decrypted), {"api_key": "local-provider-key"})
        connection.close()


if __name__ == "__main__":
    unittest.main()
