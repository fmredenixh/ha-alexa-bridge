"""Constants and shared helpers for the HA Alexa Bridge integration."""

from __future__ import annotations

DOMAIN = "alexa_bridge"
VERSION = "1.0.0"

# Configuration keys
CONF_LOCALE = "locale"
CONF_ALLOWED_SKILL_IDS = "allowed_skill_ids"
CONF_EXPOSED_DOMAINS = "exposed_domains"
CONF_INCLUDE_ENTITIES = "include_entities"
CONF_EXCLUDE_ENTITIES = "exclude_entities"
CONF_AUTOMATION_EXPOSURE_MODE = "automation_exposure_mode"
CONF_STATISTIC_ALIASES = "statistic_aliases"

# Security / PIN keys
CONF_PIN_HASH = "pin_hash"
CONF_PIN_MAX_ATTEMPTS = "pin_max_attempts"
CONF_PIN_LOCKOUT_SECONDS = "pin_lockout_seconds"
CONF_PROTECTED_DOMAINS = "protected_domains"
CONF_PROTECTED_ENTITIES = "protected_entities"
CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS = "pin_only_for_sensitive_actions"
CONF_SMART_HOME_SENSITIVE_POLICY = "smart_home_sensitive_policy"
CONF_SESSION_SECRET = "session_secret"

# Assist / Conversation keys
CONF_ENABLE_ASSIST_FALLBACK = "enable_assist_fallback"
CONF_ASSIST_AGENT_ID = "assist_agent_id"

# Proactive State Updates / LWA keys
CONF_PROACTIVE_ENABLED = "proactive_enabled"
CONF_ALEXA_REGION = "alexa_region"
CONF_LWA_CLIENT_ID = "lwa_client_id"
CONF_LWA_CLIENT_SECRET = "lwa_client_secret"

# Defaults
DEFAULT_LOCALE = "de-DE"
DEFAULT_EXPOSED_DOMAINS: list[str] = [
    "light",
    "switch",
    "climate",
    "cover",
    "lock",
    "alarm_control_panel",
    "fan",
    "media_player",
    "scene",
    "script",
    "automation",
    "sensor",
    "binary_sensor",
    "input_boolean",
    "vacuum",
]
DEFAULT_AUTOMATION_EXPOSURE_MODE = "scene"
AUTOMATION_EXPOSURE_MODES = ("scene", "switch", "both")

DEFAULT_PIN_MAX_ATTEMPTS = 3
DEFAULT_PIN_LOCKOUT_SECONDS = 300
DEFAULT_PROTECTED_DOMAINS: list[str] = ["lock", "alarm_control_panel"]
DEFAULT_PIN_ONLY_FOR_SENSITIVE_ACTIONS = True
DEFAULT_SMART_HOME_SENSITIVE_POLICY = "allow_with_pin"
SMART_HOME_SENSITIVE_POLICIES = ("block", "allow_with_pin", "allow")

DEFAULT_ENABLE_ASSIST_FALLBACK = True
DEFAULT_PROACTIVE_ENABLED = False
DEFAULT_ALEXA_REGION = "eu"

ALEXA_EVENT_GATEWAY_URLS: dict[str, str] = {
    "eu": "https://api.eu.amazonalexa.com/v3/events",
    "na": "https://api.amazonalexa.com/v3/events",
    "fe": "https://api.fe.amazonalexa.com/v3/events",
}
LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"

EVENT_PIN_LOCKOUT = "alexa_bridge_pin_lockout"

AUTOMATION_TRIGGER_SUFFIX = "#trigger"


def entity_id_to_endpoint_id(entity_id: str, suffix: str = "") -> str:
    """Convert a Home Assistant entity_id into an Alexa-safe endpointId."""
    base = entity_id.replace(".", "#")
    return f"{base}{suffix}" if suffix else base


def endpoint_id_to_entity_id(endpoint_id: str) -> tuple[str, str]:
    """Convert an Alexa endpointId back into (entity_id, suffix)."""
    if endpoint_id.endswith(AUTOMATION_TRIGGER_SUFFIX):
        raw = endpoint_id[: -len(AUTOMATION_TRIGGER_SUFFIX)]
        return raw.replace("#", ".", 1), AUTOMATION_TRIGGER_SUFFIX
    return endpoint_id.replace("#", ".", 1), ""
