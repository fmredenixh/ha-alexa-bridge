"""Alexa Custom Skill v1.0 request handler for devices, automations, statistics, PINs, and Assist."""

from __future__ import annotations

from datetime import datetime
import logging
import re
from typing import Any

from .assist import async_ask_assist
from .const import (
    CONF_ALLOWED_SKILL_IDS,
    CONF_ASSIST_AGENT_ID,
    CONF_ENABLE_ASSIST_FALLBACK,
    CONF_LOCALE,
    CONF_PIN_HASH,
    CONF_PIN_ONLY_FOR_SENSITIVE_ACTIONS,
    CONF_PROTECTED_DOMAINS,
    CONF_PROTECTED_ENTITIES,
    CONF_SESSION_SECRET,
    DEFAULT_ENABLE_ASSIST_FALLBACK,
    DEFAULT_LOCALE,
    DEFAULT_PROTECTED_DOMAINS,
    EVENT_PIN_LOCKOUT,
)
from .entity_resolver import EntityInfo, EntityResolver, normalize_text
from .security import (
    PinGuard,
    is_action_sensitive,
    sign_pending_action,
    validate_skill_id,
    verify_pending_action,
)
from .statistics_engine import async_query_statistics, format_statistics_speech, parse_timeframe

_LOGGER = logging.getLogger(__name__)

_CONTROL_DOMAINS = {
    "light",
    "switch",
    "input_boolean",
    "cover",
    "lock",
    "climate",
    "alarm_control_panel",
    "fan",
    "media_player",
    "vacuum",
    "automation",
    "scene",
    "script",
}

_AUTOMATION_DOMAINS = {"automation", "script", "scene"}


def _slot_value(intent: dict[str, Any], name: str) -> str | None:
    """Extract resolved slot value (preferring Alexa entity resolution if available)."""
    slots = intent.get("slots") or {}
    slot = slots.get(name)
    if not isinstance(slot, dict):
        return None
    resolutions = (slot.get("resolutions") or {}).get("resolutionsPerAuthority") or []
    for res in resolutions:
        if (res.get("status") or {}).get("code") == "ER_SUCCESS_MATCH":
            vals = res.get("values") or []
            if vals:
                name_val = (vals[0].get("value") or {}).get("name")
                if name_val:
                    return str(name_val)
    val = slot.get("value")
    return str(val).strip() if val is not None and str(val).strip() else None


