"""Recorder Long-Term Statistics & History query engine with German/English formatting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from typing import Any

from .entity_resolver import EntityInfo, normalize_text

_GERMAN_NUMBERS: dict[str, int] = {
    "ein": 1,
    "eine": 1,
    "einen": 1,
    "einer": 1,
    "one": 1,
    "zwei": 2,
    "two": 2,
    "drei": 3,
    "three": 3,
    "vier": 4,
    "four": 4,
    "fuenf": 5,
    "five": 5,
    "sechs": 6,
    "six": 6,
    "sieben": 7,
    "seven": 7,
    "acht": 8,
    "eight": 8,
    "neun": 9,
    "nine": 9,
    "zehn": 10,
    "ten": 10,
    "elf": 11,
    "eleven": 11,
    "zwoelf": 12,
    "twelve": 12,
    "vierzehn": 14,
    "fourteen": 14,
    "vierundzwanzig": 24,
    "dreissig": 30,
    "thirty": 30,
}

_ACTIVE_STATES = frozenset({"on", "open", "detected", "home", "playing", "unlocked", "true", "active"})

_SPOKEN_UNITS_DE: dict[str, str] = {
    "kWh": "Kilowattstunden",
    "Wh": "Wattstunden",
    "MWh": "Megawattstunden",
    "W": "Watt",
    "kW": "Kilowatt",
    "°C": "Grad Celsius",
    "°F": "Grad Fahrenheit",
    "%": "Prozent",
    "m³": "Kubikmeter",
    "m3": "Kubikmeter",
    "L": "Liter",
    "l": "Liter",
    "lx": "Lux",
    "hPa": "Hektopascal",
    "ppm": "Parts per Million",
    "V": "Volt",
    "A": "Ampere",
    "km/h": "Kilometer pro Stunde",
    "EUR": "Euro",
    "€": "Euro",
}

_SPOKEN_UNITS_EN: dict[str, str] = {
    "kWh": "kilowatt hours",
    "Wh": "watt hours",
    "MWh": "megawatt hours",
    "W": "watts",
    "kW": "kilowatts",
    "°C": "degrees Celsius",
    "°F": "degrees Fahrenheit",
    "%": "percent",
    "m³": "cubic meters",
    "m3": "cubic meters",
    "L": "liters",
    "l": "liters",
    "lx": "lux",
    "hPa": "hectopascals",
    "V": "volts",
    "A": "amperes",
    "EUR": "euros",
    "€": "euros",
}


@dataclass(slots=True)
class TimeframeWindow:
    """Resolved time range and Recorder aggregation period."""

    start: datetime
    end: datetime
    period: str
    label_de: str
    label_en: str


@dataclass(slots=True)
class StatisticsResult:
    """Computed statistics result ready for speech/card formatting."""

    entity_id: str
    friendly_name: str
    metric: str
    timeframe_label: str
    value: float | int | str | None
    unit: str | None
    summary: dict[str, Any]


def _pick_period(start: datetime, end: datetime) -> str:
    """Select an appropriate Home Assistant Recorder statistics period."""
    span_hours = max(0.0, (end - start).total_seconds() / 3600.0)
    if span_hours <= 3.0:
        return "5minute"
    if span_hours <= 48.0:
        return "hour"
    if span_hours <= 90.0 * 24.0:
        return "day"
    return "month"


def _parse_iso_duration(duration_str: str) -> timedelta | None:
    """Parse Alexa AMAZON.DURATION subset such as PT1H, PT24H, P7D, P1W, P1M."""
    match = re.fullmatch(
        r"P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?",
        duration_str.strip().upper(),
    )
    if not match:
        return None
    years, months, weeks, days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    total_days = years * 365 + months * 30 + weeks * 7 + days
    delta = timedelta(days=total_days, hours=hours, minutes=minutes, seconds=seconds)
    return delta if delta.total_seconds() > 0 else None


def _parse_alexa_date(date_str: str, ref: datetime) -> TimeframeWindow | None:
    """Parse Alexa AMAZON.DATE values (YYYY-MM-DD, YYYY-Www, YYYY-MM, YYYY)."""
    raw = date_str.strip().upper()
    tz = ref.tzinfo or timezone.utc

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        dt = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=tz)
        end = dt + timedelta(days=1)
        if end > ref and dt <= ref:
            end = ref
        label = dt.strftime("%d.%m.%Y")
        return TimeframeWindow(dt, end, _pick_period(dt, end), f"am {label}", f"on {raw}")

    week_match = re.fullmatch(r"(\d{4})-W(\d{2})(?:-WE)?", raw)
    if week_match:
        year, week = int(week_match.group(1)), int(week_match.group(2))
        start = datetime.fromisocalendar(year, week, 1).replace(tzinfo=tz)
        end = start + timedelta(days=7)
        if end > ref and start <= ref:
            end = ref
        return TimeframeWindow(start, end, _pick_period(start, end), f"in Kalenderwoche {week}", f"in week {week}")

    month_match = re.fullmatch(r"(\d{4})-(\d{2})", raw)
    if month_match:
        year, month = int(month_match.group(1)), int(month_match.group(2))
        start = datetime(year, month, 1, tzinfo=tz)
        if month == 12:
            end = datetime(year + 1, 1, 1, tzinfo=tz)
        else:
            end = datetime(year, month + 1, 1, tzinfo=tz)
        if end > ref and start <= ref:
            end = ref
        return TimeframeWindow(start, end, _pick_period(start, end), f"im Monat {month:02d}/{year}", f"in {raw}")

    if re.fullmatch(r"\d{4}", raw):
        year = int(raw)
        start = datetime(year, 1, 1, tzinfo=tz)
        end = datetime(year + 1, 1, 1, tzinfo=tz)
        if end > ref and start <= ref:
            end = ref
        return TimeframeWindow(start, end, _pick_period(start, end), f"im Jahr {year}", f"in {year}")

    return None


def parse_timeframe(
    timeframe_text: str | None = None,
    date_slot: str | None = None,
    duration_slot: str | None = None,
    now: datetime | None = None,
) -> TimeframeWindow:
    """Parse German/English timeframe text, AMAZON.DATE, or AMAZON.DURATION into a TimeframeWindow."""
    ref = now or datetime.now().astimezone()
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    if duration_slot:
        delta = _parse_iso_duration(duration_slot)
        if delta is not None:
            start = ref - delta
            hours = int(delta.total_seconds() // 3600)
            days = delta.days
            if days >= 1:
                lbl_de = f"in den letzten {days} Tagen"
                lbl_en = f"in the last {days} days"
            else:
                lbl_de = f"in den letzten {max(1, hours)} Stunden"
                lbl_en = f"in the last {max(1, hours)} hours"
            return TimeframeWindow(start, ref, _pick_period(start, ref), lbl_de, lbl_en)

    if date_slot:
        parsed_date = _parse_alexa_date(date_slot, ref)
        if parsed_date is not None:
            return parsed_date

    norm = normalize_text(timeframe_text or "", strip_stopwords=False)
    today_start = ref.replace(hour=0, minute=0, second=0, microsecond=0)

    if not norm or "heute" in norm or "today" in norm:
        return TimeframeWindow(today_start, ref, _pick_period(today_start, ref), "heute", "today")

    if "vorgestern" in norm or "day before yesterday" in norm:
        start = today_start - timedelta(days=2)
        end = today_start - timedelta(days=1)
        return TimeframeWindow(start, end, _pick_period(start, end), "vorgestern", "the day before yesterday")

    if "gestern" in norm or "yesterday" in norm:
        start = today_start - timedelta(days=1)
        return TimeframeWindow(start, today_start, _pick_period(start, today_start), "gestern", "yesterday")

    if "diese woche" in norm or "dieser woche" in norm or "this week" in norm:
        start = today_start - timedelta(days=today_start.weekday())
        return TimeframeWindow(start, ref, _pick_period(start, ref), "diese Woche", "this week")

    if "letzte woche" in norm or "letzten woche" in norm or "last week" in norm:
        this_week = today_start - timedelta(days=today_start.weekday())
        start = this_week - timedelta(days=7)
        return TimeframeWindow(start, this_week, _pick_period(start, this_week), "letzte Woche", "last week")

    if "dieser monat" in norm or "diesen monat" in norm or "diesem monat" in norm or "this month" in norm:
        start = today_start.replace(day=1)
        return TimeframeWindow(start, ref, _pick_period(start, ref), "diesen Monat", "this month")

    if "letzter monat" in norm or "letzten monat" in norm or "letztem monat" in norm or "last month" in norm:
        this_month_start = today_start.replace(day=1)
        prev_month_end = this_month_start
        last_day_prev = this_month_start - timedelta(days=1)
        start = last_day_prev.replace(day=1)
        return TimeframeWindow(start, prev_month_end, _pick_period(start, prev_month_end), "letzten Monat", "last month")

    if "dieses jahr" in norm or "diesem jahr" in norm or "this year" in norm:
        start = today_start.replace(month=1, day=1)
        return TimeframeWindow(start, ref, _pick_period(start, ref), "dieses Jahr", "this year")

    if "letztes jahr" in norm or "letztem jahr" in norm or "last year" in norm:
        this_year = today_start.replace(month=1, day=1)
        start = this_year.replace(year=this_year.year - 1)
        return TimeframeWindow(start, this_year, _pick_period(start, this_year), "letztes Jahr", "last year")

    # Relative "letzte N stunden/tage/wochen/monate" or "last N hours/days/weeks/months"
    rel_match = re.search(
        r"(?:letzte[nsr]?|vergangene[nsr]?|last|past)\s+([a-z0-9]+)\s+(stunde[n]?|hour[s]?|tag(?:e|en)?|day[s]?|woche[n]?|week[s]?|monat(?:e|en)?|month[s]?)",
        norm,
    )
    if rel_match:
        raw_num, unit = rel_match.group(1), rel_match.group(2)
        count = int(raw_num) if raw_num.isdigit() else _GERMAN_NUMBERS.get(raw_num, 1)
        count = max(1, count)
        if unit.startswith(("stunde", "hour")):
            start = ref - timedelta(hours=count)
            lbl_de = "in der letzten Stunde" if count == 1 else f"in den letzten {count} Stunden"
            lbl_en = "in the last hour" if count == 1 else f"in the last {count} hours"
        elif unit.startswith(("tag", "day")):
            start = ref - timedelta(days=count)
            lbl_de = "am letzten Tag" if count == 1 else f"in den letzten {count} Tagen"
            lbl_en = "in the last day" if count == 1 else f"in the last {count} days"
        elif unit.startswith(("woche", "week")):
            start = ref - timedelta(weeks=count)
            lbl_de = "in der letzten Woche" if count == 1 else f"in den letzten {count} Wochen"
            lbl_en = "in the last week" if count == 1 else f"in the last {count} weeks"
        else:
            start = ref - timedelta(days=count * 30)
            lbl_de = "im letzten Monat" if count == 1 else f"in den letzten {count} Monaten"
            lbl_en = "in the last month" if count == 1 else f"in the last {count} months"
        return TimeframeWindow(start, ref, _pick_period(start, ref), lbl_de, lbl_en)

    if "stunde" in norm or "hour" in norm:
        start = ref - timedelta(hours=1)
        return TimeframeWindow(start, ref, _pick_period(start, ref), "in der letzten Stunde", "in the last hour")

    return TimeframeWindow(today_start, ref, _pick_period(today_start, ref), "heute", "today")


def normalize_metric(metric_text: str | None) -> str:
    """Normalize German/English metric descriptions to auto/sum/mean/min/max/count."""
    norm = normalize_text(metric_text or "", strip_stopwords=False)
    if not norm:
        return "auto"
    if any(k in norm for k in ("sum", "summe", "verbrauch", "ertrag", "gesamt", "total")):
        return "sum"
    if any(k in norm for k in ("durchschnitt", "mittel", "average", "avg", "mean")):
        return "mean"
    if any(k in norm for k in ("min", "minimum", "minimal", "niedrig", "tief", "kleinst", "lowest")):
        return "min"
    if any(k in norm for k in ("max", "maximum", "maximal", "hoechst", "spitze", "peak", "highest")):
        return "max"
    if any(k in norm for k in ("anzahl", "wie oft", "haeufigkeit", "count", "times")):
        return "count"
    return "auto"


def _compute_lts_summary(rows: list[dict[str, Any]], entity_info: EntityInfo) -> dict[str, Any]:
    """Aggregate Recorder LTS buckets into sum/mean/min/max."""
    means = [float(r["mean"]) for r in rows if r.get("mean") is not None]
    mins = [float(r["min"]) for r in rows if r.get("min") is not None]
    maxs = [float(r["max"]) for r in rows if r.get("max") is not None]
    changes = [float(r["change"]) for r in rows if r.get("change") is not None]
    sums = [float(r["sum"]) for r in rows if r.get("sum") is not None]
    states = [float(r["state"]) for r in rows if r.get("state") is not None]

    total_sum: float | None = None
    if changes:
        total_sum = sum(changes)
    elif len(sums) >= 2:
        total_sum = sums[-1] - sums[0]
    elif len(sums) == 1 and entity_info.state_class in ("total", "total_increasing"):
        total_sum = sums[0]

    return {
        "sum": total_sum,
        "mean": (sum(means) / len(means)) if means else ((sum(states) / len(states)) if states else None),
        "min": min(mins) if mins else (min(states) if states else None),
        "max": max(maxs) if maxs else (max(states) if states else None),
        "count": None,
        "current": states[-1] if states else None,
        "source": "lts",
        "data_points": len(rows),
    }


def _compute_history_summary(states: list[Any], entity_info: EntityInfo) -> dict[str, Any]:
    """Compute numeric summary and active-state transition count from Recorder state history."""
    numeric_vals: list[float] = []
    transitions = 0
    prev_active: bool | None = None
    prev_triggered: Any = None

    for st in states:
        raw_state = str(getattr(st, "state", "")).lower()
        attrs = getattr(st, "attributes", {}) or {}

        if entity_info.domain == "automation":
            last_trig = attrs.get("last_triggered")
            if last_trig and last_trig != prev_triggered:
                if prev_triggered is not None or len(states) == 1:
                    transitions += 1
                prev_triggered = last_trig
        else:
            is_active = raw_state in _ACTIVE_STATES
            if is_active and prev_active is False:
                transitions += 1
            elif is_active and prev_active is None:
                transitions += 1
            prev_active = is_active

        try:
            numeric_vals.append(float(raw_state))
        except (TypeError, ValueError):
            continue

    delta: float | None = None
    if len(numeric_vals) >= 2 and entity_info.state_class in ("total", "total_increasing"):
        delta = numeric_vals[-1] - numeric_vals[0]

    return {
        "sum": delta,
        "mean": (sum(numeric_vals) / len(numeric_vals)) if numeric_vals else None,
        "min": min(numeric_vals) if numeric_vals else None,
        "max": max(numeric_vals) if numeric_vals else None,
        "count": transitions,
        "current": numeric_vals[-1] if numeric_vals else (getattr(states[-1], "state", None) if states else None),
        "source": "history",
        "data_points": len(states),
    }


def _select_metric_value(metric: str, summary: dict[str, Any], entity_info: EntityInfo) -> tuple[str, Any]:
    """Select the effective metric and value from summary data."""
    if metric == "auto":
        if entity_info.domain in ("binary_sensor", "automation", "switch", "script", "lock"):
            metric = "count"
        elif entity_info.state_class in ("total", "total_increasing") and summary.get("sum") is not None:
            metric = "sum"
        elif summary.get("mean") is not None:
            metric = "mean"
        elif summary.get("sum") is not None:
            metric = "sum"
        elif summary.get("count") is not None:
            metric = "count"
        else:
            metric = "current"

    value = summary.get(metric)
    if value is None and summary.get("current") is not None:
        return "current", summary.get("current")
    return metric, value


async def async_query_statistics(
    hass: Any,
    entity_info: EntityInfo,
    metric: str,
    window: TimeframeWindow,
    locale: str = "de-DE",
) -> StatisticsResult:
    """Query Home Assistant Recorder LTS with fallback to History and live state."""
    is_de = locale.lower().startswith("de")
    timeframe_label = window.label_de if is_de else window.label_en
    norm_metric = normalize_metric(metric)

    start_utc = window.start.astimezone(timezone.utc)
    end_utc = window.end.astimezone(timezone.utc)

    summary: dict[str, Any] | None = None

    # 1. Try Long-Term Statistics unless caller explicitly asked for event count
    if norm_metric != "count":
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period

            recorder_inst = get_instance(hass)
            stats_dict = await recorder_inst.async_add_executor_job(
                statistics_during_period,
                hass,
                start_utc,
                end_utc,
                [entity_info.entity_id],
                window.period,
                None,
                {"mean", "min", "max", "sum", "state", "change"},
            )
            rows = (stats_dict or {}).get(entity_info.entity_id) or []
            if rows:
                summary = _compute_lts_summary(rows, entity_info)
        except Exception:  # noqa: BLE001
            summary = None

    # 2. Fallback to Recorder state history
    if summary is None:
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.history import state_changes_during_period

            recorder_inst = get_instance(hass)
            hist_dict = await recorder_inst.async_add_executor_job(
                state_changes_during_period,
                hass,
                start_utc,
                end_utc,
                entity_info.entity_id,
            )
            states = (hist_dict or {}).get(entity_info.entity_id) or []
            if states:
                summary = _compute_history_summary(states, entity_info)
        except Exception:  # noqa: BLE001
            summary = None

    # 3. Fallback to live entity state
    if summary is None:
        live = hass.states.get(entity_info.entity_id)
        raw_live = live.state if live is not None else None
        try:
            parsed_live: Any = float(raw_live) if raw_live is not None else None
        except (TypeError, ValueError):
            parsed_live = raw_live
        summary = {
            "sum": None,
            "mean": None,
            "min": None,
            "max": None,
            "count": None,
            "current": parsed_live,
            "source": "state",
            "data_points": 1 if live is not None else 0,
        }

    eff_metric, value = _select_metric_value(norm_metric, summary, entity_info)
    return StatisticsResult(
        entity_id=entity_info.entity_id,
        friendly_name=entity_info.name,
        metric=eff_metric,
        timeframe_label=timeframe_label,
        value=value,
        unit=entity_info.unit,
        summary=summary,
    )


def _format_number(value: float | int, is_de: bool) -> str:
    """Format a number cleanly with German decimal comma when localized."""
    if isinstance(value, int) or float(value).is_integer():
        text = str(int(round(float(value))))
    elif abs(float(value)) < 10:
        text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    elif abs(float(value)) < 100:
        text = f"{float(value):.1f}".rstrip("0").rstrip(".")
    else:
        text = str(int(round(float(value))))
    return text.replace(".", ",") if is_de else text


def _spoken_unit(unit: str | None, is_de: bool) -> str:
    """Translate unit symbols into speakable words for Alexa TTS."""
    if not unit:
        return ""
    mapping = _SPOKEN_UNITS_DE if is_de else _SPOKEN_UNITS_EN
    return mapping.get(unit, unit)


def format_statistics_speech(result: StatisticsResult, locale: str = "de-DE") -> str:
    """Format a StatisticsResult as a concise natural German or English sentence."""
    is_de = locale.lower().startswith("de")

    if result.value is None:
        if is_de:
            return f"Für {result.friendly_name} liegen {result.timeframe_label} leider keine Statistikdaten vor."
        return f"Sorry, there are no statistics available for {result.friendly_name} {result.timeframe_label}."

    if result.metric == "count":
        count_val = int(result.value) if isinstance(result.value, (int, float)) else result.value
        if is_de:
            mal = "Mal"
            return f"{result.friendly_name} wurde {result.timeframe_label} {count_val} {mal} ausgelöst oder aktiviert."
        times = "time" if count_val == 1 else "times"
        return f"{result.friendly_name} was triggered or active {count_val} {times} {result.timeframe_label}."

    if isinstance(result.value, (int, float)):
        num_str = _format_number(result.value, is_de)
        unit_str = _spoken_unit(result.unit, is_de)
        val_phrase = f"{num_str} {unit_str}".strip()
    else:
        val_phrase = str(result.value)

    if is_de:
        metric_labels = {
            "sum": "Der Gesamtwert für",
            "mean": "Der Durchschnittswert für",
            "min": "Der Minimalwert für",
            "max": "Der Maximalwert für",
            "current": "Der aktuelle Wert für",
        }
        prefix = metric_labels.get(result.metric, "Der Wert für")
        if result.metric == "current":
            return f"{prefix} {result.friendly_name} beträgt {val_phrase}."
        return f"{prefix} {result.friendly_name} {result.timeframe_label} beträgt {val_phrase}."

    metric_labels_en = {
        "sum": "The total for",
        "mean": "The average for",
        "min": "The minimum for",
        "max": "The maximum for",
        "current": "The current value for",
    }
    prefix = metric_labels_en.get(result.metric, "The value for")
    if result.metric == "current":
        return f"{prefix} {result.friendly_name} is {val_phrase}."
    return f"{prefix} {result.friendly_name} {result.timeframe_label} is {val_phrase}."
