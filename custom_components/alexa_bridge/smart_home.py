"""Alexa Smart Home Skill API v3 discovery, state reporting, and directive execution."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from .const import (
    AUTOMATION_TRIGGER_SUFFIX,
    CONF_AUTOMATION_EXPOSURE_MODE,
    CONF_LOCALE,
    CONF_PIN_HASH,
    CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS,
    CONF_PROTECTED_DOMAINS,
    CONF_PROTECTED_ENTITIES,
    CONF_PROACTIVE_ENABLED,
    CONF_SMART_HOME_SENSITIVE_POLICY,
    DEFAULT_AUTOMATION_EXPOSURE_MODE,
    DEFAULT_LOCALE,
    DEFAULT_PROACTIVE_ENABLED,
    DEFAULT_PROTECTED_DOMAINS,
    DEFAULT_SMART_HOME_SENSITIVE_POLICY,
    EVENT_PIN_LOCKOUT,
    endpoint_id_to_entity_id,
    entity_id_to_endpoint_id,
)
from .entity_resolver import EntityInfo, EntityResolver
from .security import PinGuard, is_action_sensitive

_LOGGER = logging.getLogger(__name__)

_CLIMATE_HA_TO_ALEXA = {
    "off": "OFF",
    "heat": "HEAT",
    "cool": "COOL",
    "heat_cool": "AUTO",
    "auto": "AUTO",
    "dry": "ECO",
    "fan_only": "ECO",
}
_CLIMATE_ALEXA_TO_HA = {
    "OFF": "off",
    "HEAT": "heat",
    "COOL": "cool",
    "AUTO": "heat_cool",
    "ECO": "auto",
}
_ALARM_HA_TO_ALEXA = {
    "disarmed": "DISARMED",
    "armed_home": "ARMED_STAY",
    "armed_away": "ARMED_AWAY",
    "armed_night": "ARMED_NIGHT",
    "armed_vacation": "ARMED_AWAY",
    "armed_custom_bypass": "ARMED_STAY",
}
_ALARM_ALEXA_TO_HA = {
    "ARMED_AWAY": "alarm_arm_away",
    "ARMED_STAY": "alarm_arm_home",
    "ARMED_NIGHT": "alarm_arm_night",
}

_SENSOR_RANGE_UNITS: dict[str, tuple[str, float, float, float]] = {
    "humidity": ("Alexa.Unit.Percent", 0.0, 100.0, 1.0),
    "battery": ("Alexa.Unit.Percent", 0.0, 100.0, 1.0),
    "power": ("Alexa.Unit.Power.Watts", -100000.0, 100000.0, 0.1),
    "energy": ("Alexa.Unit.Energy.KilowattHours", 0.0, 1000000.0, 0.01),
    "illuminance": ("Alexa.Unit.Illuminance.Lux", 0.0, 200000.0, 1.0),
}


def _utc_timestamp() -> str:
    """Return ISO-8601 UTC timestamp formatted for Alexa properties."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _make_prop(
    namespace: str,
    name: str,
    value: Any,
    instance: str | None = None,
    time_of_sample: str | None = None,
) -> dict[str, Any]:
    """Build a single Alexa Smart Home context property entry."""
    prop: dict[str, Any] = {
        "namespace": namespace,
        "name": name,
        "value": value,
        "timeOfSample": time_of_sample or _utc_timestamp(),
        "uncertaintyInMilliseconds": 0,
    }
    if instance:
        prop["instance"] = instance
    return prop


def _color_temp_kelvin_from_attrs(attrs: dict[str, Any]) -> int | None:
    """Extract Kelvin color temperature from Home Assistant light attributes."""
    if attrs.get("color_temp_kelvin") is not None:
        return int(attrs["color_temp_kelvin"])
    if attrs.get("color_temp") is not None:
        mireds = float(attrs["color_temp"])
        if mireds > 0:
            return int(round(1_000_000.0 / mireds))
    return None


