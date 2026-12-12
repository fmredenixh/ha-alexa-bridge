"""Unit tests for the Recorder LTS & History statistics engine."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest

from tests.conftest_ha_stubs import FakeHass, FakeState, install_ha_stubs

install_ha_stubs()

from custom_components.alexa_bridge.entity_resolver import EntityInfo  # noqa: E402
from custom_components.alexa_bridge.statistics_engine import (  # noqa: E402
    async_query_statistics,
    format_statistics_speech,
    parse_timeframe,
)


class TestStatisticsEngine(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.ref_now = datetime(2026, 6, 15, 14, 30, 0, tzinfo=timezone.utc)

    def test_parse_timeframes(self) -> None:
        w_today = parse_timeframe("heute", now=self.ref_now)
        self.assertEqual(w_today.label_de, "heute")
        self.assertEqual(w_today.start.hour, 0)
        self.assertEqual(w_today.period, "hour")

        w_yesterday = parse_timeframe("gestern", now=self.ref_now)
        self.assertEqual(w_yesterday.label_de, "gestern")
        self.assertEqual(w_yesterday.start.day, 14)
        self.assertEqual(w_yesterday.end.day, 15)

        w_rel_words = parse_timeframe("letzte sieben Tage", now=self.ref_now)
        self.assertEqual(w_rel_words.label_de, "in den letzten 7 Tagen")
        self.assertEqual(w_rel_words.period, "day")

        w_hours = parse_timeframe("letzte 2 Stunden", now=self.ref_now)
        self.assertEqual(w_hours.period, "5minute")

        w_date = parse_timeframe(date_slot="2026-06-10", now=self.ref_now)
        self.assertEqual(w_date.label_de, "am 10.06.2026")

        w_dur = parse_timeframe(duration_slot="P7D", now=self.ref_now)
        self.assertEqual(w_dur.label_de, "in den letzten 7 Tagen")

    async def test_lts_energy_sum_and_temp_mean_min_max(self) -> None:
        hass = FakeHass()
        hass._recorder_lts["sensor.energy_total"] = [
            {"change": 1.25, "sum": 101.25},
            {"change": 2.50, "sum": 103.75},
            {"change": 0.75, "sum": 104.50},
        ]
        hass._recorder_lts["sensor.temp_out"] = [
            {"mean": 18.0, "min": 14.2, "max": 21.0},
            {"mean": 22.0, "min": 17.5, "max": 26.4},
        ]

        energy_info = EntityInfo(
            entity_id="sensor.energy_total",
            domain="sensor",
            name="Stromverbrauch",
            state_class="total_increasing",
            unit="kWh",
        )
        window = parse_timeframe("gestern", now=self.ref_now)
        res = await async_query_statistics(hass, energy_info, metric="auto", window=window, locale="de-DE")
        self.assertAlmostEqual(float(res.value), 4.5, places=2)
        self.assertEqual(res.metric, "sum")
        speech = format_statistics_speech(res, locale="de-DE")
        self.assertIn("4,5 Kilowattstunden", speech)
        self.assertIn("gestern", speech)

        temp_info = EntityInfo(
            entity_id="sensor.temp_out",
            domain="sensor",
            name="Außentemperatur",
            state_class="measurement",
            unit="°C",
        )
        res_max = await async_query_statistics(hass, temp_info, metric="Höchstwert", window=window, locale="de-DE")
        self.assertEqual(res_max.metric, "max")
        self.assertAlmostEqual(float(res_max.value), 26.4, places=1)
        self.assertIn("26,4 Grad Celsius", format_statistics_speech(res_max, locale="de-DE"))

        res_mean = await async_query_statistics(hass, temp_info, metric="Durchschnitt", window=window, locale="en-US")
        self.assertAlmostEqual(float(res_mean.value), 20.0, places=1)
        self.assertIn("20 degrees Celsius", format_statistics_speech(res_mean, locale="en-US"))

    async def test_history_fallback_transition_count(self) -> None:
        hass = FakeHass()
        hass._recorder_history["binary_sensor.flur_motion"] = [
            FakeState("binary_sensor.flur_motion", "off"),
            FakeState("binary_sensor.flur_motion", "on"),
            FakeState("binary_sensor.flur_motion", "off"),
            FakeState("binary_sensor.flur_motion", "on"),
            FakeState("binary_sensor.flur_motion", "on"),
        ]
        motion_info = EntityInfo(entity_id="binary_sensor.flur_motion", domain="binary_sensor", name="Flur Bewegung")
        window = parse_timeframe("heute", now=self.ref_now)
        res = await async_query_statistics(hass, motion_info, metric="wie oft", window=window, locale="de-DE")
        self.assertEqual(res.metric, "count")
        self.assertEqual(res.value, 2)
        self.assertIn("2 Mal", format_statistics_speech(res, locale="de-DE"))


if __name__ == "__main__":
    unittest.main()
