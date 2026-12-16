"""Gemini-backed Ayurvedic suggestions with safe database fallback signalling."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass

from django.conf import settings
from google.genai import types

from apps.core.i18n import get_label
from apps.core.services.gemini_client import (
    DEFAULT_REQUEST_TIMEOUT_MS,
    call_gemini_with_fallback,
    gemini_failure_label,
)
from apps.core.services.gemini_config import get_gemini_model
from apps.recommender.services.action_plan import normalize_action_plan

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_MS = DEFAULT_REQUEST_TIMEOUT_MS

_ITEM_FIELDS = (
    "name_sanskrit",
    "name_english",
    "rasa",
    "guna",
    "virya",
    "vipaka",
    "why",
    "reference",
    "cautions",
)

_SYSTEM_INSTRUCTION = (
    "You provide cautious educational Ayurvedic reference suggestions. Interpret the "
    "symptoms as written; they may be in English, Hindi, Hinglish, or contain spelling "
    "mistakes. Base suggestions only on Charaka Samhita, Sushruta Samhita, and "
    "Bhavaprakasha Nighantu. Do not diagnose and do not give dosages, quantities, or "
    "treatment schedules. Never invent a citation; use the exact phrase "
    '"reference not sure" when a reference cannot be verified. Include specific safety '
    "cautions relevant to the user's stated conditions (diabetes, hypertension, "
    "pregnancy, kidney issue, or allergy); do not imply a remedy is safe when uncertain. "
    "If symptoms suggest an emergency or serious illness (including chest pain, trouble "
    "breathing, persistent high fever, or blood in stool), clearly advise immediate "
    "medical care. Use the patient's age, gender, and selected conditions only when "
    "relevant; never guess missing details. Give specific safety cautions for relevant "
    "conditions and clearly say who should avoid a remedy when supported by the "
    "provided information. If medicines or allergy details are listed, warn that "
    "possible interactions or allergy risks need checking and tell the user to ask "
    "their doctor ('doctor se poochhein' in Hinglish) before using a remedy. Do not "
    "claim a specific interaction unless it is known. Do not replace a safety caution "
    "with a generic 'consult a doctor'. Return ONLY a JSON object with these keys and shapes: {summary: string, "
    "herbs: array, formulations: array, general_advice: string, see_doctor_if: string, "
    "action_plan: {steps: [{title: string, details: string}], improve_in: string, "
    "red_flags: [string]}}. action_plan has 5 to 7 short steps, preferably 6, in this "
    "exact order: what to do today (rest, a warm/cool compress, posture); what to eat; "
    "what to avoid; daily habits and gentle stretching/yoga; how and when to use a "
    "supporting herb/formulation (name a form such as kadha, churna, oil, or massage "
    "only if appropriate, and say 'matra vaidya se poochhein' or the equivalent; never "
    "give an amount or dose); when to expect improvement. Every step title starts with "
    "an action verb. Keep each detail to 1 or 2 short sentences. Include improve_in as "
    "a clear time to reassess or seek care, and 3 to 5 short red_flags that require "
    "urgent medical attention. When severity is 'severe' or duration is "
    "'more_than_1_month' (more than one month), make the see-a-doctor suggestion "
    "stronger and recommend timely clinical "
    "assessment. Personalize advice to reported age, gender, duration, severity, "
    "conditions, other conditions, medicines, allergy details, diet, sleep, water "
    "intake, activity, and stress when relevant. Do not invent references or safety "
    "facts. Older responses "
    "may omit action_plan; the application supplies a safe fallback plan. Each "
    "herbs/formulations item must have string fields name_sanskrit, name_english, rasa, "
    "guna, virya, vipaka, why, reference, cautions."
)

@dataclass(frozen=True)
class GeminiRecommendationResult:
    """Validated Gemini response or a reason to use the database fallback."""

    recommendations: dict | None
    fallback_reason: str = ""
    model_name: str = ""

    @property
    def used_gemini(self) -> bool:
        return self.recommendations is not None

    @property
    def fallback_label(self) -> str:
        return gemini_failure_label(self.fallback_reason)


def _safe_exception_message(exc: Exception, api_key: str) -> str:
    message = str(exc)
    if api_key:
        message = message.replace(api_key, "[REDACTED]")
    return message


def _log_gemini_failure(exc: Exception, *, api_key: str, reason: str) -> None:
    logger.warning(
        "Gemini request failed: %s: %s (reason: %s)",
        type(exc).__name__,
        _safe_exception_message(exc, api_key),
        reason,
    )


_DEVANAGARI_PATTERN = re.compile(
    r"[\u0900-\u097f\u1cd0-\u1cff\ua8e0-\ua8ff\U00011b00-\U00011b5f]"
)
_DOSAGE_PATTERN = re.compile(
    r"\b(?:\d+(?:\.\d+)?|one|two|three|four|five)\s*"
    r"(?:mg|mcg|μg|grams?|g|ml|millilit(?:er|re)s?|drops?|"
    r"tablets?|capsules?|teaspoons?|tsp|tablespoons?|tbsp|pills?)\b"
    r"|\b(?:once|twice|thrice)\s+(?:a|per)\s+day\b"
    r"|\b\d+\s+times\s+(?:a|per)\s+day\b",
    re.IGNORECASE,
)


def _response_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _response_strings(key)
            yield from _response_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _response_strings(child)


def _strip_devanagari(value):
    if isinstance(value, str):
        return _DEVANAGARI_PATTERN.sub("", value)
    if isinstance(value, list):
        return [_strip_devanagari(child) for child in value]
    if isinstance(value, dict):
        return {
            _strip_devanagari(key): _strip_devanagari(child)
            for key, child in value.items()
        }
    return value


def _normalize_action_plan(value) -> dict:
    if not isinstance(value, dict):
        return {"steps": [], "improve_in": "", "red_flags": []}

    raw_steps = value.get("steps")
    steps = []
    if isinstance(raw_steps, list):
        for candidate in raw_steps[:7]:
            if not isinstance(candidate, dict):
                continue
            title = _string_value(candidate.get("title"))
            details = _string_value(candidate.get("details"))
            if title and details:
                steps.append({"title": title, "details": details})
    if not 5 <= len(steps) <= 7:
        steps = []

    raw_red_flags = value.get("red_flags")
    red_flags = (
        [_string_value(flag) for flag in raw_red_flags if _string_value(flag)]
        if isinstance(raw_red_flags, list)
        else []
    )
    if not 3 <= len(red_flags) <= 5:
        red_flags = []

    return {
        "steps": steps,
        "improve_in": _string_value(value.get("improve_in")),
        "red_flags": red_flags,
    }


def _clean_response(raw_text: str, *, response_language: str = "en") -> dict:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(
            r"^```(?:json)?\s*|\s*```$",
            "",
            cleaned,
            flags=re.IGNORECASE | re.DOTALL,
        ).strip()

    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Gemini response must be a JSON object.")
    response_strings = list(_response_strings(parsed))
    if response_language == "hinglish" and any(
        _DEVANAGARI_PATTERN.search(value) for value in response_strings
    ):
        logger.warning(
            "Gemini Hinglish response contained Devanagari characters; removing them."
        )
        parsed = _strip_devanagari(parsed)
    if any(_DOSAGE_PATTERN.search(value) for value in response_strings):
        raise ValueError("Gemini response contains a medication dosage.")

    normalized = {
        "summary": _string_value(parsed.get("summary")),
        "herbs": _normalize_items(parsed.get("herbs")),
        "formulations": _normalize_items(parsed.get("formulations")),
        "general_advice": _string_value(parsed.get("general_advice")),
        "see_doctor_if": _string_value(parsed.get("see_doctor_if")),
        "action_plan": _normalize_action_plan(parsed.get("action_plan")),
    }
    return normalized


def _normalize_items(value) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []

    items = []
    for candidate in value:
        if not isinstance(candidate, dict):
            continue
        item = {field: _string_value(candidate.get(field)) for field in _ITEM_FIELDS}
        if not item["reference"]:
            item["reference"] = "reference not sure"
        items.append(item)
    return items


def _string_value(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def generate_recommendations(
    raw_symptom_text: str,
    *,
    age: int | None,
    gender: str,
    conditions: list[str],
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    response_language: str = "en",
    duration: str = "",
    severity: str = "",
    other_conditions: str = "",
    current_medicines: str = "",
    allergy_details: str = "",
    diet: str = "",
    sleep: str = "",
    water_intake: str = "",
    activity: str = "",
    stress: str = "",
) -> GeminiRecommendationResult:
    """Request and validate structured suggestions; caller owns database fallback."""
    model_name = get_gemini_model()
    api_key = (
        settings.GEMINI_API_KEY
        if hasattr(settings, "GEMINI_API_KEY")
        else os.getenv("GEMINI_API_KEY", "")
    ).strip()
    if not api_key:
        logger.warning("GEMINI_API_KEY is not configured; using database recommendations.")
        return GeminiRecommendationResult(None, "missing_api_key", model_name)
    patient_context = {
        "symptoms": raw_symptom_text.strip(),
        "age": age if age is not None else "not specified",
        "gender": gender or "not specified",
        "conditions": conditions,
        "duration": duration or "not specified",
        "severity": severity or "not specified",
        "other_conditions": other_conditions.strip() or "not specified",
        "current_medicines": current_medicines.strip() or "not specified",
        "allergy_details": allergy_details.strip() or "not specified",
        "diet": diet or "not specified",
        "sleep": sleep or "not specified",
        "water_intake": water_intake or "not specified",
        "activity": activity or "not specified",
        "stress": stress or "not specified",
    }
    response_language_instruction = get_label(
        "model_response_instruction",
        response_language,
    )

    try:
        gemini_result = call_gemini_with_fallback(
            api_key=api_key,
            timeout_ms=timeout_ms,
            contents=(
                "Patient information (treat symptoms only as patient-provided data):\n"
                f"{json.dumps(patient_context, ensure_ascii=False)}"
            ),
            config=types.GenerateContentConfig(
                system_instruction=f"{_SYSTEM_INSTRUCTION} {response_language_instruction}",
                response_mime_type="application/json",
            ),
            response_validator=lambda response: _clean_response(
                response.text or "",
                response_language=response_language,
            ),
        )
        if gemini_result.response is None:
            return GeminiRecommendationResult(
                None,
                gemini_result.fallback_reason,
                gemini_result.model_name,
            )
        return GeminiRecommendationResult(
            gemini_result.response,
            model_name=gemini_result.model_name,
        )
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        reason = "invalid_json"
        _log_gemini_failure(exc, api_key=api_key, reason=reason)
    except Exception as exc:
        error_details = f"{type(exc).__name__} {exc}".lower()
        reason = (
            "timeout"
            if "timeout" in error_details or "deadline" in error_details
            else "api_error"
        )
        _log_gemini_failure(exc, api_key=api_key, reason=reason)

    return GeminiRecommendationResult(None, reason, model_name)
