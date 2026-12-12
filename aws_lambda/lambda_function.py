"""Zero-dependency AWS Lambda bridge for Home Assistant (Smart Home v3, Custom Skill, mTLS, OAuth Proxy)."""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import ssl
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

_LOGGER = logging.getLogger(__name__)
if not _LOGGER.handlers:
    logging.basicConfig(level=logging.INFO)

DEFAULT_ALLOWED_CLIENT_IDS = (
    "https://layla.amazon.com/,"
    "https://pitangui.amazon.com/,"
    "https://alexa.amazon.co.jp/"
)

_SSL_CONTEXT_CACHE: dict[tuple[str, ...], ssl.SSLContext] = {}


def _is_truthy(val: str | None) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def _write_secure_temp_file(content_bytes: bytes, filename: str) -> str:
    """Write sensitive PEM bytes to /tmp with 0600 permissions."""
    path = os.path.join(tempfile.gettempdir(), filename)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content_bytes)
    finally:
        os.close(fd)
    return path


def _build_ssl_context() -> ssl.SSLContext:
    """Build (and cache) an SSLContext configured for TLS 1.2+ and optional mTLS client certs."""
    cert_b64 = (os.environ.get("MTLS_CLIENT_CERT_B64") or "").strip()
    key_b64 = (os.environ.get("MTLS_CLIENT_KEY_B64") or "").strip()
    cert_path = (os.environ.get("MTLS_CLIENT_CERT_PATH") or "").strip()
    key_path = (os.environ.get("MTLS_CLIENT_KEY_PATH") or "").strip()
    key_password = os.environ.get("MTLS_KEY_PASSWORD") or None
    ca_b64 = (os.environ.get("CA_CERT_B64") or "").strip()
    ca_path = (os.environ.get("CA_CERT_PATH") or "").strip()
    insecure = (os.environ.get("SSL_INSECURE_SKIP_VERIFY") or "").strip()

    cache_key = (cert_b64, key_b64, cert_path, key_path, ca_b64, ca_path, insecure, key_password or "")
    if cache_key in _SSL_CONTEXT_CACHE:
        return _SSL_CONTEXT_CACHE[cache_key]

    resolved_ca_path = ca_path or None
    if ca_b64:
        resolved_ca_path = _write_secure_temp_file(base64.b64decode(ca_b64), "ha_bridge_ca.crt")

    if _is_truthy(insecure):
        ctx = ssl._create_unverified_context()  # noqa: SLF001
    else:
        ctx = ssl.create_default_context(cafile=resolved_ca_path)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    resolved_cert = cert_path or None
    resolved_key = key_path or None
    if cert_b64 and key_b64:
        resolved_cert = _write_secure_temp_file(base64.b64decode(cert_b64), "ha_bridge_client.crt")
        resolved_key = _write_secure_temp_file(base64.b64decode(key_b64), "ha_bridge_client.key")

    if resolved_cert and resolved_key:
        ctx.load_cert_chain(certfile=resolved_cert, keyfile=resolved_key, password=key_password)

    _SSL_CONTEXT_CACHE[cache_key] = ctx
    return ctx


