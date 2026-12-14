"""Shared resilient Gemini request handling for application services."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable

from django.conf import settings
from google import genai
from google.genai import types

from apps.core.services.gemini_config import get_gemini_models

logger = logging.getLogger(__name__)

DEFAULT_REQUEST_TIMEOUT_SECONDS = 25
MIN_REQUEST_TIMEOUT_SECONDS = 10
MIN_REQUEST_TIMEOUT_MS = MIN_REQUEST_TIMEOUT_SECONDS * 1000
MAX_GEMINI_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 1


def get_gemini_timeout_ms() -> int:
    """Return the configured request timeout in milliseconds, clamped to 10 seconds."""
    timeout_seconds = getattr(
        settings,
        "GEMINI_TIMEOUT_SECONDS",
        os.getenv("GEMINI_TIMEOUT_SECONDS", str(DEFAULT_REQUEST_TIMEOUT_SECONDS)),
    )
    return max(MIN_REQUEST_TIMEOUT_SECONDS, int(timeout_seconds)) * 1000


DEFAULT_REQUEST_TIMEOUT_MS = get_gemini_timeout_ms()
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


def _google_error_fields(details: Any) -> list[str]:
    """Extract Google API field paths without logging the full response payload."""
    fields: list[str] = []

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("field", "field_name") and isinstance(child, str):
                    if child not in fields:
                        fields.append(child)
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(details)
    return fields


def call_gemini_with_fallback(
    *,
    api_key: str,
    contents: str,
    config: types.GenerateContentConfig,
    timeout_ms: int = DEFAULT_REQUEST_TIMEOUT_MS,
    response_validator: Callable[[Any], Any] | None = None,
) -> GeminiCallResult:
    """Try configured models with a fixed timeout and at most three API attempts."""
    models = get_gemini_models()
    last_reason = "api_error"
    last_model_name = models[0]
    attempt_count = 0
    request_timeout_ms = max(MIN_REQUEST_TIMEOUT_MS, int(timeout_ms))

    for model_name in models:
        for attempt in range(2):
            if attempt_count >= MAX_GEMINI_ATTEMPTS:
                return GeminiCallResult(None, last_model_name, last_reason)
            attempt_count += 1
            last_model_name = model_name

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
                deadline_configuration_error = False
                if status_code == 400:
                    google_status = getattr(exc, "status", None) or "unknown"
                    message = getattr(exc, "message", None) or str(exc)
                    fields = _google_error_fields(getattr(exc, "details", None))
                    if api_key:
                        message = message.replace(api_key, "[REDACTED]")
                        google_status = str(google_status).replace(
                            api_key, "[REDACTED]"
                        )
                        fields = [
                            field.replace(api_key, "[REDACTED]") for field in fields
                        ]
                    deadline_configuration_error = "deadline" in message.lower()
                    if deadline_configuration_error:
                        logger.error(
                            "Gemini timeout configuration bug: Google rejected the "
                            "request deadline model=%s timeout_ms=%s "
                            "google_status=%s message=%s",
                            model_name,
                            request_timeout_ms,
                            google_status,
                            message,
                        )
                    logger.warning(
                        "Gemini 400 response model=%s http_status=400 "
                        "google_status=%s message=%s field=%s",
                        model_name,
                        google_status,
                        message,
                        ", ".join(fields) if fields else "unknown",
                    )
                logger.warning(
                    "Gemini attempt failed model=%s status=%s reason=%s",
                    model_name,
                    status_code if status_code is not None else "unknown",
                    last_reason,
                )

                if deadline_configuration_error:
                    return GeminiCallResult(None, model_name, last_reason)

                if (
                    status_code in (429, 503)
                    and attempt == 0
                    and attempt_count < MAX_GEMINI_ATTEMPTS
                ):
                    time.sleep(RETRY_DELAY_SECONDS)
                    continue
                break

    return GeminiCallResult(None, last_model_name, last_reason)
