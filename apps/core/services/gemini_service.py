"""Gemini-powered symptom extraction service with deterministic database fallback."""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field

from django.conf import settings
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from apps.core.services.gemini_config import get_gemini_model
from apps.materia_medica.models import Symptom

logger = logging.getLogger(__name__)

# Timeout for Gemini requests in milliseconds (google-genai HttpOptions.timeout uses ms).
DEFAULT_TIMEOUT_MS = 15000


def _log_gemini_failure(exc: Exception, *, api_key: str, reason: str) -> None:
    message = str(exc)
    if api_key:
        message = message.replace(api_key, "[REDACTED]")
    logger.warning(
        "Gemini request failed: %s: %s (reason: %s)",
        type(exc).__name__,
        message,
        reason,
    )


# Generic words ignored during partial token fallback so phrases like "stomach issues"
# do not falsely match unrelated symptoms containing "issues".
_FALLBACK_STOPWORDS = frozenset(
    {
        "chronic",
        "discomfort",
        "feeling",
        "having",
        "issue",
        "issues",
        "little",
        "moderate",
        "problem",
        "problems",
        "really",
        "severe",
        "since",
        "symptom",
        "symptoms",
        "today",
        "yesterday",
    }
)

_SYSTEM_INSTRUCTION = (
    "You are a clinical symptom normalizer for an Ayurvedic reference database. "
    "Your ONLY task is to map the user's free-text description (which may contain "
    "typos, Hindi, or Hinglish) to matching canonical symptom names from the provided "
    "database list. "
    "STRICT RULES: "
    "1. Choose ONLY exact canonical symptom names from the provided list. "
    "2. Return ONLY a JSON array of strings (for example: [\"Hyperacidity\", \"Insomnia\"]). "
    "3. If no provided symptom matches, return an empty JSON array: []. "
    "4. NEVER suggest, recommend, or mention herbs, formulations, medicines, remedies, or dosages."
)


@dataclass
class SymptomExtractionResult:
    """Structured result of symptom extraction."""

    matched_symptoms: list[Symptom] = field(default_factory=list)
    matched_names: list[str] = field(default_factory=list)
    used_gemini: bool = False
    fallback_reason: str = ""

    def to_json(self) -> str:
        """Serialize matched canonical symptom names as a strict JSON list."""
        return json.dumps(self.matched_names)


def _load_active_symptoms() -> list[Symptom]:
    """Fetch active symptoms along with their synonyms in deterministic order."""
    return list(
        Symptom.objects.filter(is_active=True)
        .prefetch_related("synonyms")
        .order_by("name")
    )


def _build_prompt(raw_text: str, symptoms: list[Symptom]) -> str:
    """Build the extraction prompt containing only allowed DB symptoms and synonyms."""
    catalog_lines: list[str] = []
    for symptom in symptoms:
        synonym_terms = [syn.term for syn in symptom.synonyms.all()]
        parts = [f"- {symptom.name}"]
        if symptom.sanskrit_name:
            parts.append(f"(Ayurvedic: {symptom.sanskrit_name})")
        if synonym_terms:
            parts.append(f"[Synonyms: {', '.join(synonym_terms)}]")
        catalog_lines.append(" ".join(parts))

    catalog_block = "\n".join(catalog_lines)
    return (
        "Allowed canonical symptom names (you must choose ONLY from these exact names):\n"
        f"{catalog_block}\n\n"
        f"User symptom description:\n{raw_text.strip()}\n\n"
        "Return a JSON array of matching canonical symptom names from the list above, "
        "or [] if none match."
    )


def _validate_and_resolve_names(
    raw_json_text: str,
    symptoms: list[Symptom],
) -> list[Symptom]:
    """Parse strict JSON array output and filter strictly to existing DB symptoms."""
    if not raw_json_text or not raw_json_text.strip():
        raise ValueError("Empty response from Gemini.")

    cleaned = raw_json_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()

    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        raise ValueError("Gemini output must be a JSON list.")

    if not all(isinstance(item, str) for item in parsed):
        raise ValueError("Gemini JSON list items must all be strings.")

    by_lower_name = {symptom.name.lower(): symptom for symptom in symptoms}
    matched: list[Symptom] = []
    seen_ids: set[int] = set()

    for candidate in parsed:
        symptom = by_lower_name.get(candidate.strip().lower())
        if symptom is not None and symptom.pk not in seen_ids:
            seen_ids.add(symptom.pk)
            matched.append(symptom)

    return matched


def _normalize_text(text: str) -> str:
    """Lowercase and collapse punctuation/whitespace for keyword matching."""
    return " ".join(re.sub(r"[^\w\s]+", " ", text.lower()).split())


