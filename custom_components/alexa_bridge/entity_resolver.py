"""German/English fuzzy entity, area, automation, and statistic alias resolver."""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import re
from typing import Any

from .const import (
    CONF_EXCLUDE_ENTITIES,
    CONF_EXPOSED_DOMAINS,
    CONF_INCLUDE_ENTITIES,
    CONF_STATISTIC_ALIASES,
    DEFAULT_EXPOSED_DOMAINS,
)

_UMLAUT_TRANS = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
    "à": "a",
    "á": "a",
    "â": "a",
    "é": "e",
    "è": "e",
    "ê": "e",
    "í": "i",
    "ó": "o",
    "ú": "u",
})

_STOP_WORDS = frozenset({
    "der",
    "die",
    "das",
    "den",
    "dem",
    "des",
    "ein",
    "eine",
    "einen",
    "einem",
    "einer",
    "im",
    "in",
    "am",
    "an",
    "auf",
    "vom",
    "von",
    "zu",
    "zum",
    "zur",
    "fuer",
    "fur",
    "und",
    "mit",
    "the",
    "a",
    "of",
    "at",
    "on",
    "for",
    "my",
    "mein",
    "meine",
    "meinen",
})

_DEVICE_CLASS_SYNONYMS: dict[str, tuple[str, ...]] = {
    "temperature": ("temperatur", "temp", "waerme", "klima", "temperature", "grad"),
    "humidity": ("luftfeuchtigkeit", "feuchtigkeit", "feuchte", "humidity"),
    "energy": (
        "stromverbrauch",
        "energieverbrauch",
        "energie",
        "strom",
        "verbrauch",
        "solarertrag",
        "ertrag",
        "pv",
        "energy",
        "kwh",
    ),
    "power": ("leistung", "watt", "wattzahl", "power", "stromleistung"),
    "gas": ("gas", "gasverbrauch"),
    "water": ("wasser", "wasserverbrauch", "water"),
    "battery": ("batterie", "akku", "ladestand", "battery"),
    "illuminance": ("helligkeit", "lichtstaerke", "lux", "illuminance"),
    "carbon_dioxide": ("co2", "kohlendioxid", "luftqualitaet"),
    "door": ("tuer", "tuere", "haustuer", "door"),
    "window": ("fenster", "window"),
    "motion": ("bewegung", "bewegungsmelder", "praesenz", "motion", "occupancy"),
}


def normalize_text(text: str, strip_stopwords: bool = True) -> str:
    """Normalize text for German/English matching (lowercase, umlaut expansion, punctuation removal)."""
    if not text:
        return ""
    lowered = text.lower().translate(_UMLAUT_TRANS)
    cleaned = re.sub(r"[^a-z0-9]+", " ", lowered).strip()
    if not strip_stopwords:
        return cleaned
    tokens = [tok for tok in cleaned.split() if tok not in _STOP_WORDS]
    return " ".join(tokens) if tokens else cleaned


@dataclass(slots=True)
class EntityInfo:
    """Metadata describing an exposed Home Assistant entity."""

    entity_id: str
    domain: str
    name: str
    aliases: list[str] = field(default_factory=list)
    area_name: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    unit: str | None = None


