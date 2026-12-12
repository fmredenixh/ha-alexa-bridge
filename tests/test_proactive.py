"""Unit tests for ProactiveEventManager (AcceptGrant, token refresh, ChangeReport, debouncing)."""

from __future__ import annotations

import asyncio
import time
import unittest

from tests.conftest_ha_stubs import FakeConfigEntry, FakeHass, FakeState, install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge.const import (  # noqa: E402
    CONF_ALEXA_REGION,
    CONF_EXPOSED_DOMAINS,
    CONF_LWA_CLIENT_ID,
    CONF_LWA_CLIENT_SECRET,
    CONF_PROACTIVE_ENABLED,
)
from custom_components.alexa_bridge.entity_resolver import EntityResolver  # noqa: E402
from custom_components.alexa_bridge.proactive import ProactiveEventManager  # noqa: E402


class _FakeResp:
    def __init__(self, status: int, body: dict) -> None:
        self.status = status
        self._body = body

    async def json(self) -> dict:
        return self._body

    async def text(self) -> str:
        return str(self._body)

    async def __aenter__(self) -> _FakeResp:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeClientSession:
    def __init__(self, responses: list[_FakeResp]) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []

    def post(self, url: str, data=None, json=None, headers=None, timeout=None) -> _FakeResp:
        self.requests.append({"url": url, "data": data, "json": json, "headers": headers})
        return self.responses.pop(0)


class TestProactive(unittest.IsolatedAsyncioTestCase):
    async def test_accept_grant_and_change_report_with_401_refresh(self) -> None:
        hass = FakeHass([FakeState("light.wohnzimmer", "off", {"friendly_name": "Wohnzimmerlicht"})])
        session = _FakeClientSession(
            [
                # 1. AcceptGrant exchange
                _FakeResp(200, {"access_token": "lwa-tok-1", "refresh_token": "lwa-ref-1", "expires_in": 3600}),
                # 2. ChangeReport returns 401 -> triggers refresh -> retry succeeds
                _FakeResp(401, {"error": "invalid_token"}),
                _FakeResp(200, {"access_token": "lwa-tok-2", "refresh_token": "lwa-ref-2", "expires_in": 3600}),
                _FakeResp(202, {}),
            ]
        )
        hass._http_session = session
        entry = FakeConfigEntry(
            data={
                CONF_EXPOSED_DOMAINS: ["light"],
                CONF_PROACTIVE_ENABLED: True,
                CONF_ALEXA_REGION: "eu",
                CONF_LWA_CLIENT_ID: "amzn1.application-oa2-client.test",
                CONF_LWA_CLIENT_SECRET: "lwa_secret_test",
            }
        )
        resolver = EntityResolver(hass, entry.data)
        manager = ProactiveEventManager(hass, entry, resolver, debounce_seconds=0.01)

        ok_grant = await manager.async_accept_grant("ANgrantcode")
        self.assertTrue(ok_grant)
        self.assertTrue(manager.is_authorized)

        # Schedule rapid duplicate changes; debounce should coalesce them into one ChangeReport
        old_s = FakeState("light.wohnzimmer", "off")
        mid_s = FakeState("light.wohnzimmer", "on", {"brightness": 100})
        new_s = FakeState("light.wohnzimmer", "on", {"brightness": 255})
        manager.schedule_state_change("light.wohnzimmer", old_s, mid_s)
        manager.schedule_state_change("light.wohnzimmer", mid_s, new_s)

        await asyncio.sleep(0.05)

        event_posts = [r for r in session.requests if "amazonalexa.com" in r["url"]]
        self.assertEqual(len(event_posts), 2)  # initial 401 + retry 202
        self.assertEqual(event_posts[-1]["headers"]["Authorization"], "Bearer lwa-tok-2")
        self.assertEqual(event_posts[-1]["json"]["event"]["header"]["name"], "ChangeReport")
        await manager.async_shutdown()

    async def test_unchanged_properties_are_suppressed(self) -> None:
        hass = FakeHass()
        session = _FakeClientSession([])
        hass._http_session = session
        entry = FakeConfigEntry(data={CONF_EXPOSED_DOMAINS: ["light"], CONF_PROACTIVE_ENABLED: True})
        resolver = EntityResolver(hass, entry.data)
        manager = ProactiveEventManager(hass, entry, resolver, debounce_seconds=0.01)
        manager._tokens = {"access_token": "tok", "refresh_token": "ref", "expires_at": time.time() + 3600}

        s1 = FakeState("light.a", "on", {"brightness": 200})
        s2 = FakeState("light.a", "on", {"brightness": 200})
        manager.schedule_state_change("light.a", s1, s2)
        await asyncio.sleep(0.03)
        self.assertEqual(len(session.requests), 0)
        await manager.async_shutdown()


if __name__ == "__main__":
    unittest.main()