def get_endpoint_properties(state: Any, suffix: str = "", time_of_sample: str | None = None) -> list[dict[str, Any]]:
    """Compute Alexa Smart Home v3 context properties for a Home Assistant State object."""
    if state is None:
        return []

    ts = time_of_sample or _utc_timestamp()
    entity_id: str = state.entity_id
    domain = entity_id.split(".", 1)[0]
    raw_state = str(state.state)
    attrs = getattr(state, "attributes", {}) or {}
    props: list[dict[str, Any]] = []

    is_available = raw_state not in ("unavailable", "unknown")
    props.append(
        _make_prop(
            "Alexa.EndpointHealth",
            "connectivity",
            {"value": "OK" if is_available else "UNREACHABLE"},
            time_of_sample=ts,
        )
    )
    if not is_available:
        return props

    if domain == "automation" and suffix == AUTOMATION_TRIGGER_SUFFIX:
        return props

    if domain == "light":
        props.append(_make_prop("Alexa.PowerController", "powerState", "ON" if raw_state == "on" else "OFF", time_of_sample=ts))
        if attrs.get("brightness") is not None:
            pct = max(0, min(100, round(float(attrs["brightness"]) / 255.0 * 100.0)))
            props.append(_make_prop("Alexa.BrightnessController", "brightness", pct, time_of_sample=ts))
        if attrs.get("hs_color") is not None:
            hue, sat = attrs["hs_color"]
            bright = float(attrs.get("brightness", 255 if raw_state == "on" else 0))
            props.append(
                _make_prop(
                    "Alexa.ColorController",
                    "color",
                    {
                        "hue": round(float(hue), 2),
                        "saturation": round(max(0.0, min(1.0, float(sat) / 100.0)), 4),
                        "brightness": round(max(0.0, min(1.0, bright / 255.0)), 4),
                    },
                    time_of_sample=ts,
                )
            )
        kelvin = _color_temp_kelvin_from_attrs(attrs)
        if kelvin is not None:
            props.append(_make_prop("Alexa.ColorTemperatureController", "colorTemperatureInKelvin", kelvin, time_of_sample=ts))

    elif domain in ("switch", "input_boolean", "automation"):
        props.append(_make_prop("Alexa.PowerController", "powerState", "ON" if raw_state == "on" else "OFF", time_of_sample=ts))

    elif domain == "fan":
        props.append(_make_prop("Alexa.PowerController", "powerState", "ON" if raw_state == "on" else "OFF", time_of_sample=ts))
        if attrs.get("percentage") is not None:
            props.append(_make_prop("Alexa.PercentageController", "percentage", int(round(float(attrs["percentage"]))), time_of_sample=ts))

    elif domain == "vacuum":
        is_on = raw_state in ("cleaning", "returning", "on")
        props.append(_make_prop("Alexa.PowerController", "powerState", "ON" if is_on else "OFF", time_of_sample=ts))

    elif domain == "media_player":
        is_on = raw_state not in ("off", "standby")
        props.append(_make_prop("Alexa.PowerController", "powerState", "ON" if is_on else "OFF", time_of_sample=ts))
        if attrs.get("volume_level") is not None:
            vol = max(0, min(100, round(float(attrs["volume_level"]) * 100.0)))
            props.append(_make_prop("Alexa.Speaker", "volume", vol, time_of_sample=ts))
        if attrs.get("is_volume_muted") is not None:
            props.append(_make_prop("Alexa.Speaker", "muted", bool(attrs["is_volume_muted"]), time_of_sample=ts))

    elif domain == "climate":
        if attrs.get("temperature") is not None:
            props.append(
                _make_prop(
                    "Alexa.ThermostatController",
                    "targetSetpoint",
                    {"value": float(attrs["temperature"]), "scale": "CELSIUS"},
                    time_of_sample=ts,
                )
            )
        props.append(
            _make_prop(
                "Alexa.ThermostatController",
                "thermostatMode",
                _CLIMATE_HA_TO_ALEXA.get(raw_state, "HEAT"),
                time_of_sample=ts,
            )
        )
        if attrs.get("current_temperature") is not None:
            props.append(
                _make_prop(
                    "Alexa.TemperatureSensor",
                    "temperature",
                    {"value": float(attrs["current_temperature"]), "scale": "CELSIUS"},
                    time_of_sample=ts,
                )
            )

    elif domain == "cover":
        if attrs.get("current_position") is not None:
            pos = max(0, min(100, int(round(float(attrs["current_position"])))))
        else:
            pos = 100 if raw_state in ("open", "opening") else 0
        props.append(
            _make_prop("Alexa.RangeController", "rangeValue", pos, instance="Cover.Position", time_of_sample=ts)
        )

    elif domain == "lock":
        if raw_state == "locked":
            lock_val = "LOCKED"
        elif raw_state in ("unlocked", "open"):
            lock_val = "UNLOCKED"
        else:
            lock_val = "JAMMED"
        props.append(_make_prop("Alexa.LockController", "lockState", lock_val, time_of_sample=ts))

    elif domain == "alarm_control_panel":
        arm_val = _ALARM_HA_TO_ALEXA.get(raw_state, "DISARMED")
        props.append(_make_prop("Alexa.SecurityPanelController", "armState", arm_val, time_of_sample=ts))

    elif domain == "sensor":
        dev_class = attrs.get("device_class")
        try:
            num_val = float(raw_state)
        except (TypeError, ValueError):
            num_val = None
        if num_val is not None:
            if dev_class == "temperature":
                scale = "FAHRENHEIT" if attrs.get("unit_of_measurement") == "°F" else "CELSIUS"
                props.append(
                    _make_prop("Alexa.TemperatureSensor", "temperature", {"value": num_val, "scale": scale}, time_of_sample=ts)
                )
            elif dev_class in _SENSOR_RANGE_UNITS:
                props.append(
                    _make_prop(
                        "Alexa.RangeController",
                        "rangeValue",
                        round(num_val, 3),
                        instance=f"Sensor.{dev_class}",
                        time_of_sample=ts,
                    )
                )

    elif domain == "binary_sensor":
        dev_class = attrs.get("device_class")
        detected = "DETECTED" if raw_state == "on" else "NOT_DETECTED"
        if dev_class in ("door", "window", "garage_door", "opening"):
            props.append(_make_prop("Alexa.ContactSensor", "detectionState", detected, time_of_sample=ts))
        elif dev_class in ("motion", "occupancy", "presence"):
            props.append(_make_prop("Alexa.MotionSensor", "detectionState", detected, time_of_sample=ts))

    return props


