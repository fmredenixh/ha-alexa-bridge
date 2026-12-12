"""Unit tests for the Alexa Custom Skill handler and JSON model/translation integrity."""

from __future__ import annotations

import json
import os
import re
import unittest

from tests.conftest_ha_stubs import FakeConfigEntry, FakeHass, FakeState, ROOT_DIR, install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge.const import (  # noqa: E402
    CONF_ALLOWED_SKILL_IDS,
    CONF_ENABLE_ASSIST_FALLBACK,
    CONF_EXPOSED_DOMAINS,
    CONF_PIN_HASH,
    CONF_SESSION_SECRET,
    CONF_STATISTIC_ALIASES,
    EVENT_PIN_LOCKOUT,
)
from custom_components.alexa_bridge.custom_skill import CustomSkillHandler, _classify_control_action  # noqa: E402
from custom_components.alexa_bridge.entity_resolver import EntityResolver  # noqa: E402
from custom_components.alexa_bridge.security import PinGuard, hash_pin  # noqa: E402


def _intent_req(name: str, slots: dict[str, str] | None = None, session_attrs: dict | None = None, skill_id: str = "amzn1.ask.skill.demo") -> dict:
    return {
        "version": "1.0",
        "session": {
            "application": {"applicationId": skill_id},
            "attributes": session_attrs or {},
        },
        "request": {
            "type": "IntentRequest",
            "locale": "de-DE",
            "intent": {
                "name": name,
                "slots": {k: {"name": k, "value": v} for k, v in (slots or {}).items()},
            },
        },
    }


