"""Proactive Alexa Event Gateway manager (LWA OAuth tokens, ChangeReport, AddOrUpdateReport)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
import uuid

from .const import (
    ALEXA_EVENT_GATEWAY_URLS,
    CONF_ALEXA_REGION,
    CONF_LWA_CLIENT_ID,
    CONF_LWA_CLIENT_SECRET,
    CONF_PROACTIVE_ENABLED,
    DEFAULT_ALEXA_REGION,
    DEFAULT_PROACTIVE_ENABLED,
    DOMAIN,
    LWA_TOKEN_URL,
    entity_id_to_endpoint_id,
)
from .entity_resolver import EntityResolver
from .smart_home import get_endpoint_properties

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1
_STORAGE_KEY = f"{DOMAIN}.lwa_tokens"


def _ComparableProps(props: list[dict[str, Any]]) -> list[tuple[str, str, str, Any]]:
    """Strip volatile timestamps to detect meaningful property changes."""
    return [
        (p.get("namespace", ""), p.get("instance", ""), p.get("name", ""), p.get("value"))
        for p in props
    ]


class ProactiveEventManager:
    """Manage Login with Amazon (LWA) tokens and dispatch Alexa Event Gateway updates."""

    def __init__(
        self,
        hass: Any,
        config_entry: Any,
        resolver: EntityResolver,
        debounce_seconds: float = 0.5,
    ) -> None:
        self.hass = hass
        self.config_entry = config_entry
        self.resolver = resolver
        self.debounce_seconds = debounce_seconds
        self._store: Any = None
        self._tokens: dict[str, Any] = {}
        self._debounce_tasks: dict[str, asyncio.Task[Any]] = {}

        try:
            from homeassistant.helpers.storage import Store

            self._store = Store(hass, _STORAGE_VERSION, _STORAGE_KEY)
        except Exception:  # noqa: BLE001
            self._store = None

    def _merged_config(self) -> dict[str, Any]:
        return {**(self.config_entry.data or {}), **(self.config_entry.options or {})}

    @property
    def is_enabled(self) -> bool:
        """Return True if proactive event reporting is enabled."""
        return bool(self._merged_config().get(CONF_PROACTIVE_ENABLED, DEFAULT_PROACTIVE_ENABLED))

    @property
    def is_authorized(self) -> bool:
        """Return True if LWA refresh or access tokens are present."""
        return bool(self._tokens.get("refresh_token") or self._tokens.get("access_token"))

    def _get_http_session(self) -> Any:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        return async_get_clientsession(self.hass)

    async def async_load(self) -> None:
        """Load persisted LWA tokens from Home Assistant storage."""
        if self._store is None:
            return
        data = await self._store.async_load()
        if isinstance(data, dict):
            self._tokens = dict(data)

    async def _async_save(self) -> None:
        if self._store is not None:
            await self._store.async_save(self._tokens)

    async def async_clear_tokens(self) -> None:
        """Remove persisted LWA tokens."""
        self._tokens.clear()
        if self._store is not None:
            await self._store.async_remove()

    async def _async_exchange_lwa(self, form_data: dict[str, str]) -> bool:
        """Execute an OAuth2 token request against Login with Amazon."""
        cfg = self._merged_config()
        client_id = (cfg.get(CONF_LWA_CLIENT_ID) or "").strip()
        client_secret = (cfg.get(CONF_LWA_CLIENT_SECRET) or "").strip()
        if not client_id or not client_secret:
            _LOGGER.warning("Cannot exchange LWA token: missing LWA Client ID or Client Secret")
            return False

        payload = {
            **form_data,
            "client_id": client_id,
            "client_secret": client_secret,
        }
        session = self._get_http_session()
        try:
            async with session.post(LWA_TOKEN_URL, data=payload, timeout=10) as resp:
                body = await resp.json()
                if resp.status != 200 or "access_token" not in body:
                    _LOGGER.error("LWA token exchange failed (%s): %s", resp.status, body.get("error_description") or body.get("error"))
                    return False
                expires_in = int(body.get("expires_in", 3600))
                self._tokens = {
                    "access_token": body["access_token"],
                    "refresh_token": body.get("refresh_token") or self._tokens.get("refresh_token", ""),
                    "expires_at": time.time() + expires_in,
                }
                await self._async_save()
                return True
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("LWA token request error: %s", err)
            return False

    async def async_accept_grant(self, grant_code: str) -> bool:
        """Handle Alexa.Authorization/AcceptGrant by exchanging the code for LWA tokens."""
        return await self._async_exchange_lwa(
            {
                "grant_type": "authorization_code",
                "code": grant_code,
            }
        )

    async def async_get_valid_access_token(self, force_refresh: bool = False) -> str | None:
        """Return a valid LWA access token, refreshing it automatically when needed."""
        if not force_refresh and self._tokens.get("access_token"):
            expires_at = float(self._tokens.get("expires_at", 0.0))
            if time.time() < (expires_at - 120.0):
                return str(self._tokens["access_token"])

        refresh_token = self._tokens.get("refresh_token")
        if not refresh_token:
            return None

        ok = await self._async_exchange_lwa(
            {
                "grant_type": "refresh_token",
                "refresh_token": str(refresh_token),
            }
        )
        return str(self._tokens["access_token"]) if ok else None

    def _event_gateway_url(self) -> str:
        region = self._merged_config().get(CONF_ALEXA_REGION, DEFAULT_ALEXA_REGION)
        return ALEXA_EVENT_GATEWAY_URLS.get(region, ALEXA_EVENT_GATEWAY_URLS[DEFAULT_ALEXA_REGION])

    async def _async_post_event(self, payload_builder: Any) -> bool:
        """POST an Alexa Event Gateway payload with single retry on 401 token expiry."""
        token = await self.async_get_valid_access_token()
        if not token:
            return False

        url = self._event_gateway_url()
        session = self._get_http_session()

        for attempt in range(2):
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
            event_body = payload_builder(token)
            try:
                async with session.post(url, json=event_body, headers=headers, timeout=10) as resp:
                    if resp.status in (200, 202):
                        return True
                    if resp.status == 401 and attempt == 0:
                        token = await self.async_get_valid_access_token(force_refresh=True)
                        if token:
                            continue
                    text = await resp.text()
                    _LOGGER.warning("Alexa Event Gateway returned %s: %s", resp.status, text[:200])
                    return False
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Alexa Event Gateway POST error: %s", err)
                return False
        return False

    async def async_send_change_report(
        self,
        entity_id: str,
        properties: list[dict[str, Any]],
        cause_type: str = "PHYSICAL_INTERACTION",
    ) -> bool:
        """Send an Alexa/ChangeReport for an entity's updated properties."""
        if not properties or not self.is_authorized:
            return False

        endpoint_id = entity_id_to_endpoint_id(entity_id)

        def build_payload(token: str) -> dict[str, Any]:
            return {
                "event": {
                    "header": {
                        "namespace": "Alexa",
                        "name": "ChangeReport",
                        "messageId": str(uuid.uuid4()),
                        "payloadVersion": "3",
                    },
                    "endpoint": {
                        "scope": {"type": "BearerToken", "token": token},
                        "endpointId": endpoint_id,
                    },
                    "payload": {
                        "change": {
                            "cause": {"type": cause_type},
                            "properties": properties,
                        }
                    },
                },
                "context": {"properties": []},
            }

        return await self._async_post_event(build_payload)

    async def async_send_add_or_update_report(self, endpoints: list[dict[str, Any]]) -> bool:
        """Send an Alexa.Discovery/AddOrUpdateReport to refresh Alexa device definitions."""
        if not endpoints or not self.is_authorized:
            return False

        def build_payload(token: str) -> dict[str, Any]:
            return {
                "event": {
                    "header": {
                        "namespace": "Alexa.Discovery",
                        "name": "AddOrUpdateReport",
                        "messageId": str(uuid.uuid4()),
                        "payloadVersion": "3",
                    },
                    "payload": {
                        "endpoints": endpoints,
                        "scope": {"type": "BearerToken", "token": token},
                    },
                }
            }

        return await self._async_post_event(build_payload)

    def schedule_state_change(self, entity_id: str, old_state: Any, new_state: Any) -> None:
        """Debounce and enqueue a ChangeReport if an exposed entity's Alexa properties changed."""
        if not self.is_enabled or not self.is_authorized or new_state is None:
            return
        if not self.resolver.is_entity_exposed(entity_id):
            return

        new_props = get_endpoint_properties(new_state)
        if not new_props:
            return
        if old_state is not None:
            old_props = get_endpoint_properties(old_state)
            if _ComparableProps(old_props) == _ComparableProps(new_props):
                return

        existing = self._debounce_tasks.pop(entity_id, None)
        if existing and not existing.done():
            existing.cancel()

        async def _delayed_send() -> None:
            try:
                if self.debounce_seconds > 0:
                    await asyncio.sleep(self.debounce_seconds)
                await self.async_send_change_report(entity_id, new_props)
            except asyncio.CancelledError:
                return
            finally:
                self._debounce_tasks.pop(entity_id, None)

        self._debounce_tasks[entity_id] = asyncio.create_task(_delayed_send())

    async def async_shutdown(self) -> None:
        """Cancel all pending debounced ChangeReport tasks."""
        tasks = list(self._debounce_tasks.values())
        self._debounce_tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
