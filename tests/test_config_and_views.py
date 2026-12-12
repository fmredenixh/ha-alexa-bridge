"""Unit tests for integration setup, HTTP views, config flow helpers, and services."""

from __future__ import annotations

import json
import unittest

from tests.conftest_ha_stubs import FakeConfigEntry, FakeHass, FakeState, install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge import async_setup_entry, async_unload_entry  # noqa: E402
from custom_components.alexa_bridge.config_flow import (  # noqa: E402
    AlexaBridgeConfigFlow,
    AlexaBridgeOptionsFlow,
    format_statistic_aliases,
    parse_skill_ids,
    parse_statistic_aliases,
)
from custom_components.alexa_bridge.const import CONF_EXPOSED_DOMAINS, CONF_PIN_HASH, DOMAIN  # noqa: E402
from custom_components.alexa_bridge.http_views import (  # noqa: E402
    AlexaBridgeDispatchView,
    AlexaBridgeHealthView,
)
from custom_components.alexa_bridge.security import verify_pin  # noqa: E402


class _FakeRequest:
    def __init__(self, hass: FakeHass, body: dict | None = None) -> None:
        self.app = {"hass": hass}
        self._body = body
        self._user = type("User", (), {"id": "user-123"})()

    def get(self, key: str, default=None):
        if key == "hass_user":
            return self._user
        return default

    async def json(self) -> dict:
        if self._body is None:
            raise ValueError("no json")
        return self._body


class TestConfigAndViews(unittest.IsolatedAsyncioTestCase):
    def test_alias_and_skill_id_parsers(self) -> None:
        aliases = parse_statistic_aliases("# comment\nstromverbrauch = sensor.energy\nsolar = sensor.pv_total\n")
        self.assertEqual(aliases, {"stromverbrauch": "sensor.energy", "solar": "sensor.pv_total"})
        self.assertEqual(format_statistic_aliases(aliases), "solar=sensor.pv_total\nstromverbrauch=sensor.energy")

        with self.assertRaises(ValueError):
            parse_statistic_aliases("missing_equals")

        with self.assertRaises(ValueError):
            parse_statistic_aliases("alias=not_an_entity_id")

        self.assertEqual(parse_skill_ids("skill.1, skill.2\nskill.3"), ["skill.1", "skill.2", "skill.3"])

    async def test_config_flow_and_options_flow(self) -> None:
        flow = AlexaBridgeConfigFlow()
        bad = await flow.async_step_user(
            {
                "locale": "de-DE",
                "exposed_domains": ["light"],
                "automation_exposure_mode": "scene",
                "enable_assist_fallback": True,
                "initial_pin": "12",
            }
        )
        self.assertEqual(bad["type"], "form")
        self.assertEqual(bad["errors"]["initial_pin"], "invalid_pin")

        good = await flow.async_step_user(
            {
                "locale": "de-DE",
                "exposed_domains": ["light", "sensor"],
                "automation_exposure_mode": "scene",
                "enable_assist_fallback": True,
                "initial_pin": "4567",
            }
        )
        self.assertEqual(good["type"], "create_entry")
        self.assertTrue(verify_pin("4567", good["data"][CONF_PIN_HASH]))
        self.assertTrue(len(good["data"]["session_secret"]) == 64)

        entry = FakeConfigEntry(data=good["data"])
        opt_flow = AlexaBridgeConfigFlow.async_get_options_flow(entry)
        self.assertIsInstance(opt_flow, AlexaBridgeOptionsFlow)
        opt_flow.config_entry = entry

        menu = await opt_flow.async_step_init()
        self.assertEqual(menu["type"], "menu")
        self.assertIn("security", menu["menu_options"])

        sec_res = await opt_flow.async_step_security(
            {
                "new_pin": "",
                "clear_pin": False,
                "pin_max_attempts": 4,
                "pin_lockout_seconds": 600,
                "protected_domains": ["lock"],
                "protected_entities": [],
                "pin_only_for_sensitive_actions": True,
                "smart_home_sensitive_policy": "allow_with_pin",
                "allowed_skill_ids_text": "amzn1.ask.skill.abc",
            }
        )
        self.assertEqual(sec_res["type"], "create_entry")
        # Kept existing pin hash when new_pin was empty
        self.assertEqual(sec_res["data"][CONF_PIN_HASH], good["data"][CONF_PIN_HASH])

    async def test_setup_views_and_unload(self) -> None:
        hass = FakeHass([FakeState("light.flur", "on", {"friendly_name": "Flur"})])
        entry = FakeConfigEntry(data={CONF_EXPOSED_DOMAINS: ["light"]})
        ok = await async_setup_entry(hass, entry)
        self.assertTrue(ok)
        self.assertIn("runtime", hass.data[DOMAIN])
        self.assertEqual(len(hass.http.views), 4)

        health_view = AlexaBridgeHealthView()
        health_res = await health_view.get(_FakeRequest(hass))
        self.assertEqual(health_res["status"], 200)
        self.assertEqual(health_res["body"]["status"], "ok")
        self.assertEqual(health_res["body"]["exposed_entities"], 1)

        dispatch_view = AlexaBridgeDispatchView()
        sh_res = await dispatch_view.post(
            _FakeRequest(hass, {"directive": {"header": {"namespace": "Alexa.Discovery", "name": "Discover", "payloadVersion": "3"}, "payload": {}}})
        )
        self.assertEqual(sh_res["status"], 200)
        self.assertEqual(sh_res["body"]["event"]["header"]["name"], "Discover.Response")

        cs_res = await dispatch_view.post(
            _FakeRequest(hass, {"version": "1.0", "session": {}, "request": {"type": "LaunchRequest", "locale": "de-DE"}})
        )
        self.assertEqual(cs_res["status"], 200)
        self.assertFalse(cs_res["body"]["response"]["shouldEndSession"])

        unloaded = await async_unload_entry(hass, entry)
        self.assertTrue(unloaded)
        self.assertNotIn("runtime", hass.data[DOMAIN])


if __name__ == "__main__":
    unittest.main()
