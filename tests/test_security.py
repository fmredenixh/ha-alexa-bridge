"""Unit tests for security helpers (PIN hashing, lockout, sensitive rules, HMAC, Skill ID)."""

from __future__ import annotations

import unittest

from tests.conftest_ha_stubs import install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge.security import (  # noqa: E402
    PinGuard,
    hash_pin,
    is_action_sensitive,
    is_valid_pin_format,
    sign_pending_action,
    validate_skill_id,
    verify_pending_action,
    verify_pin,
)


class TestSecurity(unittest.TestCase):
    def test_pin_hashing_and_verification(self) -> None:
        self.assertTrue(is_valid_pin_format("1234"))
        self.assertTrue(is_valid_pin_format("98765432"))
        self.assertFalse(is_valid_pin_format("123"))
        self.assertFalse(is_valid_pin_format("12ab"))

        hashed = hash_pin("2580")
        self.assertTrue(hashed.startswith("pbkdf2_sha256$200000$"))
        self.assertTrue(verify_pin("2580", hashed))
        self.assertFalse(verify_pin("0000", hashed))
        self.assertFalse(verify_pin("2580", "invalid_hash_string"))

        with self.assertRaises(ValueError):
            hash_pin("abcd")

    def test_pin_guard_lockout_and_recovery(self) -> None:
        guard = PinGuard(max_attempts=3, lockout_seconds=120)
        pin_hash = hash_pin("4321")

        ok, rem, locked_now = guard.check_pin("1111", pin_hash, now=100.0)
        self.assertFalse(ok)
        self.assertEqual(rem, 2)
        self.assertFalse(locked_now)

        ok, rem, locked_now = guard.check_pin("2222", pin_hash, now=105.0)
        self.assertFalse(ok)
        self.assertEqual(rem, 1)
        self.assertFalse(locked_now)

        ok, rem, locked_now = guard.check_pin("3333", pin_hash, now=110.0)
        self.assertFalse(ok)
        self.assertEqual(rem, 0)
        self.assertTrue(locked_now)

        locked, sec = guard.is_locked_out(now=150.0)
        self.assertTrue(locked)
        self.assertEqual(sec, 80)

        # Even valid PIN fails while locked out
        ok, _, _ = guard.check_pin("4321", pin_hash, now=150.0)
        self.assertFalse(ok)

        # Unlocks after cooldown expires
        locked, _ = guard.is_locked_out(now=231.0)
        self.assertFalse(locked)
        ok, rem, _ = guard.check_pin("4321", pin_hash, now=232.0)
        self.assertTrue(ok)
        self.assertEqual(rem, 3)

    def test_sensitive_action_rules(self) -> None:
        p_domains = {"lock", "alarm_control_panel"}
        p_entities = {"cover.garage", "automation.urlaub"}

        # Lock: unlock sensitive, lock safe
        self.assertTrue(is_action_sensitive("lock.haustuer", "unlock", p_domains, p_entities))
        self.assertFalse(is_action_sensitive("lock.haustuer", "lock", p_domains, p_entities))

        # Alarm: disarm sensitive, arm safe
        self.assertTrue(is_action_sensitive("alarm_control_panel.haus", "disarm", p_domains, p_entities))
        self.assertFalse(is_action_sensitive("alarm_control_panel.haus", "arm_away", p_domains, p_entities))

        # Protected cover: open/set_position>0 sensitive, close/0 safe
        self.assertTrue(is_action_sensitive("cover.garage", "open", p_domains, p_entities))
        self.assertTrue(is_action_sensitive("cover.garage", "set_position", p_domains, p_entities, action_value=50))
        self.assertFalse(is_action_sensitive("cover.garage", "close", p_domains, p_entities))
        self.assertFalse(is_action_sensitive("cover.garage", "set_position", p_domains, p_entities, action_value=0))

        # Protected automation: trigger sensitive, state query safe
        self.assertTrue(is_action_sensitive("automation.urlaub", "trigger", p_domains, p_entities))
        self.assertFalse(is_action_sensitive("automation.urlaub", "state", p_domains, p_entities))

        # Unprotected light
        self.assertFalse(is_action_sensitive("light.wohnzimmer", "turn_on", p_domains, p_entities))

        # When only_sensitive_actions=False, locking also requires PIN
        self.assertTrue(
            is_action_sensitive("lock.haustuer", "lock", p_domains, p_entities, only_sensitive_actions=False)
        )

    def test_signed_pending_action_hmac_and_expiry(self) -> None:
        secret = "super_secret_key_for_tests"
        signed = sign_pending_action({"entity_id": "lock.haustuer", "service": "unlock"}, secret, ttl_seconds=60, now=1000.0)

        verified = verify_pending_action(signed, secret, now=1030.0)
        self.assertIsNotNone(verified)
        self.assertEqual(verified["entity_id"], "lock.haustuer")

        # Tampering fails verification
        tampered = {"data": {**signed["data"], "service": "lock"}, "sig": signed["sig"]}
        self.assertIsNone(verify_pending_action(tampered, secret, now=1030.0))

        # Expired fails verification
        self.assertIsNone(verify_pending_action(signed, secret, now=1061.0))

    def test_validate_skill_id(self) -> None:
        payload = {"session": {"application": {"applicationId": "amzn1.ask.skill.allowed-1"}}}
        self.assertTrue(validate_skill_id(payload, []))
        self.assertTrue(validate_skill_id(payload, ["amzn1.ask.skill.allowed-1"]))
        self.assertFalse(validate_skill_id(payload, ["amzn1.ask.skill.other"]))


if __name__ == "__main__":
    unittest.main()
