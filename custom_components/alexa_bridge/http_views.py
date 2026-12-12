"""HTTP API endpoints for the HA Alexa Bridge integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import Context

from .const import CONF_ENABLE_ASSIST_FALLBACK, CONF_PIN_HASH, DEFAULT_ENABLE_ASSIST_FALLBACK, DOMAIN, VERSION

_LOGGER = logging.getLogger(__name__)


def _get_runtime(hass: Any) -> Any:
    return (hass.data.get(DOMAIN) or {}).get("runtime")


def _build_context(request: Any) -> Context:
    user = request.get("hass_user")
    return Context(user_id=user.id if user is not None else None)


class _BaseAlexaView(HomeAssistantView):
    """Shared base class for authenticated Alexa Bridge POST endpoints."""

    requires_auth = True

    async def _read_json(self, request: Any) -> tuple[dict[str, Any] | None, Any]:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return None, self.json_message("Invalid JSON payload", status_code=400)
        if not isinstance(body, dict):
            return None, self.json_message("JSON body must be an object", status_code=400)
        return body, None


class AlexaBridgeDispatchView(_BaseAlexaView):
    """Unified endpoint routing Smart Home directives and Custom Skill requests."""

    url = "/api/alexa_bridge/dispatch"
    name = "api:alexa_bridge:dispatch"

    async def post(self, request: Any) -> Any:
        hass = request.app["hass"]
        runtime = _get_runtime(hass)
        if runtime is None:
            return self.json_message("HA Alexa Bridge is not configured", status_code=503)

        body, err = await self._read_json(request)
        if err is not None or body is None:
            return err

        context = _build_context(request)
        if "directive" in body:
            result = await runtime.smart_home.async_handle_directive(body, context=context)
            return self.json(result)
        if "request" in body:
            result = await runtime.custom_skill.async_handle_request(body, context=context)
            return self.json(result)
        return self.json_message("Payload must contain 'directive' or 'request'", status_code=400)


class AlexaBridgeSmartHomeView(_BaseAlexaView):
    """Dedicated Alexa Smart Home v3 directive endpoint."""

    url = "/api/alexa_bridge/smart_home"
    name = "api:alexa_bridge:smart_home"

    async def post(self, request: Any) -> Any:
        hass = request.app["hass"]
        runtime = _get_runtime(hass)
        if runtime is None:
            return self.json_message("HA Alexa Bridge is not configured", status_code=503)

        body, err = await self._read_json(request)
        if err is not None or body is None:
            return err

        result = await runtime.smart_home.async_handle_directive(body, context=_build_context(request))
        return self.json(result)


class AlexaBridgeCustomSkillView(_BaseAlexaView):
    """Dedicated Alexa Custom Skill v1.0 request endpoint."""

    url = "/api/alexa_bridge/custom"
    name = "api:alexa_bridge:custom"

    async def post(self, request: Any) -> Any:
        hass = request.app["hass"]
        runtime = _get_runtime(hass)
        if runtime is None:
            return self.json_message("HA Alexa Bridge is not configured", status_code=503)

        body, err = await self._read_json(request)
        if err is not None or body is None:
            return err

        result = await runtime.custom_skill.async_handle_request(body, context=_build_context(request))
        return self.json(result)


class AlexaBridgeHealthView(HomeAssistantView):
    """Authenticated health and diagnostics endpoint for HA Alexa Bridge."""

    url = "/api/alexa_bridge/health"
    name = "api:alexa_bridge:health"
    requires_auth = True

    async def get(self, request: Any) -> Any:
        hass = request.app["hass"]
        runtime = _get_runtime(hass)
        if runtime is None:
            return self.json({"status": "unconfigured", "version": VERSION}, status_code=503)

        cfg = {**(runtime.entry.data or {}), **(runtime.entry.options or {})}
        endpoints = runtime.smart_home.build_discovery_endpoints()
        return self.json(
            {
                "status": "ok",
                "version": VERSION,
                "exposed_entities": len(runtime.resolver.list_entities()),
                "smart_home_endpoints": len(endpoints),
                "proactive_enabled": runtime.proactive.is_enabled,
                "proactive_authorized": runtime.proactive.is_authorized,
                "pin_configured": bool(cfg.get(CONF_PIN_HASH)),
                "assist_enabled": bool(cfg.get(CONF_ENABLE_ASSIST_FALLBACK, DEFAULT_ENABLE_ASSIST_FALLBACK)),
            }
        )


def async_register_http_views(hass: Any) -> None:
    """Register all HTTP views once per Home Assistant instance."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("views_registered"):
        return

    hass.http.register_view(AlexaBridgeDispatchView())
    hass.http.register_view(AlexaBridgeSmartHomeView())
    hass.http.register_view(AlexaBridgeCustomSkillView())
    hass.http.register_view(AlexaBridgeHealthView())
    domain_data["views_registered"] = True
