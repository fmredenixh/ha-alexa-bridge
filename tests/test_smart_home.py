"""Unit tests for Alexa Smart Home v3 discovery, state reporting, controls, and PIN policy."""

from __future__ import annotations

import unittest

from tests.conftest_ha_stubs import FakeConfigEntry, FakeHass, FakeState, install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge.const import (  # noqa: E402
    CONF_AUTOMATION_EXPOSURE_MODE,
    CONF_EXPOSED_DOMAINS,
    CONF_PIN_HASH,
    CONF_SMART_HOME_SENSITIVE_POLICY,
    EVENT_PIN_LOCKOUT,
)
from custom_components.alexa_bridge.entity_resolver import EntityResolver  # noqa: E402
from custom_components.alexa_bridge.security import PinGuard, hash_pin  # noqa: E402
from custom_components.alexa_bridge.smart_home import SmartHomeHandler  # noqa: E402


class TestSmartHome(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.hass = FakeHass(
            [
                FakeState(
                    "light.wohnzimmer",
                    "on",
                    {
                        "friendly_name": "Wohnzimmerlicht",
                        "brightness": 128,
                        "hs_color": [240.0, 50.0],
                        "color_temp_kelvin": 3200,
                        "supported_color_modes": ["hs", "color_temp"],
                    },
                ),
                FakeState("cover.rollladen", "open", {"friendly_name": "Rollladen", "current_position": 75}),
                FakeState("lock.haustuer", "locked", {"friendly_name": "Haustür"}),
                FakeState("alarm_control_panel.haus", "armed_away", {"friendly_name": "Alarmanlage"}),
                FakeState(
                    "climate.heizung",
                    "heat",
                    {"friendly_name": "Heizung", "current_temperature": 20.5, "temperature": 22.0},
                ),
                FakeState("automation.gute_nacht", "on", {"friendly_name": "Gute Nacht"}),
                FakeState("sensor.aussentemp", "16.5", {"friendly_name": "Außentemperatur", "device_class": "temperature", "unit_of_measurement": "°C"}),
                FakeState("binary_sensor.haustuer_kontakt", "off", {"friendly_name": "Haustürkontakt", "device_class": "door"}),
            ]
        )
        self.entry = FakeConfigEntry(
            data={
                CONF_EXPOSED_DOMAINS: [
                    "light",
                    "cover",
                    "lock",
                    "alarm_control_panel",
                    "climate",
                    "automation",
                    "sensor",
                    "binary_sensor",
                ],
                CONF_AUTOMATION_EXPOSURE_MODE: "both",
                CONF_PIN_HASH: hash_pin("2468"),
                CONF_SMART_HOME_SENSITIVE_POLICY: "allow_with_pin",
            }
        )
        self.resolver = EntityResolver(self.hass, self.entry.data)
        self.pin_guard = PinGuard(max_attempts=2, lockout_seconds=120)
        self.handler = SmartHomeHandler(self.hass, self.entry, self.resolver, self.pin_guard)

    async def test_discovery_endpoints_and_automation_both_mode(self) -> None:
        resp = await self.handler.async_handle_directive(
            {"directive": {"header": {"namespace": "Alexa.Discovery", "name": "Discover", "payloadVersion": "3"}, "payload": {}}}
        )
        endpoints = resp["event"]["payload"]["endpoints"]
        ep_ids = {ep["endpointId"] for ep in endpoints}

        self.assertIn("light#wohnzimmer", ep_ids)
        self.assertIn("cover#rollladen", ep_ids)
        self.assertIn("lock#haustuer", ep_ids)
        self.assertIn("alarm_control_panel#haus", ep_ids)
        self.assertIn("automation#gute_nacht", ep_ids)
        self.assertIn("automation#gute_nacht#trigger", ep_ids)
        self.assertIn("sensor#aussentemp", ep_ids)
        self.assertIn("binary_sensor#haustuer_kontakt", ep_ids)

        # No dots in any Alexa endpointId
        for eid in ep_ids:
            self.assertNotIn(".", eid)

    async def test_light_color_and_report_state(self) -> None:
        resp = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {
                        "namespace": "Alexa.ColorController",
                        "name": "SetColor",
                        "correlationToken": "corr-1",
                        "payloadVersion": "3",
                    },
                    "endpoint": {"endpointId": "light#wohnzimmer"},
                    "payload": {"color": {"hue": 120.0, "saturation": 0.8, "brightness": 0.5}},
                }
            }
        )
        self.assertEqual(resp["event"]["header"]["name"], "Response")
        call = self.hass.services.calls[-1]
        self.assertEqual(call["domain"], "light")
        self.assertEqual(call["service"], "turn_on")
        self.assertEqual(call["service_data"]["hs_color"], [120.0, 80.0])
        self.assertEqual(call["service_data"]["brightness_pct"], 50)

        state_rep = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa", "name": "ReportState", "correlationToken": "corr-2", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "light#wohnzimmer"},
                    "payload": {},
                }
            }
        )
        self.assertEqual(state_rep["event"]["header"]["name"], "StateReport")
        prop_names = {p["name"] for p in state_rep["context"]["properties"]}
        self.assertIn("powerState", prop_names)
        self.assertIn("brightness", prop_names)
        self.assertIn("color", prop_names)

    async def test_lock_unlock_blocked_by_pin_policy_and_lock_allowed(self) -> None:
        # Unlock blocked when PIN is configured (no PIN forwarded by Alexa LockController)
        unlock_resp = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.LockController", "name": "Unlock", "correlationToken": "c1", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "lock#haustuer"},
                    "payload": {},
                }
            }
        )
        self.assertEqual(unlock_resp["event"]["header"]["name"], "ErrorResponse")
        self.assertEqual(unlock_resp["event"]["payload"]["type"], "NOT_SUPPORTED_IN_CURRENT_MODE")

        # Locking is safe and allowed without PIN
        lock_resp = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.LockController", "name": "Lock", "correlationToken": "c2", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "lock#haustuer"},
                    "payload": {},
                }
            }
        )
        self.assertEqual(lock_resp["event"]["header"]["name"], "Response")
        self.assertEqual(self.hass.services.calls[-1]["service"], "lock")

    async def test_security_panel_disarm_pin_validation_and_lockout(self) -> None:
        # Wrong PIN
        bad = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.SecurityPanelController", "name": "Disarm", "correlationToken": "c3", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "alarm_control_panel#haus"},
                    "payload": {"authorization": {"type": "FOUR_DIGIT_PIN", "value": "9999"}},
                }
            }
        )
        self.assertEqual(bad["event"]["payload"]["type"], "INVALID_AUTHORIZATION_CREDENTIAL")

        # Second wrong PIN triggers lockout event
        bad2 = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.SecurityPanelController", "name": "Disarm", "correlationToken": "c4", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "alarm_control_panel#haus"},
                    "payload": {"authorization": {"type": "FOUR_DIGIT_PIN", "value": "0000"}},
                }
            }
        )
        self.assertEqual(bad2["event"]["payload"]["type"], "INVALID_AUTHORIZATION_CREDENTIAL")
        self.assertTrue(any(evt[0] == EVENT_PIN_LOCKOUT for evt in self.hass.bus.fired_events))

        # Subsequent call while locked out returns ENDPOINT_BUSY
        locked_resp = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.SecurityPanelController", "name": "Disarm", "correlationToken": "c5", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "alarm_control_panel#haus"},
                    "payload": {"authorization": {"type": "FOUR_DIGIT_PIN", "value": "2468"}},
                }
            }
        )
        self.assertEqual(locked_resp["event"]["payload"]["type"], "ENDPOINT_BUSY")

        # Reset lockout and verify valid PIN disarms
        self.pin_guard.reset()
        good = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.SecurityPanelController", "name": "Disarm", "correlationToken": "c6", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "alarm_control_panel#haus"},
                    "payload": {"authorization": {"type": "FOUR_DIGIT_PIN", "value": "2468"}},
                }
            }
        )
        self.assertEqual(good["event"]["header"]["name"], "Response")
        self.assertEqual(self.hass.services.calls[-1]["service"], "alarm_disarm")
        self.assertEqual(self.hass.services.calls[-1]["service_data"]["code"], "2468")

    async def test_automation_scene_trigger(self) -> None:
        resp = await self.handler.async_handle_directive(
            {
                "directive": {
                    "header": {"namespace": "Alexa.SceneController", "name": "Activate", "correlationToken": "c7", "payloadVersion": "3"},
                    "endpoint": {"endpointId": "automation#gute_nacht#trigger"},
                    "payload": {},
                }
            }
        )
        self.assertEqual(resp["event"]["header"]["name"], "Response")
        self.assertEqual(self.hass.services.calls[-1]["domain"], "automation")
        self.assertEqual(self.hass.services.calls[-1]["service"], "trigger")


if __name__ == "__main__":
    unittest.main()