def _alexa_interface(
    interface: str,
    supported_props: list[str] | None = None,
    proactive: bool = False,
    retrievable: bool = True,
    instance: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a standard Alexa v3 capability entry."""
    cap: dict[str, Any] = {
        "type": "AlexaInterface",
        "interface": interface,
        "version": "3",
    }
    if instance:
        cap["instance"] = instance
    if supported_props:
        cap["properties"] = {
            "supported": [{"name": name} for name in supported_props],
            "proactivelyReported": proactive,
            "retrievable": retrievable,
        }
    if extra:
        cap.update(extra)
    return cap


def _build_cover_capability(proactive: bool) -> dict[str, Any]:
    """Build Alexa.RangeController capability with Open/Close/Raise/Lower semantics for covers."""
    return {
        "type": "AlexaInterface",
        "interface": "Alexa.RangeController",
        "instance": "Cover.Position",
        "version": "3",
        "properties": {
            "supported": [{"name": "rangeValue"}],
            "proactivelyReported": proactive,
            "retrievable": True,
        },
        "capabilityResources": {
            "friendlyNames": [
                {"@type": "asset", "value": {"assetId": "Alexa.Setting.Opening"}},
                {"@type": "text", "value": {"text": "Position", "locale": "de-DE"}},
            ]
        },
        "configuration": {
            "supportedRange": {"minimumValue": 0, "maximumValue": 100, "precision": 1},
            "unitOfMeasure": "Alexa.Unit.Percent",
        },
        "semantics": {
            "actionMappings": [
                {
                    "@type": "ActionsToDirective",
                    "actions": ["Alexa.Actions.Close", "Alexa.Actions.Lower"],
                    "directive": {"name": "SetRangeValue", "payload": {"rangeValue": 0}},
                },
                {
                    "@type": "ActionsToDirective",
                    "actions": ["Alexa.Actions.Open", "Alexa.Actions.Raise"],
                    "directive": {"name": "SetRangeValue", "payload": {"rangeValue": 100}},
                },
            ],
            "stateMappings": [
                {"@type": "StatesToValue", "states": ["Alexa.States.Closed"], "value": 0},
                {
                    "@type": "StatesToRange",
                    "states": ["Alexa.States.Open"],
                    "range": {"minimumValue": 1, "maximumValue": 100},
                },
            ],
        },
    }


def _build_sensor_range_capability(dev_class: str, friendly_name: str, proactive: bool) -> dict[str, Any]:
    """Build a non-controllable RangeController capability for numeric sensors."""
    unit, min_v, max_v, precision = _SENSOR_RANGE_UNITS[dev_class]
    return {
        "type": "AlexaInterface",
        "interface": "Alexa.RangeController",
        "instance": f"Sensor.{dev_class}",
        "version": "3",
        "properties": {
            "supported": [{"name": "rangeValue"}],
            "proactivelyReported": proactive,
            "retrievable": True,
            "nonControllable": True,
        },
        "capabilityResources": {
            "friendlyNames": [{"@type": "text", "value": {"text": friendly_name, "locale": "de-DE"}}]
        },
        "configuration": {
            "supportedRange": {"minimumValue": min_v, "maximumValue": max_v, "precision": precision},
            "unitOfMeasure": unit,
        },
    }


def _endpoints_for_entity(
    info: EntityInfo,
    state: Any,
    automation_mode: str,
    proactive: bool,
    has_pin: bool,
) -> list[dict[str, Any]]:
    """Build zero, one, or two Alexa Discovery endpoint objects for a Home Assistant entity."""
    attrs = getattr(state, "attributes", {}) or {}
    domain = info.domain
    desc = f"{domain} ({info.area_name})" if info.area_name else f"Home Assistant {domain}"

    def make_ep(suffix: str, categories: list[str], caps: list[dict[str, Any]], name_override: str | None = None) -> dict[str, Any]:
        return {
            "endpointId": entity_id_to_endpoint_id(info.entity_id, suffix=suffix),
            "manufacturerName": "Home Assistant",
            "friendlyName": name_override or info.name,
            "description": desc,
            "displayCategories": categories,
            "cookie": {"entity_id": info.entity_id, "domain": domain},
            "capabilities": [_alexa_interface("Alexa"), *caps],
        }

    health = _alexa_interface("Alexa.EndpointHealth", ["connectivity"], proactive=proactive)

    if domain == "light":
        caps = [_alexa_interface("Alexa.PowerController", ["powerState"], proactive=proactive)]
        modes = set(attrs.get("supported_color_modes") or [])
        features = int(attrs.get("supported_features") or 0)
        if modes - {"onoff"} or attrs.get("brightness") is not None or (features & 1):
            caps.append(_alexa_interface("Alexa.BrightnessController", ["brightness"], proactive=proactive))
        if modes & {"hs", "rgb", "rgbw", "rgbww", "xy"} or attrs.get("hs_color") is not None:
            caps.append(_alexa_interface("Alexa.ColorController", ["color"], proactive=proactive))
        if "color_temp" in modes or attrs.get("color_temp_kelvin") is not None or attrs.get("color_temp") is not None:
            caps.append(_alexa_interface("Alexa.ColorTemperatureController", ["colorTemperatureInKelvin"], proactive=proactive))
        caps.append(health)
        return [make_ep("", ["LIGHT"], caps)]

    if domain in ("switch", "input_boolean"):
        return [make_ep("", ["SWITCH"], [_alexa_interface("Alexa.PowerController", ["powerState"], proactive=proactive), health])]

    if domain == "fan":
        caps = [_alexa_interface("Alexa.PowerController", ["powerState"], proactive=proactive)]
        if attrs.get("percentage") is not None:
            caps.append(_alexa_interface("Alexa.PercentageController", ["percentage"], proactive=proactive))
        caps.append(health)
        return [make_ep("", ["FAN"], caps)]

    if domain == "vacuum":
        return [make_ep("", ["VACUUM_CLEANER"], [_alexa_interface("Alexa.PowerController", ["powerState"], proactive=proactive), health])]

    if domain == "media_player":
        dev_class = attrs.get("device_class")
        category = "TV" if dev_class == "tv" else "SPEAKER"
        caps = [
            _alexa_interface("Alexa.PowerController", ["powerState"], proactive=proactive),
            _alexa_interface("Alexa.Speaker", ["volume", "muted"], proactive=proactive),
            _alexa_interface("Alexa.PlaybackController", extra={"supportedOperations": ["Play", "Pause", "Stop", "Next", "Previous"]}),
            health,
        ]
        return [make_ep("", [category], caps)]

    if domain == "climate":
        caps = [
            _alexa_interface(
                "Alexa.ThermostatController",
                ["targetSetpoint", "thermostatMode"],
                proactive=proactive,
                extra={"configuration": {"supportedModes": ["HEAT", "COOL", "AUTO", "OFF"], "supportsScheduling": False}},
            ),
            _alexa_interface("Alexa.TemperatureSensor", ["temperature"], proactive=proactive),
            health,
        ]
        return [make_ep("", ["THERMOSTAT"], caps)]

    if domain == "cover":
        category = "GARAGE_DOOR" if attrs.get("device_class") == "garage" else "EXTERIOR_BLIND"
        return [make_ep("", [category], [_build_cover_capability(proactive), health])]

    if domain == "lock":
        return [make_ep("", ["SMARTLOCK"], [_alexa_interface("Alexa.LockController", ["lockState"], proactive=proactive), health])]

    if domain == "alarm_control_panel":
        extra_sec: dict[str, Any] = {
            "configuration": {
                "supportedArmStates": [
                    {"value": "ARMED_AWAY"},
                    {"value": "ARMED_STAY"},
                    {"value": "ARMED_NIGHT"},
                    {"value": "DISARMED"},
                ],
                **(
                    {"supportedAuthorizationTypes": [{"type": "FOUR_DIGIT_PIN"}]}
                    if has_pin
                    else {}
                ),
            }
        }
        return [
            make_ep(
                "",
                ["SECURITY_PANEL"],
                [_alexa_interface("Alexa.SecurityPanelController", ["armState"], proactive=proactive, extra=extra_sec), health],
            )
        ]

    if domain in ("scene", "script"):
        return [make_ep("", ["SCENE_TRIGGER"], [_alexa_interface("Alexa.SceneController", retrievable=False, extra={"supportsDeactivation": False})])]

    if domain == "automation":
        endpoints: list[dict[str, Any]] = []
        if automation_mode in ("switch", "both"):
            endpoints.append(
                make_ep("", ["SWITCH"], [_alexa_interface("Alexa.PowerController", ["powerState"], proactive=proactive), health])
            )
        if automation_mode == "scene":
            endpoints.append(
                make_ep("", ["SCENE_TRIGGER"], [_alexa_interface("Alexa.SceneController", retrievable=False, extra={"supportsDeactivation": False})])
            )
        elif automation_mode == "both":
            endpoints.append(
                make_ep(
                    AUTOMATION_TRIGGER_SUFFIX,
                    ["SCENE_TRIGGER"],
                    [_alexa_interface("Alexa.SceneController", retrievable=False, extra={"supportsDeactivation": False})],
                    name_override=f"{info.name} (Trigger)",
                )
            )
        return endpoints

    if domain == "sensor":
        dev_class = attrs.get("device_class")
        if dev_class == "temperature":
            return [make_ep("", ["TEMPERATURE_SENSOR"], [_alexa_interface("Alexa.TemperatureSensor", ["temperature"], proactive=proactive), health])]
        if dev_class in _SENSOR_RANGE_UNITS:
            return [make_ep("", ["OTHER"], [_build_sensor_range_capability(dev_class, info.name, proactive), health])]
        return []

    if domain == "binary_sensor":
        dev_class = attrs.get("device_class")
        if dev_class in ("door", "window", "garage_door", "opening"):
            return [make_ep("", ["CONTACT_SENSOR"], [_alexa_interface("Alexa.ContactSensor", ["detectionState"], proactive=proactive), health])]
        if dev_class in ("motion", "occupancy", "presence"):
            return [make_ep("", ["MOTION_SENSOR"], [_alexa_interface("Alexa.MotionSensor", ["detectionState"], proactive=proactive), health])]
        return []

    return []


class SmartHomeHandler:
    """Handle Alexa Smart Home Skill v3 directives."""

    def __init__(
        self,
        hass: Any,
        config_entry: Any,
        resolver: EntityResolver,
        pin_guard: PinGuard,
        proactive: Any = None,
    ) -> None:
        self.hass = hass
        self.config_entry = config_entry
        self.resolver = resolver
        self.pin_guard = pin_guard
        self.proactive = proactive

    def _merged_config(self) -> dict[str, Any]:
        return {**(self.config_entry.data or {}), **(self.config_entry.options or {})}

    def _error_response(
        self,
        error_type: str,
        message: str,
        correlation_token: str | None = None,
        endpoint_id: str | None = None,
    ) -> dict[str, Any]:
        header: dict[str, Any] = {
            "namespace": "Alexa",
            "name": "ErrorResponse",
            "messageId": str(uuid.uuid4()),
            "payloadVersion": "3",
        }
        if correlation_token:
            header["correlationToken"] = correlation_token
        event: dict[str, Any] = {
            "header": header,
            "payload": {"type": error_type, "message": message},
        }
        if endpoint_id:
            event["endpoint"] = {"endpointId": endpoint_id}
        return {"event": event}

    def _check_sensitive_policy(
        self,
        entity_id: str,
        action: str,
        correlation_token: str | None,
        endpoint_id: str,
        auth_pin: str | None = None,
        action_value: float | int | None = None,
    ) -> dict[str, Any] | None:
        """Enforce PIN / sensitive-action policies for Smart Home directives."""
        cfg = self._merged_config()
        protected_domains = set(cfg.get(CONF_PROTECTED_DOMAINS, DEFAULT_PROTECTED_DOMAINS))
        protected_entities = set(cfg.get(CONF_PROTECTED_ENTITIES, []))
        only_sensitive = bool(cfg.get(CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS, True))

        if not is_action_sensitive(
            entity_id=entity_id,
            action=action,
            protected_domains=protected_domains,
            protected_entities=protected_entities,
            only_sensitive_actions=only_sensitive,
            action_value=action_value,
        ):
            return None

        pin_hash = cfg.get(CONF_PIN_HASH) or ""
        policy = cfg.get(CONF_SMART_HOME_SENSITIVE_POLICY, DEFAULT_SMART_HOME_SENSITIVE_POLICY)

        if policy == "allow":
            return None

        if policy == "block":
            return self._error_response(
                "NOT_SUPPORTED_IN_CURRENT_MODE",
                "This sensitive action is blocked via Smart Home directives. Use the Custom Skill with PIN.",
                correlation_token,
                endpoint_id,
            )

        # policy == "allow_with_pin"
        if not pin_hash:
            return None

        if auth_pin is None:
            return self._error_response(
                "NOT_SUPPORTED_IN_CURRENT_MODE",
                "This action requires a PIN via the Custom Skill.",
                correlation_token,
                endpoint_id,
            )

        locked, remaining_sec = self.pin_guard.is_locked_out()
        if locked:
            return self._error_response(
                "ENDPOINT_BUSY",
                f"PIN entry is locked for {remaining_sec} seconds.",
                correlation_token,
                endpoint_id,
            )

        valid, _rem, just_locked = self.pin_guard.check_pin(str(auth_pin), pin_hash)
        if valid:
            return None

        if just_locked:
            self.hass.bus.async_fire(
                EVENT_PIN_LOCKOUT,
                {"source": "smart_home", "entity_id": entity_id, "lockout_seconds": self.pin_guard.lockout_seconds},
            )
        return self._error_response(
            "INVALID_AUTHORIZATION_CREDENTIAL",
            "Invalid PIN provided.",
            correlation_token,
            endpoint_id,
        )

    def build_discovery_endpoints(self) -> list[dict[str, Any]]:
        """Generate all Alexa Discovery endpoints according to current configuration."""
        cfg = self._merged_config()
        automation_mode = cfg.get(CONF_AUTOMATION_EXPOSURE_MODE, DEFAULT_AUTOMATION_EXPOSURE_MODE)
        proactive = bool(cfg.get(CONF_PROACTIVE_ENABLED, DEFAULT_PROACTIVE_ENABLED))
        has_pin = bool(cfg.get(CONF_PIN_HASH))

        endpoints: list[dict[str, Any]] = []
        for info in self.resolver.list_entities():
            state = self.hass.states.get(info.entity_id)
            if state is None:
                continue
            endpoints.extend(_endpoints_for_entity(info, state, automation_mode, proactive, has_pin))
        return endpoints

    async def async_handle_directive(self, envelope: dict[str, Any], context: Any = None) -> dict[str, Any]:
        """Dispatch an incoming Alexa Smart Home v3 directive."""
        directive = envelope.get("directive")
        if not isinstance(directive, dict):
            return self._error_response("INVALID_DIRECTIVE", "Missing directive object")

        header = directive.get("header") or {}
        namespace = header.get("namespace", "")
        name = header.get("name", "")
        correlation_token = header.get("correlationToken")
        payload = directive.get("payload") or {}

        # 1. Discovery
        if namespace == "Alexa.Discovery" and name == "Discover":
            return {
                "event": {
                    "header": {
                        "namespace": "Alexa.Discovery",
                        "name": "Discover.Response",
                        "messageId": str(uuid.uuid4()),
                        "payloadVersion": "3",
                    },
                    "payload": {"endpoints": self.build_discovery_endpoints()},
                }
            }

        # 2. Proactive Authorization AcceptGrant
        if namespace == "Alexa.Authorization" and name == "AcceptGrant":
            grant_code = (payload.get("grant") or {}).get("code", "")
            ok = True
            if self.proactive is not None and grant_code:
                ok = await self.proactive.async_accept_grant(grant_code)
            if not ok:
                return {
                    "event": {
                        "header": {
                            "namespace": "Alexa.Authorization",
                            "name": "AcceptGrant.ErrorResponse",
                            "messageId": str(uuid.uuid4()),
                            "payloadVersion": "3",
                        },
                        "payload": {
                            "type": "ACCEPT_GRANT_FAILED",
                            "message": "Failed to exchange LWA authorization grant code.",
                        },
                    }
                }
            return {
                "event": {
                    "header": {
                        "namespace": "Alexa.Authorization",
                        "name": "AcceptGrant.Response",
                        "messageId": str(uuid.uuid4()),
                        "payloadVersion": "3",
                    },
                    "payload": {},
                }
            }

        # Endpoint-scoped directives
        endpoint = directive.get("endpoint") or {}
        endpoint_id = endpoint.get("endpointId", "")
        if not endpoint_id:
            return self._error_response("INVALID_DIRECTIVE", "Missing endpointId", correlation_token)

        entity_id, suffix = endpoint_id_to_entity_id(endpoint_id)
        if not self.resolver.is_entity_exposed(entity_id):
            return self._error_response("NO_SUCH_ENDPOINT", f"Endpoint {endpoint_id} is not exposed", correlation_token, endpoint_id)

        state = self.hass.states.get(entity_id)
        if state is None:
            return self._error_response("NO_SUCH_ENDPOINT", f"Entity {entity_id} not found", correlation_token, endpoint_id)
        if state.state == "unavailable":
            return self._error_response("ENDPOINT_UNREACHABLE", f"Entity {entity_id} is unavailable", correlation_token, endpoint_id)

        # 3. ReportState
        if namespace == "Alexa" and name == "ReportState":
            return {
                "event": {
                    "header": {
                        "namespace": "Alexa",
                        "name": "StateReport",
                        "messageId": str(uuid.uuid4()),
                        "correlationToken": correlation_token,
                        "payloadVersion": "3",
                    },
                    "endpoint": {"endpointId": endpoint_id},
                    "payload": {},
                },
                "context": {"properties": get_endpoint_properties(state, suffix=suffix)},
            }

        # 4. Control directives
        err = await self._execute_control(
            namespace=namespace,
            name=name,
            entity_id=entity_id,
            suffix=suffix,
            state=state,
            payload=payload,
            endpoint_id=endpoint_id,
            correlation_token=correlation_token,
            context=context,
        )
        if err is not None:
            return err

        updated_state = self.hass.states.get(entity_id) or state
        resp_event: dict[str, Any] = {
            "header": {
                "namespace": "Alexa",
                "name": "Response",
                "messageId": str(uuid.uuid4()),
                "payloadVersion": "3",
            },
            "endpoint": {"endpointId": endpoint_id},
            "payload": {},
        }
        if correlation_token:
            resp_event["header"]["correlationToken"] = correlation_token

        return {
            "event": resp_event,
            "context": {"properties": get_endpoint_properties(updated_state, suffix=suffix)},
        }

    async def _execute_control(
        self,
        namespace: str,
        name: str,
        entity_id: str,
        suffix: str,
        state: Any,
        payload: dict[str, Any],
        endpoint_id: str,
        correlation_token: str | None,
        context: Any,
    ) -> dict[str, Any] | None:
        """Execute a Smart Home control directive; returns an ErrorResponse dict or None on success."""
        domain = entity_id.split(".", 1)[0]
        attrs = getattr(state, "attributes", {}) or {}
        cfg = self._merged_config()
        automation_mode = cfg.get(CONF_AUTOMATION_EXPOSURE_MODE, DEFAULT_AUTOMATION_EXPOSURE_MODE)

        # PowerController
        if namespace == "Alexa.PowerController" and name in ("TurnOn", "TurnOff"):
            action = "turn_on" if name == "TurnOn" else "turn_off"
            policy_err = self._check_sensitive_policy(entity_id, action, correlation_token, endpoint_id)
            if policy_err:
                return policy_err

            if domain == "vacuum":
                svc = "start" if name == "TurnOn" else "return_to_base"
                await self.hass.services.async_call("vacuum", svc, {"entity_id": entity_id}, blocking=True, context=context)
                return None

            svc_domain = domain if domain in ("light", "switch", "input_boolean", "fan", "media_player", "automation") else "homeassistant"
            await self.hass.services.async_call(svc_domain, action, {"entity_id": entity_id}, blocking=True, context=context)
            return None

        # BrightnessController
        if namespace == "Alexa.BrightnessController":
            if name == "SetBrightness":
                pct = max(0, min(100, int(payload.get("brightness", 100))))
                await self.hass.services.async_call(
                    "light", "turn_on", {"entity_id": entity_id, "brightness_pct": pct}, blocking=True, context=context
                )
                return None
            if name == "AdjustBrightness":
                delta = int(payload.get("brightnessDelta", 0))
                current_pct = round(float(attrs.get("brightness", 0)) / 255.0 * 100.0)
                new_pct = max(0, min(100, current_pct + delta))
                if new_pct == 0:
                    await self.hass.services.async_call("light", "turn_off", {"entity_id": entity_id}, blocking=True, context=context)
                else:
                    await self.hass.services.async_call(
                        "light", "turn_on", {"entity_id": entity_id, "brightness_pct": new_pct}, blocking=True, context=context
                    )
                return None

        # ColorController
        if namespace == "Alexa.ColorController" and name == "SetColor":
            color = payload.get("color") or {}
            hue = float(color.get("hue", 0.0))
            sat_pct = max(0.0, min(100.0, float(color.get("saturation", 1.0)) * 100.0))
            bright_pct = max(1, min(100, round(float(color.get("brightness", 1.0)) * 100.0)))
            await self.hass.services.async_call(
                "light",
                "turn_on",
                {"entity_id": entity_id, "hs_color": [hue, sat_pct], "brightness_pct": bright_pct},
                blocking=True,
                context=context,
            )
            return None

        # ColorTemperatureController
        if namespace == "Alexa.ColorTemperatureController":
            if name == "SetColorTemperature":
                kelvin = int(payload.get("colorTemperatureInKelvin", 3000))
                await self.hass.services.async_call(
                    "light", "turn_on", {"entity_id": entity_id, "color_temp_kelvin": kelvin}, blocking=True, context=context
                )
                return None
            if name in ("IncreaseColorTemperature", "DecreaseColorTemperature"):
                cur_k = _color_temp_kelvin_from_attrs(attrs) or 3500
                step = 500 if name == "IncreaseColorTemperature" else -500
                new_k = max(2000, min(6500, cur_k + step))
                await self.hass.services.async_call(
                    "light", "turn_on", {"entity_id": entity_id, "color_temp_kelvin": new_k}, blocking=True, context=context
                )
                return None

        # ThermostatController
        if namespace == "Alexa.ThermostatController":
            if name == "SetTargetTemperature":
                target = payload.get("targetSetpoint") or {}
                val = float(target.get("value", 20.0))
                await self.hass.services.async_call(
                    "climate", "set_temperature", {"entity_id": entity_id, "temperature": val}, blocking=True, context=context
                )
                return None
            if name == "AdjustTargetTemperature":
                delta = float((payload.get("targetSetpointDelta") or {}).get("value", 0.0))
                cur = float(attrs.get("temperature", 20.0))
                await self.hass.services.async_call(
                    "climate", "set_temperature", {"entity_id": entity_id, "temperature": round(cur + delta, 1)}, blocking=True, context=context
                )
                return None
            if name == "SetThermostatMode":
                mode_val = (payload.get("thermostatMode") or {}).get("value", "HEAT")
                ha_mode = _CLIMATE_ALEXA_TO_HA.get(mode_val, "heat")
                await self.hass.services.async_call(
                    "climate", "set_hvac_mode", {"entity_id": entity_id, "hvac_mode": ha_mode}, blocking=True, context=context
                )
                return None

        # RangeController (Covers)
        if namespace == "Alexa.RangeController" and domain == "cover":
            if name == "SetRangeValue":
                pos = max(0, min(100, int(round(float(payload.get("rangeValue", 0))))))
                policy_err = self._check_sensitive_policy(entity_id, "set_position", correlation_token, endpoint_id, action_value=pos)
                if policy_err:
                    return policy_err
                await self.hass.services.async_call(
                    "cover", "set_cover_position", {"entity_id": entity_id, "position": pos}, blocking=True, context=context
                )
                return None
            if name == "AdjustRangeValue":
                delta = int(round(float(payload.get("rangeValueDelta", 0))))
                cur_pos = int(round(float(attrs.get("current_position", 100 if state.state == "open" else 0))))
                new_pos = max(0, min(100, cur_pos + delta))
                policy_err = self._check_sensitive_policy(entity_id, "set_position", correlation_token, endpoint_id, action_value=new_pos)
                if policy_err:
                    return policy_err
                await self.hass.services.async_call(
                    "cover", "set_cover_position", {"entity_id": entity_id, "position": new_pos}, blocking=True, context=context
                )
                return None

        # PercentageController (Fan)
        if namespace == "Alexa.PercentageController" and domain == "fan":
            if name == "SetPercentage":
                pct = max(0, min(100, int(round(float(payload.get("percentage", 0))))))
                await self.hass.services.async_call(
                    "fan", "set_percentage", {"entity_id": entity_id, "percentage": pct}, blocking=True, context=context
                )
                return None
            if name == "AdjustPercentage":
                delta = int(round(float(payload.get("percentageDelta", 0))))
                cur = int(round(float(attrs.get("percentage", 0))))
                new_pct = max(0, min(100, cur + delta))
                await self.hass.services.async_call(
                    "fan", "set_percentage", {"entity_id": entity_id, "percentage": new_pct}, blocking=True, context=context
                )
                return None

        # LockController
        if namespace == "Alexa.LockController" and domain == "lock":
            if name == "Lock":
                policy_err = self._check_sensitive_policy(entity_id, "lock", correlation_token, endpoint_id)
                if policy_err:
                    return policy_err
                await self.hass.services.async_call("lock", "lock", {"entity_id": entity_id}, blocking=True, context=context)
                return None
            if name == "Unlock":
                policy_err = self._check_sensitive_policy(entity_id, "unlock", correlation_token, endpoint_id)
                if policy_err:
                    return policy_err
                await self.hass.services.async_call("lock", "unlock", {"entity_id": entity_id}, blocking=True, context=context)
                return None

        # SecurityPanelController
        if namespace == "Alexa.SecurityPanelController" and domain == "alarm_control_panel":
            if name == "Arm":
                arm_state = payload.get("armState", "ARMED_AWAY")
                svc = _ALARM_ALEXA_TO_HA.get(arm_state, "alarm_arm_away")
                action_name = svc.replace("alarm_", "")
                policy_err = self._check_sensitive_policy(entity_id, action_name, correlation_token, endpoint_id)
                if policy_err:
                    return policy_err
                await self.hass.services.async_call("alarm_control_panel", svc, {"entity_id": entity_id}, blocking=True, context=context)
                return None
            if name == "Disarm":
                auth = payload.get("authorization") or {}
                pin = auth.get("value")
                policy_err = self._check_sensitive_policy(entity_id, "disarm", correlation_token, endpoint_id, auth_pin=pin)
                if policy_err:
                    return policy_err
                svc_data: dict[str, Any] = {"entity_id": entity_id}
                if pin:
                    svc_data["code"] = str(pin)
                await self.hass.services.async_call("alarm_control_panel", "alarm_disarm", svc_data, blocking=True, context=context)
                return None

        # SceneController (Scene / Script / Automation trigger)
        if namespace == "Alexa.SceneController" and name == "Activate":
            policy_err = self._check_sensitive_policy(entity_id, "trigger", correlation_token, endpoint_id)
            if policy_err:
                return policy_err
            if domain == "automation" and (suffix == AUTOMATION_TRIGGER_SUFFIX or automation_mode == "scene"):
                await self.hass.services.async_call("automation", "trigger", {"entity_id": entity_id}, blocking=True, context=context)
                return None
            if domain in ("scene", "script"):
                await self.hass.services.async_call(domain, "turn_on", {"entity_id": entity_id}, blocking=True, context=context)
                return None

        # Speaker
        if namespace == "Alexa.Speaker" and domain == "media_player":
            if name == "SetVolume":
                vol = max(0, min(100, int(round(float(payload.get("volume", 50)))))) / 100.0
                await self.hass.services.async_call(
                    "media_player", "volume_set", {"entity_id": entity_id, "volume_level": vol}, blocking=True, context=context
                )
                return None
            if name == "AdjustVolume":
                delta = int(round(float(payload.get("volume", 0)))) / 100.0
                cur = float(attrs.get("volume_level", 0.5))
                new_vol = max(0.0, min(1.0, cur + delta))
                await self.hass.services.async_call(
                    "media_player", "volume_set", {"entity_id": entity_id, "volume_level": round(new_vol, 2)}, blocking=True, context=context
                )
                return None
            if name == "SetMute":
                muted = bool(payload.get("mute", False))
                await self.hass.services.async_call(
                    "media_player", "volume_mute", {"entity_id": entity_id, "is_volume_muted": muted}, blocking=True, context=context
                )
                return None

        # PlaybackController
        if namespace == "Alexa.PlaybackController" and domain == "media_player":
            op_map = {
                "Play": "media_play",
                "Pause": "media_pause",
                "Stop": "media_stop",
                "Next": "media_next_track",
                "Previous": "media_previous_track",
            }
            if name in op_map:
                await self.hass.services.async_call("media_player", op_map[name], {"entity_id": entity_id}, blocking=True, context=context)
                return None

        return self._error_response(
            "INVALID_DIRECTIVE",
            f"Unsupported directive {namespace}/{name} for {entity_id}",
            correlation_token,
            endpoint_id,
        )
