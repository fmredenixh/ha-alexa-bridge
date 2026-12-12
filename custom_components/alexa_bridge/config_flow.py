"""Config flow and options flow for the HA Alexa Bridge integration."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    AUTOMATION_EXPOSURE_MODES,
    CONF_ALEXA_REGION,
    CONF_ALLOWED_SKILL_IDS,
    CONF_ASSIST_AGENT_ID,
    CONF_AUTOMATION_EXPOSURE_MODE,
    CONF_ENABLE_ASSIST_FALLBACK,
    CONF_EXCLUDE_ENTITIES,
    CONF_EXPOSED_DOMAINS,
    CONF_INCLUDE_ENTITIES,
    CONF_LOCALE,
    CONF_LWA_CLIENT_ID,
    CONF_LWA_CLIENT_SECRET,
    CONF_PIN_HASH,
    CONF_PIN_LOCKOUT_SECONDS,
    CONF_PIN_MAX_ATTEMPTS,
    CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS,
    CONF_PROACTIVE_ENABLED,
    CONF_PROTECTED_DOMAINS,
    CONF_PROTECTED_ENTITIES,
    CONF_SESSION_SECRET,
    CONF_SMART_HOME_SENSITIVE_POLICY,
    CONF_STATISTIC_ALIASES,
    DEFAULT_ALEXA_REGION,
    DEFAULT_AUTOMATION_EXPOSURE_MODE,
    DEFAULT_ENABLE_ASSIST_FALLBACK,
    DEFAULT_EXPOSED_DOMAINS,
    DEFAULT_LOCALE,
    DEFAULT_PIN_LOCKOUT_SECONDS,
    DEFAULT_PIN_MAX_ATTEMPTS,
    DEFAULT_PIN_ONLY_FOR_SENSITIVE_ACTIONS,
    DEFAULT_PROACTIVE_ENABLED,
    DEFAULT_PROTECTED_DOMAINS,
    DEFAULT_SMART_HOME_SENSITIVE_POLICY,
    DOMAIN,
    SMART_HOME_SENSITIVE_POLICIES,
)
from .security import hash_pin, is_valid_pin_format


def parse_statistic_aliases(raw_text: str) -> dict[str, str]:
    """Parse multiline 'alias=sensor.entity_id' definitions into a dictionary."""
    aliases: dict[str, str] = {}
    for line in (raw_text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise ValueError(f"Missing '=' in line: {stripped}")
        alias, entity_id = (part.strip() for part in stripped.split("=", 1))
        if not alias or "." not in entity_id:
            raise ValueError(f"Invalid alias or entity_id in line: {stripped}")
        aliases[alias] = entity_id
    return aliases


def format_statistic_aliases(aliases: dict[str, str] | None) -> str:
    """Format a statistic aliases dict as editable multiline text."""
    if not aliases:
        return ""
    return "\n".join(f"{k}={v}" for k, v in sorted(aliases.items()))


def parse_skill_ids(raw_text: str) -> list[str]:
    """Parse comma- or newline-separated Alexa Skill IDs."""
    items: list[str] = []
    for chunk in (raw_text or "").replace(",", "\n").splitlines():
        cleaned = chunk.strip()
        if cleaned:
            items.append(cleaned)
    return items


class AlexaBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle initial setup of HA Alexa Bridge."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        """Handle the initial configuration step."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors: dict[str, str] = {}
        if user_input is not None:
            initial_pin = (user_input.get("initial_pin") or "").strip()
            if initial_pin and not is_valid_pin_format(initial_pin):
                errors["initial_pin"] = "invalid_pin"
            else:
                data: dict[str, Any] = {
                    CONF_LOCALE: user_input[CONF_LOCALE],
                    CONF_EXPOSED_DOMAINS: user_input[CONF_EXPOSED_DOMAINS],
                    CONF_AUTOMATION_EXPOSURE_MODE: user_input[CONF_AUTOMATION_EXPOSURE_MODE],
                    CONF_ENABLE_ASSIST_FALLBACK: user_input[CONF_ENABLE_ASSIST_FALLBACK],
                    CONF_SESSION_SECRET: secrets.token_hex(32),
                    CONF_PROTECTED_DOMAINS: list(DEFAULT_PROTECTED_DOMAINS),
                    CONF_PIN_MAX_ATTEMPTS: DEFAULT_PIN_MAX_ATTEMPTS,
                    CONF_PIN_LOCKOUT_SECONDS: DEFAULT_PIN_LOCKOUT_SECONDS,
                    CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS: DEFAULT_PIN_ONLY_FOR_SENSITIVE_ACTIONS,
                    CONF_SMART_HOME_SENSITIVE_POLICY: DEFAULT_SMART_HOME_SENSITIVE_POLICY,
                    CONF_PROACTIVE_ENABLED: DEFAULT_PROACTIVE_ENABLED,
                    CONF_ALEXA_REGION: DEFAULT_ALEXA_REGION,
                }
                if initial_pin:
                    data[CONF_PIN_HASH] = hash_pin(initial_pin)
                return self.async_create_entry(title="HA Alexa Bridge", data=data)

        schema = vol.Schema(
            {
                vol.Required(CONF_LOCALE, default=DEFAULT_LOCALE): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="de-DE", label="Deutsch (de-DE)"),
                            selector.SelectOptionDict(value="en-US", label="English (en-US)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_EXPOSED_DOMAINS, default=list(DEFAULT_EXPOSED_DOMAINS)): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(DEFAULT_EXPOSED_DOMAINS),
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    CONF_AUTOMATION_EXPOSURE_MODE,
                    default=DEFAULT_AUTOMATION_EXPOSURE_MODE,
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(AUTOMATION_EXPOSURE_MODES),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_ENABLE_ASSIST_FALLBACK, default=DEFAULT_ENABLE_ASSIST_FALLBACK): bool,
                vol.Optional("initial_pin", default=""): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> AlexaBridgeOptionsFlow:
        """Create the options flow handler."""
        return AlexaBridgeOptionsFlow()


class AlexaBridgeOptionsFlow(config_entries.OptionsFlow):
    """Multi-section options flow for HA Alexa Bridge."""

    def _current(self) -> dict[str, Any]:
        return {**(self.config_entry.data or {}), **(self.config_entry.options or {})}

    def _save_merged(self, updates: dict[str, Any]) -> Any:
        merged_options = {**(self.config_entry.options or {}), **updates}
        return self.async_create_entry(title="", data=merged_options)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        """Display the main options menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["entities", "security", "assist", "proactive"],
        )

    async def async_step_entities(self, user_input: dict[str, Any] | None = None) -> Any:
        """Configure exposed domains, entity overrides, automation mode, and statistic aliases."""
        cur = self._current()
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                aliases = parse_statistic_aliases(user_input.get("statistic_aliases_text", ""))
            except ValueError:
                errors["statistic_aliases_text"] = "invalid_alias_format"
            else:
                return self._save_merged(
                    {
                        CONF_EXPOSED_DOMAINS: user_input[CONF_EXPOSED_DOMAINS],
                        CONF_INCLUDE_ENTITIES: user_input.get(CONF_INCLUDE_ENTITIES, []),
                        CONF_EXCLUDE_ENTITIES: user_input.get(CONF_EXCLUDE_ENTITIES, []),
                        CONF_AUTOMATION_EXPOSURE_MODE: user_input[CONF_AUTOMATION_EXPOSURE_MODE],
                        CONF_STATISTIC_ALIASES: aliases,
                    }
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_EXPOSED_DOMAINS,
                    default=cur.get(CONF_EXPOSED_DOMAINS, list(DEFAULT_EXPOSED_DOMAINS)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(DEFAULT_EXPOSED_DOMAINS),
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_INCLUDE_ENTITIES,
                    default=cur.get(CONF_INCLUDE_ENTITIES, []),
                ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
                vol.Optional(
                    CONF_EXCLUDE_ENTITIES,
                    default=cur.get(CONF_EXCLUDE_ENTITIES, []),
                ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
                vol.Required(
                    CONF_AUTOMATION_EXPOSURE_MODE,
                    default=cur.get(CONF_AUTOMATION_EXPOSURE_MODE, DEFAULT_AUTOMATION_EXPOSURE_MODE),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(AUTOMATION_EXPOSURE_MODES),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    "statistic_aliases_text",
                    default=format_statistic_aliases(cur.get(CONF_STATISTIC_ALIASES)),
                ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(step_id="entities", data_schema=schema, errors=errors)

    async def async_step_security(self, user_input: dict[str, Any] | None = None) -> Any:
        """Configure PIN protection, lockout thresholds, protected entities, and Skill ID allowlist."""
        cur = self._current()
        errors: dict[str, str] = {}

        if user_input is not None:
            new_pin = (user_input.get("new_pin") or "").strip()
            clear_pin = bool(user_input.get("clear_pin", False))
            if new_pin and not is_valid_pin_format(new_pin):
                errors["new_pin"] = "invalid_pin"
            else:
                updates: dict[str, Any] = {
                    CONF_PIN_MAX_ATTEMPTS: int(user_input[CONF_PIN_MAX_ATTEMPTS]),
                    CONF_PIN_LOCKOUT_SECONDS: int(user_input[CONF_PIN_LOCKOUT_SECONDS]),
                    CONF_PROTECTED_DOMAINS: user_input.get(CONF_PROTECTED_DOMAINS, []),
                    CONF_PROTECTED_ENTITIES: user_input.get(CONF_PROTECTED_ENTITIES, []),
                    CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS: bool(user_input[CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS]),
                    CONF_SMART_HOME_SENSITIVE_POLICY: user_input[CONF_SMART_HOME_SENSITIVE_POLICY],
                    CONF_ALLOWED_SKILL_IDS: parse_skill_ids(user_input.get("allowed_skill_ids_text", "")),
                }
                if clear_pin:
                    updates[CONF_PIN_HASH] = ""
                elif new_pin:
                    updates[CONF_PIN_HASH] = hash_pin(new_pin)
                elif CONF_PIN_HASH in cur:
                    updates[CONF_PIN_HASH] = cur[CONF_PIN_HASH]
                return self._save_merged(updates)

        schema = vol.Schema(
            {
                vol.Optional("new_pin", default=""): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                ),
                vol.Optional("clear_pin", default=False): bool,
                vol.Required(
                    CONF_PIN_MAX_ATTEMPTS,
                    default=int(cur.get(CONF_PIN_MAX_ATTEMPTS, DEFAULT_PIN_MAX_ATTEMPTS)),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=10, step=1, mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Required(
                    CONF_PIN_LOCKOUT_SECONDS,
                    default=int(cur.get(CONF_PIN_LOCKOUT_SECONDS, DEFAULT_PIN_LOCKOUT_SECONDS)),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=30, max=3600, step=30, mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_PROTECTED_DOMAINS,
                    default=cur.get(CONF_PROTECTED_DOMAINS, list(DEFAULT_PROTECTED_DOMAINS)),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(DEFAULT_EXPOSED_DOMAINS),
                        multiple=True,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_PROTECTED_ENTITIES,
                    default=cur.get(CONF_PROTECTED_ENTITIES, []),
                ): selector.EntitySelector(selector.EntitySelectorConfig(multiple=True)),
                vol.Required(
                    CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS,
                    default=bool(cur.get(CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS, DEFAULT_PIN_ONLY_FOR_SENSITIVE_ACTIONS)),
                ): bool,
                vol.Required(
                    CONF_SMART_HOME_SENSITIVE_POLICY,
                    default=cur.get(CONF_SMART_HOME_SENSITIVE_POLICY, DEFAULT_SMART_HOME_SENSITIVE_POLICY),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(SMART_HOME_SENSITIVE_POLICIES),
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    "allowed_skill_ids_text",
                    default="\n".join(cur.get(CONF_ALLOWED_SKILL_IDS, [])),
                ): selector.TextSelector(selector.TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(step_id="security", data_schema=schema, errors=errors)

    async def async_step_assist(self, user_input: dict[str, Any] | None = None) -> Any:
        """Configure Home Assistant Assist conversation integration."""
        cur = self._current()
        if user_input is not None:
            return self._save_merged(
                {
                    CONF_ENABLE_ASSIST_FALLBACK: bool(user_input[CONF_ENABLE_ASSIST_FALLBACK]),
                    CONF_ASSIST_AGENT_ID: (user_input.get(CONF_ASSIST_AGENT_ID) or "").strip(),
                }
            )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ENABLE_ASSIST_FALLBACK,
                    default=bool(cur.get(CONF_ENABLE_ASSIST_FALLBACK, DEFAULT_ENABLE_ASSIST_FALLBACK)),
                ): bool,
                vol.Optional(
                    CONF_ASSIST_AGENT_ID,
                    default=cur.get(CONF_ASSIST_AGENT_ID, ""),
                ): str,
            }
        )
        return self.async_show_form(step_id="assist", data_schema=schema)

    async def async_step_proactive(self, user_input: dict[str, Any] | None = None) -> Any:
        """Configure Proactive State Updates and Login with Amazon (LWA) credentials."""
        cur = self._current()
        if user_input is not None:
            new_secret = (user_input.get("new_lwa_client_secret") or "").strip()
            updates: dict[str, Any] = {
                CONF_PROACTIVE_ENABLED: bool(user_input[CONF_PROACTIVE_ENABLED]),
                CONF_ALEXA_REGION: user_input[CONF_ALEXA_REGION],
                CONF_LWA_CLIENT_ID: (user_input.get(CONF_LWA_CLIENT_ID) or "").strip(),
            }
            if new_secret:
                updates[CONF_LWA_CLIENT_SECRET] = new_secret
            elif CONF_LWA_CLIENT_SECRET in cur:
                updates[CONF_LWA_CLIENT_SECRET] = cur[CONF_LWA_CLIENT_SECRET]
            return self._save_merged(updates)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PROACTIVE_ENABLED,
                    default=bool(cur.get(CONF_PROACTIVE_ENABLED, DEFAULT_PROACTIVE_ENABLED)),
                ): bool,
                vol.Required(
                    CONF_ALEXA_REGION,
                    default=cur.get(CONF_ALEXA_REGION, DEFAULT_ALEXA_REGION),
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="eu", label="Europe (api.eu.amazonalexa.com)"),
                            selector.SelectOptionDict(value="na", label="North America (api.amazonalexa.com)"),
                            selector.SelectOptionDict(value="fe", label="Far East (api.fe.amazonalexa.com)"),
                        ],
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional(
                    CONF_LWA_CLIENT_ID,
                    default=cur.get(CONF_LWA_CLIENT_ID, ""),
                ): str,
                vol.Optional(
                    "new_lwa_client_secret",
                    default="",
                ): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            }
        )
        return self.async_show_form(step_id="proactive", data_schema=schema)