def _redact_for_log(value: Any) -> Any:
    """Recursively mask sensitive fields before writing debug logs."""
    sensitive_keys = {"token", "access_token", "refresh_token", "accessToken", "client_secret", "authorization", "pin"}
    if isinstance(value, dict):
        return {
            k: ("***" if k in sensitive_keys or "secret" in k.lower() or "token" in k.lower() else _redact_for_log(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_for_log(item) for item in value]
    return value


def _http_request(
    url: str,
    method: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
) -> tuple[int, bytes]:
    """Perform an HTTPS request using the configured SSLContext."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    ctx = _build_ssl_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.getcode(), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def _ha_base_url() -> str:
    base = (os.environ.get("HA_BASE_URL") or "").strip().rstrip("/")
    if not base:
        raise RuntimeError("HA_BASE_URL environment variable is not set")
    return base


def _timeout_seconds() -> float:
    try:
        return max(1.0, float(os.environ.get("REQUEST_TIMEOUT", "8.0")))
    except ValueError:
        return 8.0


def _pick_token(alexa_token: str | None) -> str | None:
    """Select Bearer token: prefer OAuth token unless PREFER_LONG_LIVED_TOKEN is true."""
    fallback = (os.environ.get("HA_LONG_LIVED_TOKEN") or "").strip() or None
    prefer_fallback = _is_truthy(os.environ.get("PREFER_LONG_LIVED_TOKEN"))
    if prefer_fallback and fallback:
        return fallback
    return (alexa_token or "").strip() or fallback


def _smart_home_error(error_type: str, message: str, correlation_token: str | None = None) -> dict[str, Any]:
    header: dict[str, Any] = {
        "namespace": "Alexa",
        "name": "ErrorResponse",
        "messageId": str(uuid.uuid4()),
        "payloadVersion": "3",
    }
    if correlation_token:
        header["correlationToken"] = correlation_token
    return {"event": {"header": header, "payload": {"type": error_type, "message": message}}}


def _custom_skill_link_account(is_de: bool) -> dict[str, Any]:
    text = (
        "Bitte verknüpfe zuerst dein Home Assistant Konto in der Alexa App."
        if is_de
        else "Please link your Home Assistant account in the Alexa app first."
    )
    return {
        "version": "1.0",
        "response": {
            "outputSpeech": {"type": "PlainText", "text": text},
            "card": {"type": "LinkAccount"},
            "shouldEndSession": True,
        },
    }


def _custom_skill_error(is_de: bool, text_de: str, text_en: str) -> dict[str, Any]:
    return {
        "version": "1.0",
        "response": {
            "outputSpeech": {"type": "PlainText", "text": text_de if is_de else text_en},
            "shouldEndSession": True,
        },
    }


def _json_http_response(status_code: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
        },
        "body": json.dumps(payload),
    }


def _handle_oauth_proxy(event: dict[str, Any]) -> dict[str, Any]:
    """Handle Lambda Function URL OAuth2 token proxy requests over mTLS."""
    if not _is_truthy(os.environ.get("OAUTH_PROXY_ENABLED")):
        return _json_http_response(403, {"error": "forbidden", "error_description": "OAuth proxy is disabled"})

    http_info = (event.get("requestContext") or {}).get("http") or {}
    method = str(http_info.get("method") or "").upper()
    path = str(event.get("rawPath") or http_info.get("path") or "")

    if method != "POST":
        return _json_http_response(405, {"error": "invalid_request", "error_description": "Method must be POST"})
    if not path.rstrip("/").endswith("/oauth/token"):
        return _json_http_response(404, {"error": "not_found", "error_description": "Endpoint not found"})

    expected_secret = (os.environ.get("OAUTH_PROXY_CLIENT_SECRET") or "").strip()
    if not expected_secret:
        return _json_http_response(500, {"error": "server_error", "error_description": "Proxy secret not configured"})

    raw_body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body_str = base64.b64decode(raw_body).decode("utf-8", errors="replace")
    else:
        body_str = str(raw_body)

    parsed_qs = urllib.parse.parse_qs(body_str, keep_blank_values=True)
    params: dict[str, str] = {k: v[0] for k, v in parsed_qs.items() if v}

    # Extract Basic Auth credentials if present (RFC 6749 client_secret_basic)
    headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
    auth_header = headers.get("authorization", "")
    if auth_header.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
            basic_id, basic_secret = decoded.split(":", 1)
            params.setdefault("client_id", urllib.parse.unquote_plus(basic_id))
            params.setdefault("client_secret", urllib.parse.unquote_plus(basic_secret))
        except Exception:  # noqa: BLE001
            return _json_http_response(401, {"error": "invalid_client"})

    provided_secret = params.get("client_secret", "")
    if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
        return _json_http_response(401, {"error": "invalid_client"})

    allowed_ids_raw = os.environ.get("OAUTH_ALLOWED_CLIENT_IDS", DEFAULT_ALLOWED_CLIENT_IDS)
    allowed_ids = {item.strip() for item in allowed_ids_raw.split(",") if item.strip()}
    client_id = params.get("client_id", "")
    if allowed_ids and client_id not in allowed_ids:
        return _json_http_response(400, {"error": "invalid_client", "error_description": "client_id not allowed"})

    # Home Assistant ignores client_secret; strip proxy secret and forward client_id in form body
    forward_params = {k: v for k, v in params.items() if k != "client_secret"}
    encoded_body = urllib.parse.urlencode(forward_params).encode("utf-8")

    try:
        target_url = f"{_ha_base_url()}/auth/token"
        status, resp_bytes = _http_request(
            target_url,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            body=encoded_body,
            timeout=_timeout_seconds(),
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("OAuth proxy error forwarding to HA: %s", err)
        return _json_http_response(502, {"error": "server_error", "error_description": "Failed to reach Home Assistant"})

    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
        },
        "body": resp_bytes.decode("utf-8", errors="replace"),
    }


def _handle_smart_home(event: dict[str, Any]) -> dict[str, Any]:
    """Forward an Alexa Smart Home v3 directive to Home Assistant."""
    directive = event.get("directive") or {}
    header = directive.get("header") or {}
    correlation_token = header.get("correlationToken")

    alexa_token = (
        (directive.get("endpoint") or {}).get("scope", {}).get("token")
        or (directive.get("payload") or {}).get("scope", {}).get("token")
        or (directive.get("payload") or {}).get("grantee", {}).get("token")
    )
    token = _pick_token(alexa_token)
    if not token:
        return _smart_home_error("INVALID_AUTHORIZATION_CREDENTIAL", "Missing Home Assistant access token", correlation_token)

    try:
        url = f"{_ha_base_url()}/api/alexa_bridge/smart_home"
        status, resp_bytes = _http_request(
            url,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            body=json.dumps(event).encode("utf-8"),
            timeout=_timeout_seconds(),
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Smart Home bridge request failed: %s", err)
        return _smart_home_error("BRIDGE_UNREACHABLE", "Home Assistant could not be reached", correlation_token)

    if status in (401, 403):
        return _smart_home_error("INVALID_AUTHORIZATION_CREDENTIAL", "Home Assistant rejected the authorization token", correlation_token)
    if status >= 500:
        return _smart_home_error("INTERNAL_ERROR", f"Home Assistant returned HTTP {status}", correlation_token)

    try:
        return json.loads(resp_bytes.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return _smart_home_error("INTERNAL_ERROR", "Invalid JSON returned by Home Assistant", correlation_token)


def _handle_custom_skill(event: dict[str, Any]) -> dict[str, Any]:
    """Forward an Alexa Custom Skill request to Home Assistant."""
    req = event.get("request") or {}
    locale = str(req.get("locale") or os.environ.get("DEFAULT_LOCALE", "de-DE"))
    is_de = locale.lower().startswith("de")

    alexa_token = (
        (event.get("context") or {}).get("System", {}).get("user", {}).get("accessToken")
        or (event.get("session") or {}).get("user", {}).get("accessToken")
    )
    token = _pick_token(alexa_token)
    if not token:
        return _custom_skill_link_account(is_de)

    try:
        url = f"{_ha_base_url()}/api/alexa_bridge/custom"
        status, resp_bytes = _http_request(
            url,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            body=json.dumps(event).encode("utf-8"),
            timeout=_timeout_seconds(),
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Custom Skill bridge request failed: %s", err)
        return _custom_skill_error(
            is_de,
            "Home Assistant konnte nicht erreicht werden. Bitte prüfe die Verbindung.",
            "Could not reach Home Assistant. Please check the connection.",
        )

    if status in (401, 403):
        return _custom_skill_link_account(is_de)
    if status >= 500:
        return _custom_skill_error(
            is_de,
            "Home Assistant hat einen internen Fehler gemeldet.",
            "Home Assistant returned an internal error.",
        )

    try:
        return json.loads(resp_bytes.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return _custom_skill_error(
            is_de,
            "Die Antwort von Home Assistant konnte nicht verarbeitet werden.",
            "Could not parse response from Home Assistant.",
        )


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """AWS Lambda entrypoint handling Smart Home, Custom Skill, and optional Function URL OAuth Proxy."""
    if _is_truthy(os.environ.get("DEBUG")):
        _LOGGER.info("Incoming event: %s", json.dumps(_redact_for_log(event)))

    if isinstance(event.get("requestContext"), dict) and "http" in event["requestContext"]:
        return _handle_oauth_proxy(event)

    if "directive" in event:
        return _handle_smart_home(event)

    if "request" in event and "version" in event:
        return _handle_custom_skill(event)

    return _smart_home_error("INVALID_DIRECTIVE", "Unrecognized event format")
