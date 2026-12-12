"""Shared configuration for Gemini API calls."""

import os

from django.conf import settings

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def get_gemini_model() -> str:
    """Return the configured model ID without a Google resource-name prefix."""
    model_name = getattr(settings, "GEMINI_MODEL", "") or os.getenv("GEMINI_MODEL", "")
    model_name = str(model_name).strip()
    while model_name.startswith("models/"):
        model_name = model_name[len("models/") :].strip()
    return model_name or DEFAULT_GEMINI_MODEL
