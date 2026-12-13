"""Shared resilient Gemini request handling for application services."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from google import genai
from google.genai import types

from apps.core.services.gemini_config import get_gemini_models

logger = logging.getLogger(__name__)

DEFAULT_REQUEST_TIMEOUT_MS = 3500
DEFAULT_TOTAL_TIMEOUT_MS = 25000
RETRY_DELAY_SECONDS = 1
_FAILURE_LABELS = {
    "missing_api_key": "Gemini API key is not configured",
    "servers_busy": "Google servers busy, please retry in a minute",
    "rate_limit": "Google rate limit reached, please retry in a minute",
    "model_not_found": "Configured Gemini model not found",
    "invalid_request": "Gemini rejected the request (400)",
    "invalid_api_key": "Gemini API key is invalid (401)",
    "permission_denied": "Gemini access is forbidden (403)",
    "timeout": "Gemini request timed out",
    "invalid_json": "Gemini returned an invalid response",
    "api_error": "Gemini API request failed",
}


@dataclass(frozen=True)
class GeminiCallResult:
    """A validated Gemini response, or the reason all models failed."""

    response: Any | None
    model_name: str = ""
    fallback_reason: str = ""


def gemini_failure_label(reason: str) -> str:
    """Return a user-facing, key-free explanation of a failed Gemini request."""
    return _FAILURE_LABELS.get(reason, _FAILURE_LABELS["api_error"])


def classify_gemini_error(exc: Exception) -> tuple[str, int | None]:
    """Return a safe reason and HTTP status for a Gemini request failure."""
    status_code = getattr(exc, "code", None)
    if not isinstance(status_code, int):
        status_code = None

    if status_code == 503:
        return "servers_busy", status_code
    if status_code == 429:
        return "rate_limit", status_code
    if status_code == 404:
        return "model_not_found", status_code
    if status_code == 400:
        return "invalid_request", status_code
    if status_code == 401:
        return "invalid_api_key", status_code
    if status_code == 403:
        return "permission_denied", status_code
    if status_code in (408, 504):
        return "timeout", status_code
    if isinstance(exc, (TimeoutError,)):
        return "timeout", status_code

    message = str(exc).lower()
    if "timeout" in message or "deadline" in message:
        return "timeout", status_code
    return "api_error", status_code


def call_gemini_with_fallback(
    *,
    api_key: str,
    contents: str,
    config: types.GenerateContentConfig,
    timeout_ms: int = DEFAULT_REQUEST_TIMEOUT_MS,
    total_timeout_ms: int = DEFAULT_TOTAL_TIMEOUT_MS,
    response_validator: Callable[[Any], Any] | None = None,
) -> GeminiCallResult:
    """Try configured models, retrying transient 429/503 errors once per model."""
    models = get_gemini_models()
    deadline = time.monotonic() + total_timeout_ms / 1000
    last_reason = "api_error"

    for model_name in models:
        for attempt in range(2):
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                return GeminiCallResult(None, model_name, "timeout")
            request_timeout_ms = min(timeout_ms, remaining_ms)

            try:
                client = genai.Client(
                    api_key=api_key,
                    http_options=types.HttpOptions(timeout=request_timeout_ms),
                )
                response = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
                try:
                    validated_response = (
                        response_validator(response)
                        if response_validator is not None
                        else response
                    )
                except (ValueError, TypeError):
                    last_reason = "invalid_json"
                    logger.warning(
                        "Gemini attempt failed model=%s status=200 reason=%s",
                        model_name,
                        last_reason,
                    )
                    break
                logger.info("Gemini attempt model=%s status=200", model_name)
                return GeminiCallResult(validated_response, model_name)
            except Exception as exc:
                last_reason, status_code = classify_gemini_error(exc)
                logger.warning(
                    "Gemini attempt failed model=%s status=%s reason=%s",
                    model_name,
                    status_code if status_code is not None else "unknown",
                    last_reason,
                )

                if status_code in (429, 503) and attempt == 0:
                    if time.monotonic() + RETRY_DELAY_SECONDS >= deadline:
                        return GeminiCallResult(None, model_name, "timeout")
                    time.sleep(RETRY_DELAY_SECONDS)
                    continue
                break

    return GeminiCallResult(None, models[-1], last_reason)
