"""Unit tests for German/English entity, area, and statistic alias resolution."""

from __future__ import annotations

import types
import unittest

from tests.conftest_ha_stubs import FakeHass, FakeState, install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge.const import (  # noqa: E402
    CONF_EXCLUDE_ENTITIES,
    CONF_EXPOSED_DOMAINS,
    CONF_INCLUDE_ENTITIES,
    CONF_STATISTIC_ALIASES,
)
from custom_components.alexa_bridge.entity_resolver import EntityResolver, normalize_text  # noqa: E402


class _FakeEntReg:
    def __init__(self, entries: dict[str, Any]) -> None:
        self._entries = entries

    def async_get(self, entity_id: str) -> Any:
        return self._entries.get(entity_id)


class _FakeAreaReg:
    def __init__(self, areas: dict[str, str]) -> None:
        self._areas = areas

    def async_get_area(self, area_id: str) -> Any:
        name = self._areas.get(area_id)
        return types.SimpleNamespace(name=name) if name else None


class TestEntityResolver(unittest.TestCase):
    def setUp(self) -> None:
        self.hass = FakeHass(
            [
                FakeState("light.decke_1", "on", {"friendly_name": "Deckenlampe"}),
                FakeState("light.kueche_led", "off", {"friendly_name": "Küchenzeile"}),
                FakeState(
                    "sensor.energy_main_total",
                    "4123.5",
                    {
                        "friendly_name": "Hauptzähler Energie",
                        "device_class": "energy",
                        "state_class": "total_increasing",
                        "unit_of_measurement": "kWh",
                    },
                ),
                FakeState(
                    "sensor.temp_wohnzimmer",
                    "21.4",
                    {
                        "friendly_name": "Temperatur",
                        "device_class": "temperature",
                        "state_class": "measurement",
                        "unit_of_measurement": "°C",
                    },
                ),
                FakeState("switch.geheim", "off", {"friendly_name": "Geheimer Schalter"}),
                FakeState("automation.gute_nacht", "on", {"friendly_name": "Gute Nacht"}),
            ]
        )
        self.hass._area_reg = _FakeAreaReg({"area_wz": "Wohnzimmer", "area_ku": "Küche"})
        self.hass._entity_reg = _FakeEntReg(
            {
                "light.decke_1": types.SimpleNamespace(
                    disabled_by=None, hidden_by=None, aliases=["Wohnzimmerlicht"], area_id="area_wz", device_id=None
                ),
                "light.kueche_led": types.SimpleNamespace(
                    disabled_by=None, hidden_by=None, aliases=[], area_id="area_ku", device_id=None
                ),
                "sensor.temp_wohnzimmer": types.SimpleNamespace(
                    disabled_by=None, hidden_by=None, aliases=[], area_id="area_wz", device_id=None
                ),
            }
        )
        self.resolver = EntityResolver(
            self.hass,
            {
                CONF_EXPOSED_DOMAINS: ["light", "sensor", "automation"],
                CONF_EXCLUDE_ENTITIES: ["switch.geheim"],
                CONF_STATISTIC_ALIASES: {"stromverbrauch": "sensor.energy_main_total"},
            },
        )

    def test_normalize_text_umlauts(self) -> None:
        self.assertEqual(normalize_text("Küchen-Licht für Büro & Flur!"), "kuechen licht buero flur")
        self.assertEqual(normalize_text("Außentemperatur Straße"), "aussentemperatur strasse")

    def test_exposure_filtering(self) -> None:
        ids = {e.entity_id for e in self.resolver.list_entities()}
        self.assertIn("light.decke_1", ids)
        self.assertNotIn("switch.geheim", ids)

        # Include override bypasses domain filter
        self.resolver.update_config(
            {
                CONF_EXPOSED_DOMAINS: ["light"],
                CONF_INCLUDE_ENTITIES: ["switch.geheim"],
            }
        )
        ids_updated = {e.entity_id for e in self.resolver.list_entities()}
        self.assertIn("switch.geheim", ids_updated)

    def test_resolve_by_alias_area_and_umlaut(self) -> None:
        # Registry alias
        res = self.resolver.resolve("Wohnzimmerlicht")
        self.assertIsNotNone(res)
        self.assertEqual(res.entity_id, "light.decke_1")

        # Umlaut + area matching
        res2 = self.resolver.resolve("Küchenzeile", area_query="Küche")
        self.assertIsNotNone(res2)
        self.assertEqual(res2.entity_id, "light.kueche_led")

        # Statistic alias
        stat = self.resolver.resolve("Stromverbrauch", prefer_statistics=True)
        self.assertIsNotNone(stat)
        self.assertEqual(stat.entity_id, "sensor.energy_main_total")

        # Area + device_class query
        temp = self.resolver.resolve("Temperatur", area_query="Wohnzimmer")
        self.assertIsNotNone(temp)
        self.assertEqual(temp.entity_id, "sensor.temp_wohnzimmer")

    def test_resolve_area_entities(self) -> None:
        wz_lights = self.resolver.resolve_area_entities("Wohnzimmer", domains={"light"})
        self.assertEqual([e.entity_id for e in wz_lights], ["light.decke_1"])


if __name__ == "__main__":
    unittest.main()
