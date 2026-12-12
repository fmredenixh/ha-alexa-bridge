"""Security helpers: PIN hashing, brute-force lockout, HMAC session tokens, and Skill ID validation."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import time
from typing import Any

from .const import DEFAULT_PIN_LOCKOUT_SECONDS, DEFAULT_PIN_MAX_ATTEMPTS

PBKDF2_ALGORITHM = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 200_000
PIN_MIN_LENGTH = 4
PIN_MAX_LENGTH = 8
PENDING_ACTION_TTL_SECONDS = 60


def is_valid_pin_format(pin: str) -> bool:
    """Return True if pin is a 4 to 8 digit numeric string."""
    return isinstance(pin, str) and pin.isdigit() and PIN_MIN_LENGTH <= len(pin) <= PIN_MAX_LENGTH


def hash_pin(pin: str) -> str:
    """Hash a numeric PIN with PBKDF2-HMAC-SHA256 and a random 16-byte salt."""
    if not is_valid_pin_format(pin):
        raise ValueError(f"PIN must be {PIN_MIN_LENGTH}-{PIN_MAX_LENGTH} digits")
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"{PBKDF2_ALGORITHM}${PBKDF2_ITERATIONS}${salt.hex()}${derived.hex()}"


def verify_pin(pin: str, stored_hash: str) -> bool:
    """Verify a candidate PIN against a stored PBKDF2 hash in constant time."""
    if not isinstance(pin, str) or not isinstance(stored_hash, str) or not pin or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4:
        return False
    algorithm, iter_str, salt_hex, expected_hex = parts
    if algorithm != PBKDF2_ALGORITHM:
        return False
    try:
        iterations = int(iter_str)
        if iterations < 10_000:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except ValueError:
        return False
    derived = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(derived, expected)


class PinGuard:
    """Track failed PIN attempts and enforce temporary lockouts."""

    def __init__(
        self,
        max_attempts: int = DEFAULT_PIN_MAX_ATTEMPTS,
        lockout_seconds: int = DEFAULT_PIN_LOCKOUT_SECONDS,
    ) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.lockout_seconds = max(10, int(lockout_seconds))
        self._attempts: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    def is_locked_out(self, key: str = "global", now: float | None = None) -> tuple[bool, int]:
        """Check whether key is currently locked out, returning (locked, remaining_seconds)."""
        current = time.monotonic() if now is None else now
        until = self._locked_until.get(key)
        if until is None:
            return False, 0
        if current < until:
            return True, max(1, math.ceil(until - current))
        self._locked_until.pop(key, None)
        self._attempts.pop(key, None)
        return False, 0

    def check_pin(
        self,
        pin: str,
        stored_hash: str,
        key: str = "global",
        now: float | None = None,
    ) -> tuple[bool, int, bool]:
        """Validate a PIN and update failure tracking.

        Returns (is_valid, remaining_attempts, just_locked_out).
        """
        current = time.monotonic() if now is None else now
        locked, _ = self.is_locked_out(key=key, now=current)
        if locked:
            return False, 0, False

        if verify_pin(pin, stored_hash):
            self._attempts.pop(key, None)
            self._locked_until.pop(key, None)
            return True, self.max_attempts, False

        attempts = self._attempts.get(key, 0) + 1
        self._attempts[key] = attempts
        if attempts >= self.max_attempts:
            self._locked_until[key] = current + self.lockout_seconds
            return False, 0, True

        return False, self.max_attempts - attempts, False

    def reset(self, key: str | None = None) -> None:
        """Reset lockout state for a key or all keys."""
        if key is None:
            self._attempts.clear()
            self._locked_until.clear()
        else:
            self._attempts.pop(key, None)
            self._locked_until.pop(key, None)


def is_action_sensitive(
    entity_id: str,
    action: str,
    protected_domains: set[str],
    protected_entities: set[str],
    only_sensitive_actions: bool = True,
    action_value: float | int | None = None,
) -> bool:
    """Determine if executing action on entity_id requires PIN confirmation."""
    domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
    if domain not in protected_domains and entity_id not in protected_entities:
        return False

    norm_action = action.lower().strip()
    if norm_action == "state":
        return False

    if not only_sensitive_actions:
        return True

    if domain == "lock":
        return norm_action in {"unlock", "open"}
    if domain == "alarm_control_panel":
        return norm_action in {"disarm"}
    if domain == "cover":
        if norm_action == "open":
            return True
        if norm_action in {"set_position", "set_range"}:
            return action_value is None or float(action_value) > 0
        return False
    if domain in {"automation", "script", "scene", "switch", "light", "input_boolean", "fan", "media_player", "vacuum"}:
        return norm_action in {"trigger", "activate", "turn_on", "turn_off", "toggle", "start", "stop"}

    return True


def sign_pending_action(
    payload: dict[str, Any],
    secret: str,
    ttl_seconds: int = PENDING_ACTION_TTL_SECONDS,
    now: float | None = None,
) -> dict[str, Any]:
    """Wrap a pending action payload with an expiration timestamp and HMAC-SHA256 signature."""
    current = time.time() if now is None else now
    data = dict(payload)
    data["exp"] = int(current) + int(ttl_seconds)
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    sig = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {"data": data, "sig": sig}


def verify_pending_action(
    signed: dict[str, Any] | None,
    secret: str,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Verify a signed pending action payload and check expiry."""
    if not isinstance(signed, dict) or not secret:
        return None
    data = signed.get("data")
    sig = signed.get("sig")
    if not isinstance(data, dict) or not isinstance(sig, str) or not sig:
        return None

    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    expected_sig = hmac.new(
        secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None

    exp = data.get("exp")
    if not isinstance(exp, (int, float)):
        return None
    current = time.time() if now is None else now
    if current > float(exp):
        return None

    return dict(data)


def validate_skill_id(payload: dict[str, Any], allowed_skill_ids: list[str] | set[str]) -> bool:
    """Validate incoming Alexa Custom Skill ID against the allowlist (empty allowlist permits all)."""
    allowed = {sid.strip() for sid in allowed_skill_ids if isinstance(sid, str) and sid.strip()}
    if not allowed:
        return True

    skill_id = (
        payload.get("session", {}).get("application", {}).get("applicationId")
        or payload.get("context", {}).get("System", {}).get("application", {}).get("applicationId")
        or ""
    )
    return bool(skill_id and skill_id in allowed)
