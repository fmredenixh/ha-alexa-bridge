"""Home Assistant Assist (conversation) bridge for Alexa Custom Skill."""

from __future__ import annotations

import logging
import re
from typing import Any

_LOGGER = logging.getLogger(__name__)

_MAX_SPEECH_CHARS = 6000


def clean_speech_for_alexa(text: str) -> str:
    """Strip Markdown formatting and normalize whitespace for clean Alexa TTS output."""
    if not text:
        return ""
    cleaned = re.sub(r"```[\s\S]*?```", " ", text)
    cleaned = cleaned.replace("`", "")
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*[-*+]\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("*", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > _MAX_SPEECH_CHARS:
        cleaned = cleaned[: _MAX_SPEECH_CHARS - 3].rstrip() + "..."
    return cleaned


async def async_ask_assist(
    hass: Any,
    text: str,
    language: str = "de",
    conversation_id: str | None = None,
    agent_id: str | None = None,
    context: Any = None,
) -> tuple[str, str | None, bool]:
    """Forward a natural-language query to Home Assistant's conversation.process service."""
    is_de = language.lower().startswith("de")
    query = (text or "").strip()
    if not query:
        return (
            "Bitte sage mir, was ich Home Assistant Assist fragen soll."
            if is_de
            else "Please tell me what to ask Home Assistant Assist.",
            conversation_id,
            True,
        )

    service_data: dict[str, Any] = {
        "text": query,
        "language": "de" if is_de else "en",
    }
    if agent_id and agent_id.strip():
        service_data["agent_id"] = agent_id.strip()
    if conversation_id:
        service_data["conversation_id"] = conversation_id

    try:
        result = await hass.services.async_call(
            "conversation",
            "process",
            service_data,
            blocking=True,
            context=context,
            return_response=True,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Home Assistant Assist call failed: %s", err)
        return (
            "Der Home Assistant Assistent konnte die Anfrage gerade nicht verarbeiten."
            if is_de
            else "Home Assistant Assist could not process the request right now.",
            conversation_id,
            False,
        )

    speech_raw = ""
    new_conv_id = conversation_id
    continue_conv = False

    if isinstance(result, dict):
        speech_raw = (
            result.get("response", {})
            .get("speech", {})
            .get("plain", {})
            .get("speech", "")
        )
        new_conv_id = result.get("conversation_id") or conversation_id
        continue_conv = bool(result.get("continue_conversation", False))

    speech = clean_speech_for_alexa(str(speech_raw or ""))
    if not speech:
        speech = (
            "Der Assistent hat leider keine Antwort zurückgegeben."
            if is_de
            else "Home Assistant Assist did not return an answer."
        )
    return speech, new_conv_id, continue_conv