def _build_response(
    speech: str,
    should_end_session: bool = True,
    session_attributes: dict[str, Any] | None = None,
    reprompt: str | None = None,
    card_title: str | None = None,
    card_content: str | None = None,
) -> dict[str, Any]:
    """Build a valid Alexa Skills Kit v1.0 response envelope."""
    resp_body: dict[str, Any] = {
        "outputSpeech": {"type": "PlainText", "text": speech},
        "shouldEndSession": should_end_session,
    }
    if reprompt:
        resp_body["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    if card_title and card_content:
        resp_body["card"] = {"type": "Simple", "title": card_title, "content": card_content}

    return {
        "version": "1.0",
        "sessionAttributes": session_attributes or {},
        "response": resp_body,
    }


def _has_word(tokens: set[str], *words: str) -> bool:
    return any(w in tokens for w in words)


def _has_prefix(tokens: set[str], *prefixes: str) -> bool:
    return any(tok.startswith(p) for tok in tokens for p in prefixes)


def _classify_control_action(action_text: str | None, value: float | None) -> str:
    """Map German/English spoken actions to canonical action identifiers without substring collisions."""
    norm = normalize_text(action_text or "", strip_stopwords=False)
    tokens = set(norm.split())
    if not tokens:
        return "set_value" if value is not None else "turn_on"

    if _has_prefix(tokens, "entsperr", "aufschliess", "unlock"):
        return "unlock"
    if _has_prefix(tokens, "sperr", "abschliess", "verriegel", "lock"):
        return "lock"
    if _has_prefix(tokens, "unscharf", "disarm") or (_has_prefix(tokens, "deaktivier") and "alarm" in tokens):
        return "disarm"
    if _has_word(tokens, "scharf", "arm"):
        if _has_word(tokens, "zuhause", "home", "stay"):
            return "arm_home"
        if _has_word(tokens, "nacht", "night"):
            return "arm_night"
        return "arm_away"
    if _has_prefix(tokens, "deaktivier", "ausschalt", "abschalt", "disable") or _has_word(tokens, "aus", "off"):
        return "turn_off"
    if _has_prefix(tokens, "ausloes", "start", "trigger", "abspiel", "play"):
        return "trigger"
    if _has_prefix(tokens, "einschalt", "anschalt", "aktivier", "enable") or _has_word(tokens, "an", "ein", "on"):
        return "turn_on"
    if _has_word(tokens, "stop", "stopp", "halt", "pause") or _has_prefix(tokens, "stopp", "pausier", "anhalt"):
        return "stop"
    if _has_word(tokens, "heller", "lauter", "waermer", "increase", "warmer", "brighter", "louder"):
        return "increase"
    if _has_word(tokens, "dunkler", "leiser", "kaelter", "decrease", "cooler", "dimmer", "quieter"):
        return "decrease"
    if _has_prefix(tokens, "oeffn", "open", "raise") or _has_word(tokens, "hoch", "auf", "offen"):
        return "open"
    if _has_prefix(tokens, "schliess", "close", "lower") or _has_word(tokens, "runter", "zu"):
        return "close"
    if _has_prefix(tokens, "umschalt", "wechsel", "toggle"):
        return "toggle"
    if value is not None:
        return "set_value"
    return "turn_on"


def _parse_number(raw: str | None) -> float | None:
    """Parse numeric slot string (handles German decimal comma)."""
    if not raw:
        return None
    cleaned = raw.strip().replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _format_last_triggered(iso_val: Any, is_de: bool) -> str:
    """Format an automation last_triggered timestamp into readable text."""
    if not iso_val:
        return "noch nie" if is_de else "never"
    if isinstance(iso_val, datetime):
        dt = iso_val
    else:
        try:
            dt = datetime.fromisoformat(str(iso_val).replace("Z", "+00:00"))
        except ValueError:
            return str(iso_val)
    local_dt = dt.astimezone() if dt.tzinfo else dt
    return local_dt.strftime("%d.%m.%Y um %H:%M Uhr" if is_de else "%Y-%m-%d at %H:%M")


class CustomSkillHandler:
    """Handle Alexa Custom Skill requests for Home Assistant."""

    def __init__(
        self,
        hass: Any,
        config_entry: Any,
        resolver: EntityResolver,
        pin_guard: PinGuard,
    ) -> None:
        self.hass = hass
        self.config_entry = config_entry
        self.resolver = resolver
        self.pin_guard = pin_guard

    def _merged_config(self) -> dict[str, Any]:
        return {**(self.config_entry.data or {}), **(self.config_entry.options or {})}

    def _is_de(self, request_obj: dict[str, Any]) -> bool:
        locale = request_obj.get("locale") or self._merged_config().get(CONF_LOCALE, DEFAULT_LOCALE)
        return str(locale).lower().startswith("de")

    async def async_handle_request(self, envelope: dict[str, Any], context: Any = None) -> dict[str, Any]:
        """Dispatch an incoming Alexa Custom Skill v1.0 JSON payload."""
        cfg = self._merged_config()
        allowed_skills = cfg.get(CONF_ALLOWED_SKILL_IDS, [])
        req = envelope.get("request") or {}
        is_de = self._is_de(req)

        if not validate_skill_id(envelope, allowed_skills):
            return _build_response(
                "Diese Skill-ID ist in Home Assistant nicht autorisiert."
                if is_de
                else "This Alexa Skill ID is not authorized in Home Assistant.",
                should_end_session=True,
            )

        session = envelope.get("session") or {}
        session_attrs = dict(session.get("attributes") or {})
        req_type = req.get("type", "")

        if req_type == "LaunchRequest":
            speech = (
                "Willkommen bei deinem Home Assistant Zuhause. "
                "Du kannst Geräte steuern, Automationen ausführen, Statistiken abfragen oder den Assistenten fragen."
                if is_de
                else "Welcome to your Home Assistant home. You can control devices, run automations, query statistics, or ask Assist."
            )
            reprompt = "Wie kann ich helfen?" if is_de else "How can I help?"
            return _build_response(speech, should_end_session=False, session_attributes=session_attrs, reprompt=reprompt)

        if req_type == "SessionEndedRequest":
            return {"version": "1.0", "response": {"shouldEndSession": True}}

        if req_type != "IntentRequest":
            return _build_response(
                "Diese Anfrage wird nicht unterstützt." if is_de else "This request type is not supported.",
                should_end_session=True,
            )

        intent = req.get("intent") or {}
        intent_name = intent.get("name", "")

        if intent_name == "ControlDeviceIntent":
            return await self._handle_control_device(intent, session_attrs, is_de, context)
        if intent_name == "QueryDeviceStateIntent":
            return await self._handle_query_device(intent, session_attrs, is_de)
        if intent_name == "AreaSummaryIntent":
            return await self._handle_area_summary(intent, session_attrs, is_de)
        if intent_name == "TriggerAutomationIntent":
            return await self._handle_trigger_automation(intent, session_attrs, is_de, context)
        if intent_name == "ToggleAutomationIntent":
            return await self._handle_toggle_automation(intent, session_attrs, is_de, context)
        if intent_name == "QueryAutomationIntent":
            return await self._handle_query_automation(intent, session_attrs, is_de)
        if intent_name == "QueryStatisticsIntent":
            return await self._handle_query_statistics(intent, session_attrs, is_de)
        if intent_name == "ConfirmPinIntent":
            return await self._handle_confirm_pin(intent, session_attrs, is_de, context)
        if intent_name == "AssistQueryIntent":
            return await self._handle_assist_query(intent, session_attrs, is_de, context)
        if intent_name == "AMAZON.NoIntent":
            if "pending_action" in session_attrs:
                session_attrs.pop("pending_action", None)
                return _build_response(
                    "Alles klar, die Aktion wurde abgebrochen." if is_de else "Okay, action cancelled.",
                    should_end_session=True,
                    session_attributes=session_attrs,
                )
            return _build_response("Alles klar." if is_de else "Okay.", should_end_session=True, session_attributes=session_attrs)
        if intent_name == "AMAZON.YesIntent":
            if "pending_action" in session_attrs:
                return _build_response(
                    "Bitte nenne mir die PIN zur Bestätigung." if is_de else "Please say your PIN to confirm.",
                    should_end_session=False,
                    session_attributes=session_attrs,
                )
            return _build_response("Was möchtest du als Nächstes tun?" if is_de else "What would you like to do next?", should_end_session=False, session_attributes=session_attrs)
        if intent_name == "AMAZON.HelpIntent":
            speech = (
                "Sage zum Beispiel: Schalte das Wohnzimmerlicht ein, starte die Automation Gute Nacht, "
                "wie hoch war mein Stromverbrauch gestern, oder frag den Assistenten nach einem Status."
                if is_de
                else "Try saying: turn on the living room light, run the good night automation, what was my energy consumption yesterday, or ask Assist a question."
            )
            return _build_response(speech, should_end_session=False, session_attributes=session_attrs, reprompt=speech)
        if intent_name in ("AMAZON.CancelIntent", "AMAZON.StopIntent", "AMAZON.NavigateHomeIntent"):
            session_attrs.pop("pending_action", None)
            return _build_response("Bis bald." if is_de else "Goodbye.", should_end_session=True, session_attributes=session_attrs)

        if intent_name == "AMAZON.FallbackIntent":
            speech = (
                "Das habe ich leider nicht verstanden. Für freie Fragen sage zum Beispiel: Frag den Assistenten, und dann deine Frage."
                if is_de
                else "Sorry, I did not understand that. For open questions say: ask Assist, followed by your question."
            )
            return _build_response(speech, should_end_session=False, session_attributes=session_attrs, reprompt=speech)

        return _build_response(
            f"Unbekannter Intent {intent_name}." if is_de else f"Unknown intent {intent_name}.",
            should_end_session=True,
            session_attributes=session_attrs,
        )

    def _maybe_require_pin(
        self,
        entity_id: str,
        action: str,
        service_domain: str,
        service_name: str,
        service_data: dict[str, Any],
        confirm_speech_de: str,
        confirm_speech_en: str,
        session_attrs: dict[str, Any],
        is_de: bool,
        action_value: float | int | None = None,
    ) -> dict[str, Any] | None:
        """If entity+action requires PIN, return a challenge or lockout response; else None."""
        cfg = self._merged_config()
        pin_hash = cfg.get(CONF_PIN_HASH) or ""
        if not pin_hash:
            return None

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

        locked, rem_sec = self.pin_guard.is_locked_out()
        if locked:
            mins = max(1, (rem_sec + 59) // 60)
            speech = (
                f"Die PIN-Eingabe ist nach zu vielen Fehlversuchen noch für etwa {mins} Minuten gesperrt."
                if is_de
                else f"PIN entry is temporarily locked for about {mins} minutes."
            )
            return _build_response(speech, should_end_session=True, session_attributes=session_attrs)

        secret = cfg.get(CONF_SESSION_SECRET) or self.config_entry.entry_id
        signed = sign_pending_action(
            {
                "entity_id": entity_id,
                "service_domain": service_domain,
                "service_name": service_name,
                "service_data": service_data,
                "confirm_de": confirm_speech_de,
                "confirm_en": confirm_speech_en,
            },
            secret=secret,
        )
        new_attrs = dict(session_attrs)
        new_attrs["pending_action"] = signed
        prompt = (
            "Diese Aktion ist geschützt. Bitte nenne mir deine PIN."
            if is_de
            else "This action is protected. Please say your PIN."
        )
        return _build_response(prompt, should_end_session=False, session_attributes=new_attrs, reprompt=prompt)

    async def _handle_confirm_pin(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
        context: Any,
    ) -> dict[str, Any]:
        """Verify spoken PIN and execute the signed pending action from sessionAttributes."""
        cfg = self._merged_config()
        signed = session_attrs.get("pending_action")
        if not signed:
            return _build_response(
                "Es wartet aktuell keine geschützte Aktion auf eine PIN."
                if is_de
                else "There is currently no protected action waiting for a PIN.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        secret = cfg.get(CONF_SESSION_SECRET) or self.config_entry.entry_id
        pending = verify_pending_action(signed, secret=secret)
        if pending is None:
            session_attrs.pop("pending_action", None)
            return _build_response(
                "Die Bestätigungsanfrage ist abgelaufen oder ungültig. Bitte starte den Befehl erneut."
                if is_de
                else "The confirmation request has expired or is invalid. Please repeat your command.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        locked, rem_sec = self.pin_guard.is_locked_out()
        if locked:
            session_attrs.pop("pending_action", None)
            mins = max(1, (rem_sec + 59) // 60)
            return _build_response(
                f"Die PIN-Eingabe ist noch für etwa {mins} Minuten gesperrt."
                if is_de
                else f"PIN entry is still locked for about {mins} minutes.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        raw_pin = _slot_value(intent, "pin") or ""
        pin = re.sub(r"\D+", "", raw_pin)
        pin_hash = cfg.get(CONF_PIN_HASH) or ""

        valid, remaining, just_locked = self.pin_guard.check_pin(pin, pin_hash)
        if valid:
            session_attrs.pop("pending_action", None)
            await self.hass.services.async_call(
                pending["service_domain"],
                pending["service_name"],
                pending["service_data"],
                blocking=True,
                context=context,
            )
            speech = pending["confirm_de"] if is_de else pending["confirm_en"]
            return _build_response(speech, should_end_session=True, session_attributes=session_attrs)

        if just_locked:
            session_attrs.pop("pending_action", None)
            self.hass.bus.async_fire(
                EVENT_PIN_LOCKOUT,
                {
                    "source": "custom_skill",
                    "entity_id": pending.get("entity_id"),
                    "lockout_seconds": self.pin_guard.lockout_seconds,
                },
            )
            mins = max(1, (self.pin_guard.lockout_seconds + 59) // 60)
            speech = (
                f"Falsche PIN. Nach zu vielen Fehlversuchen ist die Eingabe für {mins} Minuten gesperrt."
                if is_de
                else f"Incorrect PIN. Too many failed attempts; locked for {mins} minutes."
            )
            return _build_response(speech, should_end_session=True, session_attributes=session_attrs)

        speech = (
            f"Falsche PIN. Du hast noch {remaining} {'Versuch' if remaining == 1 else 'Versuche'}. Bitte versuche es erneut."
            if is_de
            else f"Incorrect PIN. You have {remaining} {'attempt' if remaining == 1 else 'attempts'} left. Please try again."
        )
        return _build_response(speech, should_end_session=False, session_attributes=session_attrs, reprompt=speech)

    async def _handle_control_device(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
        context: Any,
    ) -> dict[str, Any]:
        """Resolve a device (or automation) and execute or challenge a control command."""
        device_query = _slot_value(intent, "device") or ""
        area_query = _slot_value(intent, "area")
        action_text = _slot_value(intent, "action")
        raw_val = _slot_value(intent, "value")
        unit = (_slot_value(intent, "unit") or "").lower()
        value = _parse_number(raw_val)

        if not device_query and not area_query:
            return _build_response(
                "Welches Gerät soll ich steuern?" if is_de else "Which device should I control?",
                should_end_session=False,
                session_attributes=session_attrs,
            )

        info = self.resolver.resolve(device_query, domains=_CONTROL_DOMAINS, area_query=area_query)
        if info is None:
            return _build_response(
                f"Ich konnte kein passendes Gerät für {device_query or area_query} finden."
                if is_de
                else f"I could not find a matching device for {device_query or area_query}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        action = _classify_control_action(action_text, value)
        state = self.hass.states.get(info.entity_id)
        attrs = (getattr(state, "attributes", {}) or {}) if state else {}
        domain = info.domain

        svc_domain = domain
        svc_name = ""
        svc_data: dict[str, Any] = {"entity_id": info.entity_id}
        sens_action = action
        sens_val: float | None = value
        confirm_de = f"{info.name} wurde geschaltet."
        confirm_en = f"{info.name} has been updated."

        if domain == "light":
            if action == "turn_off":
                svc_name = "turn_off"
                confirm_de, confirm_en = f"{info.name} ist jetzt ausgeschaltet.", f"{info.name} is now off."
            elif action in ("increase", "decrease"):
                cur_pct = round(float(attrs.get("brightness", 128 if state and state.state == "on" else 0)) / 255.0 * 100.0)
                new_pct = max(5, min(100, cur_pct + (20 if action == "increase" else -20)))
                svc_name = "turn_on"
                svc_data["brightness_pct"] = new_pct
                confirm_de = f"{info.name} ist auf {new_pct} Prozent eingestellt."
                confirm_en = f"{info.name} is set to {new_pct} percent."
            elif value is not None:
                pct = max(0, min(100, int(round(value))))
                if pct == 0:
                    svc_name = "turn_off"
                    confirm_de, confirm_en = f"{info.name} ist jetzt ausgeschaltet.", f"{info.name} is now off."
                else:
                    svc_name = "turn_on"
                    svc_data["brightness_pct"] = pct
                    confirm_de = f"{info.name} ist auf {pct} Prozent eingeschaltet."
                    confirm_en = f"{info.name} is set to {pct} percent."
            else:
                svc_name = "toggle" if action == "toggle" else "turn_on"
                confirm_de = f"{info.name} ist jetzt eingeschaltet." if svc_name == "turn_on" else f"{info.name} wurde umgeschaltet."
                confirm_en = f"{info.name} is now on." if svc_name == "turn_on" else f"{info.name} was toggled."

        elif domain in ("switch", "input_boolean"):
            svc_name = "turn_off" if action == "turn_off" else ("toggle" if action == "toggle" else "turn_on")
            confirm_de = f"{info.name} ist jetzt {'ausgeschaltet' if svc_name == 'turn_off' else 'eingeschaltet'}."
            confirm_en = f"{info.name} is now {'off' if svc_name == 'turn_off' else 'on'}."

        elif domain == "cover":
            if action == "stop":
                svc_name = "stop_cover"
                sens_action = "stop"
                confirm_de, confirm_en = f"{info.name} wurde gestoppt.", f"{info.name} was stopped."
            elif value is not None:
                pos = max(0, min(100, int(round(value))))
                svc_name = "set_cover_position"
                svc_data["position"] = pos
                sens_action = "set_position"
                sens_val = pos
                confirm_de = f"{info.name} wird auf {pos} Prozent gefahren."
                confirm_en = f"Setting {info.name} to {pos} percent."
            elif action in ("close", "turn_off", "decrease"):
                svc_name = "close_cover"
                sens_action = "close"
                confirm_de, confirm_en = f"{info.name} wird geschlossen.", f"Closing {info.name}."
            else:
                svc_name = "open_cover"
                sens_action = "open"
                confirm_de, confirm_en = f"{info.name} wird geöffnet.", f"Opening {info.name}."

        elif domain == "lock":
            if action in ("unlock", "open"):
                svc_name = "unlock"
                sens_action = "unlock"
                confirm_de, confirm_en = f"{info.name} wurde aufgeschlossen.", f"{info.name} has been unlocked."
            else:
                svc_name = "lock"
                sens_action = "lock"
                confirm_de, confirm_en = f"{info.name} wurde abgeschlossen.", f"{info.name} has been locked."

        elif domain == "climate":
            if action == "turn_off":
                svc_name = "turn_off"
                confirm_de, confirm_en = f"{info.name} wurde ausgeschaltet.", f"{info.name} has been turned off."
            elif action in ("increase", "decrease"):
                cur = float(attrs.get("temperature", 20.0))
                target = round(cur + (1.0 if action == "increase" else -1.0), 1)
                svc_name = "set_temperature"
                svc_data["temperature"] = target
                t_str = str(target).replace(".", ",")
                confirm_de = f"{info.name} ist auf {t_str} Grad Celsius eingestellt."
                confirm_en = f"{info.name} is set to {target} degrees Celsius."
            elif value is not None:
                svc_name = "set_temperature"
                svc_data["temperature"] = value
                t_str = str(value).replace(".", ",")
                confirm_de = f"{info.name} ist auf {t_str} Grad Celsius eingestellt."
                confirm_en = f"{info.name} is set to {value} degrees Celsius."
            else:
                svc_name = "turn_on"
                confirm_de, confirm_en = f"{info.name} wurde eingeschaltet.", f"{info.name} has been turned on."

        elif domain == "alarm_control_panel":
            if action in ("disarm", "turn_off"):
                svc_name = "alarm_disarm"
                sens_action = "disarm"
                confirm_de, confirm_en = f"{info.name} wurde unscharf geschaltet.", f"{info.name} has been disarmed."
            else:
                svc_map = {"arm_home": "alarm_arm_home", "arm_night": "alarm_arm_night"}
                svc_name = svc_map.get(action, "alarm_arm_away")
                sens_action = svc_name.replace("alarm_", "")
                confirm_de, confirm_en = f"{info.name} wurde scharf geschaltet.", f"{info.name} has been armed."

        elif domain == "fan":
            if action == "turn_off" or value == 0:
                svc_name = "turn_off"
                confirm_de, confirm_en = f"{info.name} ist jetzt ausgeschaltet.", f"{info.name} is now off."
            elif value is not None:
                pct = max(0, min(100, int(round(value))))
                svc_name = "set_percentage"
                svc_data["percentage"] = pct
                confirm_de, confirm_en = f"{info.name} läuft auf {pct} Prozent.", f"{info.name} is set to {pct} percent."
            else:
                svc_name = "turn_on"
                confirm_de, confirm_en = f"{info.name} ist jetzt eingeschaltet.", f"{info.name} is now on."

        elif domain == "media_player":
            if action == "turn_off":
                svc_name = "turn_off"
                confirm_de, confirm_en = f"{info.name} wurde ausgeschaltet.", f"{info.name} has been turned off."
            elif action == "stop":
                svc_name = "media_pause"
                confirm_de, confirm_en = f"{info.name} wurde pausiert.", f"{info.name} has been paused."
            elif value is not None and ("prozent" in unit or "percent" in unit or action == "set_value"):
                vol = max(0, min(100, int(round(value)))) / 100.0
                svc_name = "volume_set"
                svc_data["volume_level"] = vol
                confirm_de = f"Die Lautstärke von {info.name} beträgt jetzt {int(round(value))} Prozent."
                confirm_en = f"{info.name} volume is set to {int(round(value))} percent."
            else:
                svc_name = "turn_on"
                confirm_de, confirm_en = f"{info.name} wurde eingeschaltet.", f"{info.name} has been turned on."

        elif domain == "vacuum":
            svc_name = "return_to_base" if action in ("turn_off", "close") else "start"
            confirm_de = f"{info.name} kehrt zur Station zurück." if svc_name == "return_to_base" else f"{info.name} startet die Reinigung."
            confirm_en = f"{info.name} is returning to dock." if svc_name == "return_to_base" else f"{info.name} started cleaning."

        elif domain == "automation":
            if action == "turn_off":
                svc_name = "turn_off"
                sens_action = "turn_off"
                confirm_de, confirm_en = f"Die Automation {info.name} wurde deaktiviert.", f"Automation {info.name} has been disabled."
            elif action == "turn_on":
                svc_name = "turn_on"
                sens_action = "turn_on"
                confirm_de, confirm_en = f"Die Automation {info.name} wurde aktiviert.", f"Automation {info.name} has been enabled."
            else:
                svc_name = "trigger"
                sens_action = "trigger"
                confirm_de, confirm_en = f"Die Automation {info.name} wurde ausgelöst.", f"Automation {info.name} was triggered."

        elif domain in ("scene", "script"):
            svc_name = "turn_on"
            sens_action = "trigger"
            confirm_de, confirm_en = f"{info.name} wurde gestartet.", f"{info.name} has been activated."

        challenge = self._maybe_require_pin(
            entity_id=info.entity_id,
            action=sens_action,
            service_domain=svc_domain,
            service_name=svc_name,
            service_data=svc_data,
            confirm_speech_de=confirm_de,
            confirm_speech_en=confirm_en,
            session_attrs=session_attrs,
            is_de=is_de,
            action_value=sens_val,
        )
        if challenge is not None:
            return challenge

        await self.hass.services.async_call(svc_domain, svc_name, svc_data, blocking=True, context=context)
        return _build_response(confirm_de if is_de else confirm_en, should_end_session=True, session_attributes=session_attrs)

    async def _handle_query_device(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
    ) -> dict[str, Any]:
        """Answer a current state or sensor query for a specific device."""
        device_query = _slot_value(intent, "device") or _slot_value(intent, "attribute") or ""
        area_query = _slot_value(intent, "area")
        attribute = _slot_value(intent, "attribute")
        full_query = f"{attribute} {device_query}".strip() if attribute and attribute.lower() not in device_query.lower() else device_query

        info = self.resolver.resolve(full_query, area_query=area_query)
        if info is None and device_query:
            info = self.resolver.resolve(device_query, area_query=area_query)

        if info is None:
            return _build_response(
                f"Ich konnte kein Gerät für {full_query or area_query} finden."
                if is_de
                else f"I could not find a device matching {full_query or area_query}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        state = self.hass.states.get(info.entity_id)
        if state is None:
            return _build_response(
                f"Für {info.name} liegt aktuell kein Zustand vor." if is_de else f"No state is available for {info.name}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        speech = self._describe_state(info, state, is_de)
        return _build_response(speech, should_end_session=True, session_attributes=session_attrs)

    def _describe_state(self, info: EntityInfo, state: Any, is_de: bool) -> str:
        """Render a human-friendly German or English description of an entity's live state."""
        raw = str(state.state)
        attrs = getattr(state, "attributes", {}) or {}
        domain = info.domain

        if domain == "light":
            if raw == "on":
                if attrs.get("brightness") is not None:
                    pct = round(float(attrs["brightness"]) / 255.0 * 100.0)
                    return f"{info.name} ist eingeschaltet mit {pct} Prozent Helligkeit." if is_de else f"{info.name} is on at {pct} percent brightness."
                return f"{info.name} ist eingeschaltet." if is_de else f"{info.name} is on."
            return f"{info.name} ist ausgeschaltet." if is_de else f"{info.name} is off."

        if domain in ("switch", "input_boolean", "fan"):
            is_on = raw == "on"
            return f"{info.name} ist {'eingeschaltet' if is_on else 'ausgeschaltet'}." if is_de else f"{info.name} is {'on' if is_on else 'off'}."

        if domain == "cover":
            pos = attrs.get("current_position")
            if pos is not None:
                return f"{info.name} steht aktuell auf {int(round(float(pos)))} Prozent." if is_de else f"{info.name} is currently at {int(round(float(pos)))} percent."
            state_de = "offen" if raw == "open" else "geschlossen"
            return f"{info.name} ist {state_de}." if is_de else f"{info.name} is {raw}."

        if domain == "lock":
            state_de = "abgeschlossen" if raw == "locked" else "aufgeschlossen"
            return f"{info.name} ist {state_de}." if is_de else f"{info.name} is {raw}."

        if domain == "climate":
            cur = attrs.get("current_temperature")
            tgt = attrs.get("temperature")
            if is_de:
                parts = [f"{info.name} steht auf {raw}"]
                if cur is not None:
                    parts.append(f"die aktuelle Temperatur beträgt {str(cur).replace('.', ',')} Grad")
                if tgt is not None:
                    parts.append(f"das Ziel ist {str(tgt).replace('.', ',')} Grad")
                return ", ".join(parts) + "."
            return f"{info.name} is {raw}, current temperature {cur} degrees, target {tgt} degrees."

        if domain == "binary_sensor":
            dev_class = attrs.get("device_class")
            if dev_class in ("door", "window", "garage_door", "opening"):
                word = ("offen" if raw == "on" else "geschlossen") if is_de else ("open" if raw == "on" else "closed")
                return f"{info.name} ist {word}." if is_de else f"{info.name} is {word}."
            word = ("aktiv" if raw == "on" else "inaktiv") if is_de else ("detected" if raw == "on" else "clear")
            return f"{info.name} ist {word}." if is_de else f"{info.name} is {word}."

        unit = attrs.get("unit_of_measurement") or ""
        if is_de:
            val_text = raw.replace(".", ",")
            unit_spoken = {"°C": "Grad Celsius", "%": "Prozent", "W": "Watt", "kWh": "Kilowattstunden"}.get(unit, unit)
            return f"Der Wert von {info.name} beträgt {val_text} {unit_spoken}.".strip()
        return f"The value of {info.name} is {raw} {unit}.".strip()

    async def _handle_area_summary(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
    ) -> dict[str, Any]:
        """Summarize active lights, open windows/doors, or devices in an area."""
        area_query = _slot_value(intent, "area")
        filter_raw = normalize_text(_slot_value(intent, "filter") or "", strip_stopwords=False)

        if area_query:
            entities = self.resolver.resolve_area_entities(area_query)
            if not entities:
                return _build_response(
                    f"Im Bereich {area_query} habe ich keine freigegebenen Geräte gefunden."
                    if is_de
                    else f"I found no exposed devices in {area_query}.",
                    should_end_session=True,
                    session_attributes=session_attrs,
                )
        else:
            entities = self.resolver.list_entities()

        if any(w in filter_raw for w in ("licht", "lampe", "light")):
            active = [e.name for e in entities if e.domain == "light" and (st := self.hass.states.get(e.entity_id)) and st.state == "on"]
            if not active:
                return _build_response("Es sind aktuell keine Lichter eingeschaltet." if is_de else "No lights are currently on.", should_end_session=True, session_attributes=session_attrs)
            joined = ", ".join(active[:8])
            return _build_response(
                f"Folgende Lichter sind eingeschaltet: {joined}." if is_de else f"The following lights are on: {joined}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        if any(w in filter_raw for w in ("fenster", "tuer", "window", "door")):
            wanted_classes = {"window"} if "fenster" in filter_raw or "window" in filter_raw else ({"door", "garage_door"} if "tuer" in filter_raw or "door" in filter_raw else {"window", "door", "garage_door", "opening"})
            opened = [
                e.name
                for e in entities
                if e.domain == "binary_sensor"
                and e.device_class in wanted_classes
                and (st := self.hass.states.get(e.entity_id))
                and st.state == "on"
            ]
            if not opened:
                return _build_response(
                    "Aktuell sind alle abgefragten Fenster und Türen geschlossen." if is_de else "All queried windows and doors are closed.",
                    should_end_session=True,
                    session_attributes=session_attrs,
                )
            joined = ", ".join(opened[:8])
            return _build_response(
                f"Offen sind aktuell: {joined}." if is_de else f"Currently open: {joined}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        # General area summary
        lines: list[str] = []
        for e in entities[:6]:
            st = self.hass.states.get(e.entity_id)
            if st is not None:
                lines.append(self._describe_state(e, st, is_de))
        speech = " ".join(lines) if lines else ("Keine Zustände gefunden." if is_de else "No states found.")
        return _build_response(speech, should_end_session=True, session_attributes=session_attrs)

    async def _handle_trigger_automation(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
        context: Any,
    ) -> dict[str, Any]:
        """Trigger an automation, script, or scene."""
        query = _slot_value(intent, "automation") or ""
        info = self.resolver.resolve(query, domains=_AUTOMATION_DOMAINS)
        if info is None:
            return _build_response(
                f"Ich konnte keine Automation oder Szene namens {query} finden."
                if is_de
                else f"I could not find an automation or scene named {query}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        svc_domain = info.domain
        svc_name = "trigger" if info.domain == "automation" else "turn_on"
        svc_data = {"entity_id": info.entity_id}
        confirm_de = f"{info.name} wurde ausgeführt."
        confirm_en = f"{info.name} has been executed."

        challenge = self._maybe_require_pin(
            entity_id=info.entity_id,
            action="trigger",
            service_domain=svc_domain,
            service_name=svc_name,
            service_data=svc_data,
            confirm_speech_de=confirm_de,
            confirm_speech_en=confirm_en,
            session_attrs=session_attrs,
            is_de=is_de,
        )
        if challenge is not None:
            return challenge

        await self.hass.services.async_call(svc_domain, svc_name, svc_data, blocking=True, context=context)
        return _build_response(confirm_de if is_de else confirm_en, should_end_session=True, session_attributes=session_attrs)

    async def _handle_toggle_automation(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
        context: Any,
    ) -> dict[str, Any]:
        """Enable or disable a Home Assistant automation."""
        query = _slot_value(intent, "automation") or ""
        action = _classify_control_action(_slot_value(intent, "action"), None)
        info = self.resolver.resolve(query, domains={"automation"})
        if info is None:
            return _build_response(
                f"Ich konnte keine Automation namens {query} finden."
                if is_de
                else f"I could not find an automation named {query}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        enable = action not in ("turn_off", "close", "stop")
        svc_name = "turn_on" if enable else "turn_off"
        confirm_de = f"Die Automation {info.name} wurde {'aktiviert' if enable else 'deaktiviert'}."
        confirm_en = f"Automation {info.name} has been {'enabled' if enable else 'disabled'}."

        challenge = self._maybe_require_pin(
            entity_id=info.entity_id,
            action=svc_name,
            service_domain="automation",
            service_name=svc_name,
            service_data={"entity_id": info.entity_id},
            confirm_speech_de=confirm_de,
            confirm_speech_en=confirm_en,
            session_attrs=session_attrs,
            is_de=is_de,
        )
        if challenge is not None:
            return challenge

        await self.hass.services.async_call("automation", svc_name, {"entity_id": info.entity_id}, blocking=True, context=context)
        return _build_response(confirm_de if is_de else confirm_en, should_end_session=True, session_attributes=session_attrs)

    async def _handle_query_automation(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
    ) -> dict[str, Any]:
        """Report status/last_triggered of a specific automation or list recent/disabled automations."""
        query = _slot_value(intent, "automation")
        query_type = normalize_text(_slot_value(intent, "query_type") or "", strip_stopwords=False)

        if query:
            info = self.resolver.resolve(query, domains={"automation"})
            if info is None:
                return _build_response(
                    f"Ich konnte keine Automation namens {query} finden."
                    if is_de
                    else f"I could not find an automation named {query}.",
                    should_end_session=True,
                    session_attributes=session_attrs,
                )
            st = self.hass.states.get(info.entity_id)
            if st is None:
                return _build_response("Status nicht verfügbar." if is_de else "Status unavailable.", should_end_session=True)
            active = st.state == "on"
            last_trig = _format_last_triggered((getattr(st, "attributes", {}) or {}).get("last_triggered"), is_de)
            speech = (
                f"Die Automation {info.name} ist {'aktiviert' if active else 'deaktiviert'} und wurde zuletzt {last_trig} ausgelöst."
                if is_de
                else f"Automation {info.name} is {'enabled' if active else 'disabled'} and was last triggered {last_trig}."
            )
            return _build_response(speech, should_end_session=True, session_attributes=session_attrs)

        automations = self.resolver.list_entities(domains={"automation"})
        if "deaktiviert" in query_type or "disabled" in query_type or "aus" in query_type:
            disabled = [a.name for a in automations if (st := self.hass.states.get(a.entity_id)) and st.state == "off"]
            if not disabled:
                return _build_response("Es sind keine Automationen deaktiviert." if is_de else "No automations are disabled.", should_end_session=True)
            return _build_response(
                f"Deaktivierte Automationen: {', '.join(disabled[:8])}." if is_de else f"Disabled automations: {', '.join(disabled[:8])}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        # Default: recently triggered automations
        triggered: list[tuple[str, str]] = []
        for a in automations:
            st = self.hass.states.get(a.entity_id)
            lt = (getattr(st, "attributes", {}) or {}).get("last_triggered") if st else None
            if lt:
                triggered.append((str(lt), a.name))
        triggered.sort(reverse=True)
        if not triggered:
            return _build_response(
                f"Es sind {len(automations)} Automationen freigegeben, aber keine hat bisher einen Auslösezeitpunkt."
                if is_de
                else f"There are {len(automations)} automations exposed, none triggered yet.",
                should_end_session=True,
                session_attributes=session_attrs,
            )
        top_names = ", ".join(name for _, name in triggered[:5])
        return _build_response(
            f"Zuletzt ausgelöste Automationen: {top_names}." if is_de else f"Recently triggered automations: {top_names}.",
            should_end_session=True,
            session_attributes=session_attrs,
        )

    async def _handle_query_statistics(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
    ) -> dict[str, Any]:
        """Resolve a sensor/entity and query Home Assistant Recorder LTS / History statistics."""
        sensor_query = _slot_value(intent, "sensor") or ""
        area_query = _slot_value(intent, "area")
        metric = _slot_value(intent, "metric") or "auto"
        timeframe_text = _slot_value(intent, "timeframe")
        date_slot = _slot_value(intent, "date")
        duration_slot = _slot_value(intent, "duration")

        info = self.resolver.resolve(sensor_query, area_query=area_query, prefer_statistics=True)
        if info is None:
            return _build_response(
                f"Ich konnte keinen Sensor für die Statistik {sensor_query or area_query} finden."
                if is_de
                else f"I could not find a sensor for statistics matching {sensor_query or area_query}.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        locale = "de-DE" if is_de else "en-US"
        window = parse_timeframe(timeframe_text=timeframe_text, date_slot=date_slot, duration_slot=duration_slot)
        res = await async_query_statistics(self.hass, info, metric=metric, window=window, locale=locale)
        speech = format_statistics_speech(res, locale=locale)
        return _build_response(
            speech,
            should_end_session=True,
            session_attributes=session_attrs,
            card_title=f"Statistik: {info.name}" if is_de else f"Statistics: {info.name}",
            card_content=speech,
        )

    async def _handle_assist_query(
        self,
        intent: dict[str, Any],
        session_attrs: dict[str, Any],
        is_de: bool,
        context: Any,
    ) -> dict[str, Any]:
        """Forward a free-form query to Home Assistant Assist."""
        cfg = self._merged_config()
        if not bool(cfg.get(CONF_ENABLE_ASSIST_FALLBACK, DEFAULT_ENABLE_ASSIST_FALLBACK)):
            return _build_response(
                "Home Assistant Assist ist in den Optionen von HA Alexa Bridge deaktiviert."
                if is_de
                else "Home Assistant Assist is disabled in HA Alexa Bridge options.",
                should_end_session=True,
                session_attributes=session_attrs,
            )

        query = _slot_value(intent, "query") or ""
        conv_id = session_attrs.get("assist_conversation_id")
        agent_id = cfg.get(CONF_ASSIST_AGENT_ID) or None

        speech, new_conv_id, continue_conv = await async_ask_assist(
            self.hass,
            text=query,
            language="de" if is_de else "en",
            conversation_id=conv_id,
            agent_id=agent_id,
            context=context,
        )
        new_attrs = dict(session_attrs)
        if new_conv_id:
            new_attrs["assist_conversation_id"] = new_conv_id
        return _build_response(
            speech,
            should_end_session=not continue_conv,
            session_attributes=new_attrs,
            reprompt=("Noch eine Frage?" if is_de else "Anything else?") if continue_conv else None,
        )