class TestCustomSkill(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.hass = FakeHass(
            [
                FakeState("light.wohnzimmer", "on", {"friendly_name": "Wohnzimmerlicht", "brightness": 191}),
                FakeState("light.flur", "off", {"friendly_name": "Flurlicht"}),
                FakeState("binary_sensor.kueche_fenster", "on", {"friendly_name": "Küchenfenster", "device_class": "window"}),
                FakeState("lock.haustuer", "locked", {"friendly_name": "Haustür"}),
                FakeState("automation.gute_nacht", "on", {"friendly_name": "Gute Nacht", "last_triggered": "2026-06-15T20:00:00+00:00"}),
                FakeState("automation.urlaub", "off", {"friendly_name": "Urlaubsmodus"}),
                FakeState("sensor.energy_total", "420.5", {"friendly_name": "Stromzähler", "device_class": "energy", "state_class": "total_increasing", "unit_of_measurement": "kWh"}),
            ]
        )
        self.hass._recorder_lts["sensor.energy_total"] = [{"change": 6.2}, {"change": 3.8}]
        self.entry = FakeConfigEntry(
            data={
                CONF_EXPOSED_DOMAINS: ["light", "binary_sensor", "lock", "automation", "sensor"],
                CONF_PIN_HASH: hash_pin("1357"),
                CONF_SESSION_SECRET: "session_hmac_secret_test",
                CONF_STATISTIC_ALIASES: {"stromverbrauch": "sensor.energy_total"},
                CONF_ENABLE_ASSIST_FALLBACK: True,
                CONF_ALLOWED_SKILL_IDS: ["amzn1.ask.skill.demo"],
            }
        )
        self.resolver = EntityResolver(self.hass, self.entry.data)
        self.pin_guard = PinGuard(max_attempts=2, lockout_seconds=180)
        self.handler = CustomSkillHandler(self.hass, self.entry, self.resolver, self.pin_guard)

    async def test_skill_id_allowlist_enforcement(self) -> None:
        resp = await self.handler.async_handle_request(_intent_req("ControlDeviceIntent", {"device": "Wohnzimmerlicht", "action": "aus"}, skill_id="amzn1.ask.skill.rogue"))
        self.assertIn("nicht autorisiert", resp["response"]["outputSpeech"]["text"])
        self.assertEqual(len(self.hass.services.calls), 0)

    async def test_launch_and_device_control_and_area_summary(self) -> None:
        launch = await self.handler.async_handle_request({"version": "1.0", "session": {"application": {"applicationId": "amzn1.ask.skill.demo"}}, "request": {"type": "LaunchRequest", "locale": "de-DE"}})
        self.assertFalse(launch["response"]["shouldEndSession"])

        ctrl = await self.handler.async_handle_request(_intent_req("ControlDeviceIntent", {"device": "Wohnzimmerlicht", "action": "aus"}))
        self.assertEqual(self.hass.services.calls[-1]["service"], "turn_off")
        self.assertIn("ausgeschaltet", ctrl["response"]["outputSpeech"]["text"])

        lights_on = await self.handler.async_handle_request(_intent_req("AreaSummaryIntent", {"filter": "Lichter"}))
        self.assertIn("Wohnzimmerlicht", lights_on["response"]["outputSpeech"]["text"])

        win_open = await self.handler.async_handle_request(_intent_req("AreaSummaryIntent", {"filter": "Fenster"}))
        self.assertIn("Küchenfenster", win_open["response"]["outputSpeech"]["text"])

    async def test_automation_intents(self) -> None:
        trig = await self.handler.async_handle_request(_intent_req("TriggerAutomationIntent", {"automation": "Gute Nacht"}))
        self.assertEqual(self.hass.services.calls[-1]["service"], "trigger")
        self.assertIn("ausgeführt", trig["response"]["outputSpeech"]["text"])

        tog = await self.handler.async_handle_request(_intent_req("ToggleAutomationIntent", {"automation": "Urlaubsmodus", "action": "einschalten"}))
        self.assertEqual(self.hass.services.calls[-1]["service"], "turn_on")
        self.assertIn("aktiviert", tog["response"]["outputSpeech"]["text"])

        tog_off = await self.handler.async_handle_request(_intent_req("ToggleAutomationIntent", {"automation": "Urlaubsmodus", "action": "deaktivieren"}))
        self.assertEqual(self.hass.services.calls[-1]["service"], "turn_off")
        self.assertIn("deaktiviert", tog_off["response"]["outputSpeech"]["text"])

        self.assertEqual(_classify_control_action("einschalten", None), "turn_on")
        self.assertEqual(_classify_control_action("ausschalten", None), "turn_off")
        self.assertEqual(_classify_control_action("halt", None), "stop")
        self.assertEqual(_classify_control_action("öffnen", None), "open")
        self.assertEqual(_classify_control_action("aufschließen", None), "unlock")

        q_one = await self.handler.async_handle_request(_intent_req("QueryAutomationIntent", {"automation": "Gute Nacht"}))
        self.assertIn("aktiviert", q_one["response"]["outputSpeech"]["text"])

        q_disabled = await self.handler.async_handle_request(_intent_req("QueryAutomationIntent", {"query_type": "deaktiviert"}))
        self.assertIn("Urlaubsmodus", q_disabled["response"]["outputSpeech"]["text"])

    async def test_statistics_query_with_alias(self) -> None:
        resp = await self.handler.async_handle_request(_intent_req("QueryStatisticsIntent", {"sensor": "Stromverbrauch", "timeframe": "gestern"}))
        speech = resp["response"]["outputSpeech"]["text"]
        self.assertIn("10 Kilowattstunden", speech)
        self.assertIn("gestern", speech)
        self.assertEqual(resp["response"]["card"]["type"], "Simple")

    async def test_multi_turn_pin_challenge_and_tamper_protection(self) -> None:
        # 1. Request unlock on protected lock -> challenges for PIN
        step1 = await self.handler.async_handle_request(_intent_req("ControlDeviceIntent", {"device": "Haustür", "action": "aufschließen"}))
        self.assertFalse(step1["response"]["shouldEndSession"])
        self.assertIn("pending_action", step1["sessionAttributes"])
        self.assertEqual(len(self.hass.services.calls), 0)

        # 2. Tamper with sessionAttributes -> rejected
        tampered_attrs = {"pending_action": {"data": {**step1["sessionAttributes"]["pending_action"]["data"], "entity_id": "lock.other"}, "sig": step1["sessionAttributes"]["pending_action"]["sig"]}}
        tampered_resp = await self.handler.async_handle_request(_intent_req("ConfirmPinIntent", {"pin": "1357"}, session_attrs=tampered_attrs))
        self.assertIn("ungültig", tampered_resp["response"]["outputSpeech"]["text"])
        self.assertEqual(len(self.hass.services.calls), 0)

        # 3. Wrong PIN once -> prompts again
        step2 = await self.handler.async_handle_request(_intent_req("ConfirmPinIntent", {"pin": "0000"}, session_attrs=step1["sessionAttributes"]))
        self.assertFalse(step2["response"]["shouldEndSession"])
        self.assertIn("1 Versuch", step2["response"]["outputSpeech"]["text"])

        # 4. Correct PIN -> executes unlock
        step3 = await self.handler.async_handle_request(_intent_req("ConfirmPinIntent", {"pin": "1357"}, session_attrs=step2["sessionAttributes"]))
        self.assertTrue(step3["response"]["shouldEndSession"])
        self.assertNotIn("pending_action", step3["sessionAttributes"])
        self.assertEqual(self.hass.services.calls[-1]["domain"], "lock")
        self.assertEqual(self.hass.services.calls[-1]["service"], "unlock")

        # 5. Lockout fires event
        c1 = await self.handler.async_handle_request(_intent_req("ControlDeviceIntent", {"device": "Haustür", "action": "aufschließen"}))
        await self.handler.async_handle_request(_intent_req("ConfirmPinIntent", {"pin": "1111"}, session_attrs=c1["sessionAttributes"]))
        lockout_resp = await self.handler.async_handle_request(_intent_req("ConfirmPinIntent", {"pin": "2222"}, session_attrs=c1["sessionAttributes"]))
        self.assertIn("gesperrt", lockout_resp["response"]["outputSpeech"]["text"])
        self.assertTrue(any(evt[0] == EVENT_PIN_LOCKOUT for evt in self.hass.bus.fired_events))

    async def test_assist_query_and_markdown_cleanup(self) -> None:
        self.hass.services.set_mock_handler(
            "conversation",
            "process",
            lambda call: {
                "response": {"speech": {"plain": {"speech": "**Alle Fenster** im *Obergeschoss* sind [geschlossen](https://example.com)."}}},
                "conversation_id": "conv-abc-123",
                "continue_conversation": True,
            },
        )
        resp = await self.handler.async_handle_request(_intent_req("AssistQueryIntent", {"query": "sind alle fenster zu"}))
        self.assertEqual(resp["response"]["outputSpeech"]["text"], "Alle Fenster im Obergeschoss sind geschlossen.")
        self.assertEqual(resp["sessionAttributes"]["assist_conversation_id"], "conv-abc-123")
        self.assertFalse(resp["response"]["shouldEndSession"])

    def test_interaction_models_and_repo_json_validity(self) -> None:
        for rel in (
            "hacs.json",
            "custom_components/alexa_bridge/manifest.json",
            "custom_components/alexa_bridge/strings.json",
            "custom_components/alexa_bridge/translations/de.json",
            "custom_components/alexa_bridge/translations/en.json",
            "alexa_skills/custom_skill/skill_manifest_template.json",
            "alexa_skills/smart_home_skill/skill_manifest_template.json",
        ):
            with open(os.path.join(ROOT_DIR, rel), encoding="utf-8") as fp:
                json.load(fp)

        # Validate both interaction models: all slot placeholders exist in slots, all custom types exist in types,
        # and AssistQueryIntent SearchQuery has carrier phrases and only 1 slot.
        for model_rel in (
            "alexa_skills/custom_skill/interaction_model_de_DE.json",
            "alexa_skills/custom_skill/interaction_model_en_US.json",
        ):
            with open(os.path.join(ROOT_DIR, model_rel), encoding="utf-8") as fp:
                model = json.load(fp)["interactionModel"]["languageModel"]
            declared_types = {t["name"] for t in model["types"]}
            for intent in model["intents"]:
                slots = {s["name"]: s["type"] for s in intent.get("slots", [])}
                for s_type in slots.values():
                    if not s_type.startswith("AMAZON."):
                        self.assertIn(s_type, declared_types, f"{s_type} missing in {model_rel}")
                for sample in intent.get("samples", []):
                    for ref in re.findall(r"\{([^}]+)\}", sample):
                        self.assertIn(ref, slots, f"Slot {{{ref}}} undeclared in {intent['name']} ({model_rel})")
                if intent["name"] == "AssistQueryIntent":
                    self.assertEqual(len(slots), 1)
                    for sample in intent["samples"]:
                        stripped = re.sub(r"\{[^}]+\}", "", sample).strip()
                        self.assertTrue(len(stripped) >= 3, f"Missing carrier phrase in {sample}")


if __name__ == "__main__":
    unittest.main()