def fallback_keyword_match(raw_text: str, symptoms: list[Symptom] | None = None) -> list[Symptom]:
    """Match free-text against Symptom names, Sanskrit names, and SymptomSynonym terms."""
    normalized_input = _normalize_text(raw_text)
    if not normalized_input:
        return []

    if symptoms is None:
        symptoms = _load_active_symptoms()

    input_tokens = [
        token
        for token in normalized_input.split()
        if len(token) >= 6 and token not in _FALLBACK_STOPWORDS
    ]

    matched: list[Symptom] = []
    for symptom in symptoms:
        phrases: list[str] = [_normalize_text(symptom.name)]
        if symptom.sanskrit_name:
            for part in symptom.sanskrit_name.split("/"):
                norm_part = _normalize_text(part)
                if norm_part:
                    phrases.append(norm_part)
        for syn in symptom.synonyms.all():
            norm_syn = _normalize_text(syn.normalized_term or syn.term)
            if norm_syn:
                phrases.append(norm_syn)

        is_match = False
        for phrase in phrases:
            if not phrase:
                continue
            pattern = (
                rf"\b{re.escape(phrase)}\w*\b"
                if (" " not in phrase and len(phrase) >= 5)
                else rf"\b{re.escape(phrase)}\b"
            )
            if re.search(pattern, normalized_input):
                is_match = True
                break
            if any(token in phrase for token in input_tokens):
                is_match = True
                break

        if is_match:
            matched.append(symptom)

    return matched


def _classify_api_error(exc: genai_errors.APIError) -> str:
    """Classify google-genai APIError into a concise fallback reason."""
    code = getattr(exc, "code", None)
    message = str(exc).lower()

    if code == 429 or "resource_exhausted" in message or "rate" in message or "quota" in message:
        return "rate_limit"
    if code in (408, 504) or "timeout" in message or "deadline" in message:
        return "timeout"
    if code == 404 or "model not found" in message or "not_found" in message:
        return "model_not_found"
    if code in (400, 401, 403) and (
        "api key" in message or "api_key" in message or "permission" in message or "unauthenticated" in message
    ):
        return "invalid_api_key"
    return "api_error"


def extract_symptoms(
    raw_text: str,
    *,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> SymptomExtractionResult:
    """
    Extract canonical database Symptoms from user free-text using Gemini,
    falling back to deterministic keyword matching on any error or missing key.
    """
    cleaned_input = (raw_text or "").strip()
    if not cleaned_input:
        return SymptomExtractionResult(matched_symptoms=[], matched_names=[], used_gemini=False)

    symptoms = _load_active_symptoms()
    if not symptoms:
        return SymptomExtractionResult(matched_symptoms=[], matched_names=[], used_gemini=False)

    api_key = (
        settings.GEMINI_API_KEY
        if hasattr(settings, "GEMINI_API_KEY")
        else os.getenv("GEMINI_API_KEY", "")
    ).strip()
    if not api_key:
        logger.warning("GEMINI_API_KEY is not configured; using keyword fallback.")
        matched = fallback_keyword_match(cleaned_input, symptoms)
        return SymptomExtractionResult(
            matched_symptoms=matched,
            matched_names=[s.name for s in matched],
            used_gemini=False,
            fallback_reason="missing_api_key",
        )

    model_name = get_gemini_model()

    try:
        logger.info("Gemini request model=%s", model_name)
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        config = types.GenerateContentConfig(
            system_instruction=_SYSTEM_INSTRUCTION,
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=types.Schema(
                type=types.Type.ARRAY,
                items=types.Schema(type=types.Type.STRING),
            ),
        )
        response = client.models.generate_content(
            model=model_name,
            contents=_build_prompt(cleaned_input, symptoms),
            config=config,
        )
        matched = _validate_and_resolve_names(response.text or "", symptoms)
        return SymptomExtractionResult(
            matched_symptoms=matched,
            matched_names=[s.name for s in matched],
            used_gemini=True,
            fallback_reason="",
        )
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        reason = "invalid_json"
        _log_gemini_failure(exc, api_key=api_key, reason=reason)
    except TimeoutError as exc:
        reason = "timeout"
        _log_gemini_failure(exc, api_key=api_key, reason=reason)
    except genai_errors.APIError as exc:
        reason = _classify_api_error(exc)
        _log_gemini_failure(exc, api_key=api_key, reason=reason)
    except Exception as exc:
        error_details = f"{type(exc).__name__} {exc}".lower()
        if "timeout" in error_details or "deadline" in error_details:
            reason = "timeout"
        else:
            reason = "api_error"
        _log_gemini_failure(exc, api_key=api_key, reason=reason)

    matched = fallback_keyword_match(cleaned_input, symptoms)
    return SymptomExtractionResult(
        matched_symptoms=matched,
        matched_names=[s.name for s in matched],
        used_gemini=False,
        fallback_reason=reason,
    )
