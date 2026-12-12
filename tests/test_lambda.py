"""Unit tests for the zero-dependency AWS Lambda bridge and OAuth Function URL proxy."""

from __future__ import annotations

import base64
import json
import os
import ssl
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests.conftest_ha_stubs import ROOT_DIR  # noqa: F401
import aws_lambda.lambda_function as lf


class TestLambdaFunction(unittest.TestCase):
    def setUp(self) -> None:
        self._env_backup = dict(os.environ)
        lf._SSL_CONTEXT_CACHE.clear()
        os.environ["HA_BASE_URL"] = "https://ha.example.com"
        os.environ["OAUTH_PROXY_ENABLED"] = "true"
        os.environ["OAUTH_PROXY_CLIENT_SECRET"] = "proxy-secret-123"
        os.environ["OAUTH_ALLOWED_CLIENT_IDS"] = "https://layla.amazon.com/,https://pitangui.amazon.com/"

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._env_backup)
        lf._SSL_CONTEXT_CACHE.clear()

    def test_smart_home_routing_and_token_precedence(self) -> None:
        captured: dict = {}

        def fake_http(url: str, method: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
            captured["url"] = url
            captured["headers"] = headers
            captured["body"] = json.loads(body.decode("utf-8"))
            return 200, json.dumps({"event": {"header": {"name": "Discover.Response"}}}).encode("utf-8")

        event = {
            "directive": {
                "header": {"namespace": "Alexa.Discovery", "name": "Discover"},
                "payload": {"scope": {"type": "BearerToken", "token": "alexa-oauth-token"}},
            }
        }
        with patch.object(lf, "_http_request", side_effect=fake_http):
            res = lf.lambda_handler(event)

        self.assertEqual(captured["url"], "https://ha.example.com/api/alexa_bridge/smart_home")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer alexa-oauth-token")
        self.assertEqual(res["event"]["header"]["name"], "Discover.Response")

    def test_custom_skill_missing_token_returns_link_account(self) -> None:
        os.environ.pop("HA_LONG_LIVED_TOKEN", None)
        event = {
            "version": "1.0",
            "session": {"user": {}},
            "request": {"type": "IntentRequest", "locale": "de-DE"},
        }
        res = lf.lambda_handler(event)
        self.assertEqual(res["response"]["card"]["type"], "LinkAccount")

    def test_oauth_proxy_basic_auth_and_secret_stripping(self) -> None:
        captured: dict = {}

        def fake_http(url: str, method: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
            captured["url"] = url
            captured["body"] = body.decode("utf-8")
            return 200, json.dumps({"access_token": "ha-at", "token_type": "Bearer"}).encode("utf-8")

        basic_creds = base64.b64encode(b"https%3A%2F%2Flayla.amazon.com%2F:proxy-secret-123").decode("ascii")
        http_event = {
            "rawPath": "/oauth/token",
            "requestContext": {"http": {"method": "POST", "path": "/oauth/token"}},
            "headers": {"Authorization": f"Basic {basic_creds}", "content-type": "application/x-www-form-urlencoded"},
            "body": "grant_type=authorization_code&code=abc123",
            "isBase64Encoded": False,
        }
        with patch.object(lf, "_http_request", side_effect=fake_http):
            res = lf.lambda_handler(http_event)

        self.assertEqual(res["statusCode"], 200)
        self.assertEqual(captured["url"], "https://ha.example.com/auth/token")
        self.assertIn("grant_type=authorization_code", captured["body"])
        self.assertIn("client_id=https%3A%2F%2Flayla.amazon.com%2F", captured["body"])
        self.assertNotIn("client_secret", captured["body"])

        # Wrong secret returns 401
        bad_creds = base64.b64encode(b"https://layla.amazon.com/:wrong").decode("ascii")
        bad_event = {**http_event, "headers": {"Authorization": f"Basic {bad_creds}"}}
        bad_res = lf.lambda_handler(bad_event)
        self.assertEqual(bad_res["statusCode"], 401)

        # Disabled proxy returns 403
        os.environ["OAUTH_PROXY_ENABLED"] = "false"
        disabled_res = lf.lambda_handler(http_event)
        self.assertEqual(disabled_res["statusCode"], 403)

    def test_mtls_ssl_context_loads_base64_cert_and_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cert_path = os.path.join(tmpdir, "c.crt")
            key_path = os.path.join(tmpdir, "c.key")
            subprocess.run(
                [
                    "openssl",
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-keyout",
                    key_path,
                    "-out",
                    cert_path,
                    "-days",
                    "1",
                    "-subj",
                    "/CN=lambda-test",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            with open(cert_path, "rb") as fc, open(key_path, "rb") as fk:
                os.environ["MTLS_CLIENT_CERT_B64"] = base64.b64encode(fc.read()).decode("ascii")
                os.environ["MTLS_CLIENT_KEY_B64"] = base64.b64encode(fk.read()).decode("ascii")

            ctx = lf._build_ssl_context()
            self.assertIsInstance(ctx, ssl.SSLContext)
            self.assertEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_log_redaction(self) -> None:
        redacted = lf._redact_for_log({"token": "secret1", "nested": {"accessToken": "secret2", "safe": "ok"}})
        self.assertEqual(redacted["token"], "***")
        self.assertEqual(redacted["nested"]["accessToken"], "***")
        self.assertEqual(redacted["nested"]["safe"], "ok")


if __name__ == "__main__":
    unittest.main()
