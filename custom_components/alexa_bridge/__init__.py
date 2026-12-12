"""Home Assistant entrypoint for the HA Alexa Bridge integration."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, ServiceCall

from .const import (
    CONF_PIN_LOCKOUT_SECONDS,
    CONF_PIN_MAX_ATTEMPTS,
    DEFAULT_PIN_LOCKOUT_SECONDS,
    DEFAULT_PIN_MAX_ATTEMPTS,
    DOMAIN,
)
from .custom_skill import CustomSkillHandler
from .entity_resolver import EntityResolver
from .http_views import async_register_http_views
from .proactive import ProactiveEventManager
from .security import PinGuard
from .smart_home import SmartHomeHandler

_LOGGER = logging.getLogger(__name__)


@dataclass
class AlexaBridgeRuntime:
    """Active runtime container attached to hass.data[DOMAIN]['runtime']."""

    entry: ConfigEntry
    pin_guard: PinGuard
    resolver: EntityResolver
    proactive: ProactiveEventManager
    smart_home: SmartHomeHandler
    custom_skill: CustomSkillHandler
    unsub_state_listener: Any = None


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the integration when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


def _register_services(hass: HomeAssistant) -> None:
    """Register HA Alexa Bridge domain services once."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("services_registered"):
        return

    async def _handle_sync_discovery(call: ServiceCall) -> None:
        runtime: AlexaBridgeRuntime | None = hass.data.get(DOMAIN, {}).get("runtime")
        if runtime is None:
            return
        endpoints = runtime.smart_home.build_discovery_endpoints()
        ok = await runtime.proactive.async_send_add_or_update_report(endpoints)
        if not ok:
            _LOGGER.warning("sync_discovery failed or proactive updates are not authorized yet")

    async def _handle_clear_lwa_tokens(call: ServiceCall) -> None:
        runtime: AlexaBridgeRuntime | None = hass.data.get(DOMAIN, {}).get("runtime")
        if runtime is not None:
            await runtime.proactive.async_clear_tokens()

    hass.services.async_register(DOMAIN, "sync_discovery", _handle_sync_discovery)
    hass.services.async_register(DOMAIN, "clear_lwa_tokens", _handle_clear_lwa_tokens)
    domain_data["services_registered"] = True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up HA Alexa Bridge from a config entry."""
    cfg = {**(entry.data or {}), **(entry.options or {})}

    pin_guard = PinGuard(
        max_attempts=int(cfg.get(CONF_PIN_MAX_ATTEMPTS, DEFAULT_PIN_MAX_ATTEMPTS)),
        lockout_seconds=int(cfg.get(CONF_PIN_LOCKOUT_SECONDS, DEFAULT_PIN_LOCKOUT_SECONDS)),
    )
    resolver = EntityResolver(hass, cfg)
    proactive = ProactiveEventManager(hass, entry, resolver)
    await proactive.async_load()

    smart_home = SmartHomeHandler(hass, entry, resolver, pin_guard, proactive=proactive)
    custom_skill = CustomSkillHandler(hass, entry, resolver, pin_guard)

    unsub_state = None
    if proactive.is_enabled:
        def _on_state_changed(event: Event) -> None:
            data = event.data or {}
            entity_id = data.get("entity_id")
            if entity_id:
                proactive.schedule_state_change(entity_id, data.get("old_state"), data.get("new_state"))

        unsub_state = hass.bus.async_listen(EVENT_STATE_CHANGED, _on_state_changed)

    runtime = AlexaBridgeRuntime(
        entry=entry,
        pin_guard=pin_guard,
        resolver=resolver,
        proactive=proactive,
        smart_home=smart_home,
        custom_skill=custom_skill,
        unsub_state_listener=unsub_state,
    )

    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data["runtime"] = runtime

    async_register_http_views(hass)
    _register_services(hass)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a HA Alexa Bridge config entry."""
    domain_data = hass.data.get(DOMAIN) or {}
    runtime: AlexaBridgeRuntime | None = domain_data.pop("runtime", None)
    if runtime is not None:
        if callable(runtime.unsub_state_listener):
            runtime.unsub_state_listener()
        await runtime.proactive.async_shutdown()
    return True