class EntityResolver:
    """Resolve voice queries and exposure rules against Home Assistant states and registries."""

    def __init__(self, hass: Any, config: dict[str, Any] | None = None) -> None:
        self.hass = hass
        self._config: dict[str, Any] = {}
        self.exposed_domains: set[str] = set(DEFAULT_EXPOSED_DOMAINS)
        self.include_entities: set[str] = set()
        self.exclude_entities: set[str] = set()
        self.statistic_aliases: dict[str, str] = {}
        self.update_config(config or {})

    def update_config(self, config: dict[str, Any]) -> None:
        """Update exposure filters and statistic alias mappings."""
        self._config = dict(config)
        domains = config.get(CONF_EXPOSED_DOMAINS)
        self.exposed_domains = (
            set(domains) if domains is not None else set(DEFAULT_EXPOSED_DOMAINS)
        )
        self.include_entities = {
            e.strip() for e in config.get(CONF_INCLUDE_ENTITIES, []) if isinstance(e, str) and e.strip()
        }
        self.exclude_entities = {
            e.strip() for e in config.get(CONF_EXCLUDE_ENTITIES, []) if isinstance(e, str) and e.strip()
        }
        raw_aliases = config.get(CONF_STATISTIC_ALIASES, {}) or {}
        self.statistic_aliases = {
            normalize_text(k): v.strip()
            for k, v in raw_aliases.items()
            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        }

    def is_entity_exposed(self, entity_id: str, hidden_or_disabled: bool = False) -> bool:
        """Return True if an entity should be exposed to Alexa."""
        if entity_id in self.exclude_entities:
            return False
        if entity_id in self.include_entities:
            return True
        if hidden_or_disabled:
            return False
        domain = entity_id.split(".", 1)[0] if "." in entity_id else ""
        return domain in self.exposed_domains

    def _get_registry_lookup(self) -> tuple[Any, Any, Any]:
        """Safely retrieve Home Assistant entity, device, and area registries if available."""
        try:
            from homeassistant.helpers import (
                area_registry as ar,
                device_registry as dr,
                entity_registry as er,
            )

            return er.async_get(self.hass), dr.async_get(self.hass), ar.async_get(self.hass)
        except Exception:  # noqa: BLE001
            return None, None, None

    def _build_entity_info(self, state: Any, ent_reg: Any, dev_reg: Any, area_reg: Any) -> EntityInfo | None:
        """Convert a State object and optional registry entries into EntityInfo if exposed."""
        entity_id = state.entity_id
        hidden_or_disabled = False
        aliases: list[str] = []
        area_name: str | None = None

        if ent_reg is not None:
            er_entry = ent_reg.async_get(entity_id)
            if er_entry is not None:
                if getattr(er_entry, "disabled_by", None) is not None or getattr(er_entry, "hidden_by", None) is not None:
                    hidden_or_disabled = True
                raw_aliases = getattr(er_entry, "aliases", None) or ()
                aliases.extend(str(a) for a in raw_aliases if a)
                area_id = getattr(er_entry, "area_id", None)
                if not area_id and getattr(er_entry, "device_id", None) and dev_reg is not None:
                    dev_entry = dev_reg.async_get(er_entry.device_id)
                    if dev_entry is not None:
                        area_id = getattr(dev_entry, "area_id", None)
                if area_id and area_reg is not None:
                    area_entry = area_reg.async_get_area(area_id)
                    if area_entry is not None:
                        area_name = getattr(area_entry, "name", None)

        if not self.is_entity_exposed(entity_id, hidden_or_disabled=hidden_or_disabled):
            return None

        attrs = getattr(state, "attributes", {}) or {}
        if area_name is None and isinstance(attrs.get("area_name"), str):
            area_name = attrs["area_name"]
        if isinstance(attrs.get("aliases"), (list, tuple, set)):
            aliases.extend(str(a) for a in attrs["aliases"] if a)

        friendly_name = attrs.get("friendly_name") or entity_id.split(".", 1)[-1].replace("_", " ")
        domain = entity_id.split(".", 1)[0]
        return EntityInfo(
            entity_id=entity_id,
            domain=domain,
            name=str(friendly_name),
            aliases=aliases,
            area_name=area_name,
            device_class=attrs.get("device_class"),
            state_class=attrs.get("state_class"),
            unit=attrs.get("unit_of_measurement"),
        )

    def list_entities(self, domains: set[str] | None = None) -> list[EntityInfo]:
        """Return all exposed entities, optionally filtered by domain."""
        ent_reg, dev_reg, area_reg = self._get_registry_lookup()
        results: list[EntityInfo] = []
        for state in self.hass.states.async_all():
            info = self._build_entity_info(state, ent_reg, dev_reg, area_reg)
            if info is None:
                continue
            if domains is not None and info.domain not in domains:
                continue
            results.append(info)
        return results

    def get_entity_info(self, entity_id: str) -> EntityInfo | None:
        """Return EntityInfo for a single exposed entity_id."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        ent_reg, dev_reg, area_reg = self._get_registry_lookup()
        return self._build_entity_info(state, ent_reg, dev_reg, area_reg)

    def _score_candidate(
        self,
        norm_query: str,
        query_tokens: list[str],
        norm_area_query: str,
        info: EntityInfo,
        prefer_statistics: bool,
    ) -> float:
        """Compute fuzzy similarity score between a query and an EntityInfo."""
        if not norm_query and not norm_area_query:
            return 0.0

        norm_name = normalize_text(info.name)
        norm_obj = normalize_text(info.entity_id.split(".", 1)[-1].replace("_", " "))
        norm_area = normalize_text(info.area_name or "")
        norm_aliases = [normalize_text(a) for a in info.aliases if normalize_text(a)]

        # Area mismatch penalty if caller explicitly specified an area
        if norm_area_query:
            area_matches = (
                (norm_area and (norm_area_query == norm_area or norm_area_query in norm_area))
                or (norm_area_query in norm_name)
                or (norm_area_query in norm_obj)
            )
            if not area_matches:
                return 0.0

        combined_target = f"{norm_name} {norm_area}".strip() if norm_area else norm_name
        candidates = [norm_name, norm_obj, *norm_aliases]
        if norm_area:
            candidates.append(f"{norm_name} {norm_area}")
            candidates.append(f"{norm_area} {norm_name}")

        best = 0.0
        for cand in candidates:
            if not cand:
                continue
            if norm_query and norm_query == cand:
                best = max(best, 0.98)
            elif norm_query:
                seq = difflib.SequenceMatcher(None, norm_query, cand).ratio()
                cand_tokens = set(cand.split())
                q_set = set(query_tokens)
                if q_set and cand_tokens:
                    overlap = len(q_set & cand_tokens) / len(q_set | cand_tokens)
                    containment = len(q_set & cand_tokens) / len(q_set)
                else:
                    overlap = 0.0
                    containment = 0.0
                score = max(seq, 0.55 * containment + 0.45 * overlap)
                if norm_query in cand or cand in norm_query:
                    score = max(score, 0.85 * min(len(norm_query), len(cand)) / max(len(norm_query), len(cand)) + 0.15)
                best = max(best, score)

        # Cross-match query tokens distributed across name + area
        if norm_area and query_tokens:
            combined_tokens = set(combined_target.split()) | set(norm_obj.split())
            q_set = set(query_tokens)
            if q_set.issubset(combined_tokens):
                best = max(best, 0.92)
            elif len(q_set & combined_tokens) >= 1 and len(q_set) > 1:
                ratio = len(q_set & combined_tokens) / len(q_set)
                best = max(best, 0.60 + 0.30 * ratio)

        # Device class synonym boost (for sensors/binary sensors)
        if info.device_class and info.device_class in _DEVICE_CLASS_SYNONYMS:
            synonyms = _DEVICE_CLASS_SYNONYMS[info.device_class]
            if any(tok in synonyms for tok in query_tokens):
                best += 0.12
                if norm_area and any(tok in norm_area for tok in query_tokens):
                    best += 0.12

        if prefer_statistics and info.domain == "sensor":
            if info.state_class in ("total", "total_increasing", "measurement"):
                best += 0.08
            else:
                best += 0.03

        if best > 0 and norm_area_query and norm_area == norm_area_query:
            best += 0.05

        return min(best, 1.0)

    def resolve(
        self,
        query: str,
        domains: set[str] | None = None,
        area_query: str | None = None,
        prefer_statistics: bool = False,
        min_score: float = 0.62,
    ) -> EntityInfo | None:
        """Resolve a voice query to the best matching exposed EntityInfo."""
        norm_query = normalize_text(query)
        norm_area_query = normalize_text(area_query or "")

        # 1. Exact statistic alias lookup
        combined_key = normalize_text(f"{query} {area_query or ''}".strip())
        for key in (norm_query, combined_key):
            if key and key in self.statistic_aliases:
                target_id = self.statistic_aliases[key]
                info = self.get_entity_info(target_id)
                if info is not None and (domains is None or info.domain in domains):
                    return info

        # 2. Fuzzy scoring across all exposed entities
        entities = self.list_entities(domains=domains)
        if not entities:
            return None

        query_tokens = norm_query.split()
        best_info: EntityInfo | None = None
        best_score = 0.0

        for info in entities:
            score = self._score_candidate(
                norm_query=norm_query,
                query_tokens=query_tokens,
                norm_area_query=norm_area_query,
                info=info,
                prefer_statistics=prefer_statistics,
            )
            if score > best_score:
                best_score = score
                best_info = info

        if best_score >= min_score:
            return best_info
        return None

    def resolve_area_entities(
        self,
        area_query: str,
        domains: set[str] | None = None,
    ) -> list[EntityInfo]:
        """Return all exposed entities belonging to the requested area."""
        norm_area_query = normalize_text(area_query)
        if not norm_area_query:
            return []

        matched: list[EntityInfo] = []
        for info in self.list_entities(domains=domains):
            norm_area = normalize_text(info.area_name or "")
            norm_name = normalize_text(info.name)
            norm_obj = normalize_text(info.entity_id.split(".", 1)[-1].replace("_", " "))
            if norm_area and (
                norm_area == norm_area_query
                or difflib.SequenceMatcher(None, norm_area, norm_area_query).ratio() >= 0.80
            ):
                matched.append(info)
            elif not norm_area and (norm_area_query in norm_name or norm_area_query in norm_obj):
                matched.append(info)
        return matched
