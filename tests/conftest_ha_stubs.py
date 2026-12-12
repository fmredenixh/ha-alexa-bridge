"""Lightweight Home Assistant & Voluptuous stubs for running unit tests without a full HA install."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import sys
import types
from typing import Any, Callable

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


@dataclass
class FakeState:
    entity_id: str
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)


class FakeStates:
    def __init__(self, initial: list[FakeState] | None = None) -> None:
        self._states: dict[str, FakeState] = {}
        for st in initial or []:
            self._states[st.entity_id] = st

    def set(self, entity_id: str, state: str, attributes: dict[str, Any] | None = None) -> FakeState:
        st = FakeState(entity_id=entity_id, state=state, attributes=dict(attributes or {}))
        self._states[entity_id] = st
        return st

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)

    def async_all(self, domain: str | None = None) -> list[FakeState]:
        if domain is None:
            return list(self._states.values())
        prefix = f"{domain}."
        return [s for eid, s in self._states.items() if eid.startswith(prefix)]


class FakeServices:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.registered: dict[tuple[str, str], Callable[..., Any]] = {}
        self.mock_handlers: dict[tuple[str, str], Callable[..., Any]] = {}

    def async_register(self, domain: str, service: str, handler: Callable[..., Any]) -> None:
        self.registered[(domain, service)] = handler

    def set_mock_handler(self, domain: str, service: str, handler: Callable[..., Any]) -> None:
        self.mock_handlers[(domain, service)] = handler

    async def async_call(
        self,
        domain: str,
        service: str,
        service_data: dict[str, Any] | None = None,
        blocking: bool = False,
        context: Any = None,
        return_response: bool = False,
    ) -> Any:
        call_record = {
            "domain": domain,
            "service": service,
            "service_data": dict(service_data or {}),
            "blocking": blocking,
            "context": context,
            "return_response": return_response,
        }
        self.calls.append(call_record)
        handler = self.mock_handlers.get((domain, service)) or self.registered.get((domain, service))
        if handler is not None:
            res = handler(call_record)
            if hasattr(res, "__await__"):
                return await res
            return res
        return None


class FakeBus:
    def __init__(self) -> None:
        self.fired_events: list[tuple[str, dict[str, Any]]] = []
        self.listeners: dict[str, list[Callable[..., Any]]] = {}

    def async_fire(self, event_type: str, event_data: dict[str, Any] | None = None) -> None:
        data = dict(event_data or {})
        self.fired_events.append((event_type, data))
        evt = types.SimpleNamespace(event_type=event_type, data=data)
        for cb in list(self.listeners.get(event_type, [])):
            cb(evt)

    def async_listen(self, event_type: str, cb: Callable[..., Any]) -> Callable[[], None]:
        self.listeners.setdefault(event_type, []).append(cb)

        def _unsub() -> None:
            lst = self.listeners.get(event_type, [])
            if cb in lst:
                lst.remove(cb)

        return _unsub


class FakeHttp:
    def __init__(self) -> None:
        self.views: list[Any] = []

    def register_view(self, view: Any) -> None:
        self.views.append(view)


class FakeConfigEntries:
    def __init__(self) -> None:
        self.reloaded: list[str] = []

    async def async_reload(self, entry_id: str) -> None:
        self.reloaded.append(entry_id)


class FakeConfigEntry:
    def __init__(
        self,
        entry_id: str = "entry_test_1",
        data: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        title: str = "HA Alexa Bridge",
    ) -> None:
        self.entry_id = entry_id
        self.data = dict(data or {})
        self.options = dict(options or {})
        self.title = title
        self._unload_cbs: list[Callable[..., Any]] = []
        self._update_listeners: list[Callable[..., Any]] = []

    def async_on_unload(self, cb: Callable[..., Any]) -> None:
        self._unload_cbs.append(cb)

    def add_update_listener(self, cb: Callable[..., Any]) -> Callable[[], None]:
        self._update_listeners.append(cb)
        return lambda: None


class FakeHass:
    def __init__(self, states: list[FakeState] | None = None) -> None:
        self.states = FakeStates(states)
        self.services = FakeServices()
        self.bus = FakeBus()
        self.http = FakeHttp()
        self.config_entries = FakeConfigEntries()
        self.data: dict[str, Any] = {}
        self.config = types.SimpleNamespace(language="de")
        # Test storage hooks
        self._recorder_lts: dict[str, list[dict[str, Any]]] = {}
        self._recorder_history: dict[str, list[FakeState]] = {}
        self._entity_reg = None
        self._device_reg = None
        self._area_reg = None
        self._http_session = None
        self._store_data: dict[str, Any] = {}


class FakeRecorderInstance:
    def __init__(self, hass: FakeHass) -> None:
        self.hass = hass

    async def async_add_executor_job(self, func: Callable[..., Any], *args: Any) -> Any:
        return func(*args)


def install_ha_stubs() -> None:
    """Install minimal homeassistant and voluptuous stub modules into sys.modules if absent."""
    if "homeassistant" in sys.modules:
        return

    # voluptuous stub
    vol_mod = types.ModuleType("voluptuous")

    class Schema:
        def __init__(self, schema: Any, extra: Any = None) -> None:
            self.schema = schema

        def __call__(self, data: Any) -> Any:
            return data

    class _Marker:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.schema = key
            self.default = default

        def __hash__(self) -> int:
            return hash(self.schema)

        def __eq__(self, other: Any) -> bool:
            return self.schema == getattr(other, "schema", other)

    vol_mod.Schema = Schema
    vol_mod.Required = lambda key, default=None: _Marker(key, default)
    vol_mod.Optional = lambda key, default=None: _Marker(key, default)
    sys.modules["voluptuous"] = vol_mod

    # homeassistant root & core
    ha_mod = types.ModuleType("homeassistant")
    core_mod = types.ModuleType("homeassistant.core")

    class Context:
        def __init__(self, user_id: str | None = None) -> None:
            self.user_id = user_id

    core_mod.Context = Context
    core_mod.HomeAssistant = FakeHass
    core_mod.Event = Any
    core_mod.ServiceCall = Any
    core_mod.callback = lambda fn: fn

    const_mod = types.ModuleType("homeassistant.const")
    const_mod.EVENT_STATE_CHANGED = "state_changed"

    # config_entries
    ce_mod = types.ModuleType("homeassistant.config_entries")

    class _ConfigFlowBase:
        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__()

        async def async_set_unique_id(self, uid: str) -> None:
            self._unique_id = uid

        def _abort_if_unique_id_configured(self) -> None:
            return None

        def async_create_entry(self, title: str = "", data: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data or {}}

        def async_show_form(
            self, step_id: str, data_schema: Any = None, errors: dict[str, str] | None = None
        ) -> dict[str, Any]:
            return {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors or {}}

        def async_show_menu(self, step_id: str, menu_options: list[str]) -> dict[str, Any]:
            return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

    class _OptionsFlowBase:
        config_entry: Any = None

        def async_create_entry(self, title: str = "", data: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data or {}}

        def async_show_form(
            self, step_id: str, data_schema: Any = None, errors: dict[str, str] | None = None
        ) -> dict[str, Any]:
            return {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors or {}}

        def async_show_menu(self, step_id: str, menu_options: list[str]) -> dict[str, Any]:
            return {"type": "menu", "step_id": step_id, "menu_options": menu_options}

    ce_mod.ConfigFlow = _ConfigFlowBase
    ce_mod.OptionsFlow = _OptionsFlowBase
    ce_mod.ConfigEntry = FakeConfigEntry

    # http component
    comp_mod = types.ModuleType("homeassistant.components")
    http_mod = types.ModuleType("homeassistant.components.http")

    class HomeAssistantView:
        url: str = ""
        name: str = ""
        requires_auth: bool = True

        def json(self, result: Any, status_code: int = 200) -> dict[str, Any]:
            return {"status": status_code, "body": result}

        def json_message(self, message: str, status_code: int = 200) -> dict[str, Any]:
            return {"status": status_code, "body": {"message": message}}

    http_mod.HomeAssistantView = HomeAssistantView

    # recorder components
    rec_mod = types.ModuleType("homeassistant.components.recorder")
    rec_mod.get_instance = lambda hass: FakeRecorderInstance(hass)

    rec_stats_mod = types.ModuleType("homeassistant.components.recorder.statistics")

    def _stats_during_period(hass: FakeHass, start_time: Any, end_time: Any, statistic_ids: list[str], period: str, units: Any, types_set: set[str]) -> dict[str, Any]:
        return {sid: hass._recorder_lts.get(sid, []) for sid in statistic_ids}

    rec_stats_mod.statistics_during_period = _stats_during_period

    rec_hist_mod = types.ModuleType("homeassistant.components.recorder.history")

    def _state_changes_during_period(hass: FakeHass, start_time: Any, end_time: Any, entity_id: str) -> dict[str, Any]:
        return {entity_id: hass._recorder_history.get(entity_id, [])}

    rec_hist_mod.state_changes_during_period = _state_changes_during_period

    # helpers
    helpers_mod = types.ModuleType("homeassistant.helpers")
    selector_mod = types.ModuleType("homeassistant.helpers.selector")

    class _GenericStub:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.args = args
            self.kwargs = kwargs

    for name in (
        "SelectSelector",
        "SelectSelectorConfig",
        "SelectOptionDict",
        "EntitySelector",
        "EntitySelectorConfig",
        "TextSelector",
        "TextSelectorConfig",
        "NumberSelector",
        "NumberSelectorConfig",
    ):
        setattr(selector_mod, name, _GenericStub)

    selector_mod.SelectSelectorMode = types.SimpleNamespace(DROPDOWN="dropdown")
    selector_mod.TextSelectorType = types.SimpleNamespace(PASSWORD="password", TEXT="text")
    selector_mod.NumberSelectorMode = types.SimpleNamespace(BOX="box")

    er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
    er_mod.async_get = lambda hass: getattr(hass, "_entity_reg", None)

    dr_mod = types.ModuleType("homeassistant.helpers.device_registry")
    dr_mod.async_get = lambda hass: getattr(hass, "_device_reg", None)

    ar_mod = types.ModuleType("homeassistant.helpers.area_registry")
    ar_mod.async_get = lambda hass: getattr(hass, "_area_reg", None)

    storage_mod = types.ModuleType("homeassistant.helpers.storage")

    class Store:
        def __init__(self, hass: FakeHass, version: int, key: str) -> None:
            self.hass = hass
            self.key = key

        async def async_load(self) -> Any:
            return self.hass._store_data.get(self.key)

        async def async_save(self, data: Any) -> None:
            self.hass._store_data[self.key] = dict(data)

        async def async_remove(self) -> None:
            self.hass._store_data.pop(self.key, None)

    storage_mod.Store = Store

    aiohttp_client_mod = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client_mod.async_get_clientsession = lambda hass: getattr(hass, "_http_session", None)

    sys.modules["homeassistant"] = ha_mod
    sys.modules["homeassistant.core"] = core_mod
    sys.modules["homeassistant.const"] = const_mod
    sys.modules["homeassistant.config_entries"] = ce_mod
    sys.modules["homeassistant.components"] = comp_mod
    sys.modules["homeassistant.components.http"] = http_mod
    sys.modules["homeassistant.components.recorder"] = rec_mod
    sys.modules["homeassistant.components.recorder.statistics"] = rec_stats_mod
    sys.modules["homeassistant.components.recorder.history"] = rec_hist_mod
    sys.modules["homeassistant.helpers"] = helpers_mod
    sys.modules["homeassistant.helpers.selector"] = selector_mod
    sys.modules["homeassistant.helpers.entity_registry"] = er_mod
    sys.modules["homeassistant.helpers.device_registry"] = dr_mod
    sys.modules["homeassistant.helpers.area_registry"] = ar_mod
    sys.modules["homeassistant.helpers.storage"] = storage_mod
    sys.modules["homeassistant.helpers.aiohttp_client"] = aiohttp_client_mod
