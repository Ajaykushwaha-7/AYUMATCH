"""Shared configuration for Gemini API calls."""

import os

from django.conf import settings

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
)


def _normalize_model_name(model_name: str) -> str:
    """Return a model ID without a Google resource-name prefix."""
    model_name = str(model_name).strip()
    while model_name.startswith("models/"):
        model_name = model_name[len("models/") :].strip()
    return model_name


def get_gemini_model() -> str:
    """Return the first configured model ID."""
    return get_gemini_models()[0]


def get_gemini_models() -> list[str]:
    """Return the preferred model followed by configured fallback models."""
    configured_models = (
        getattr(settings, "GEMINI_MODELS", "")
        or os.getenv("GEMINI_MODELS", "")
        or ",".join(DEFAULT_GEMINI_MODELS)
    )
    if isinstance(configured_models, str):
        fallback_models = configured_models.split(",")
    else:
        fallback_models = list(configured_models)

    preferred_model = (
        getattr(settings, "GEMINI_MODEL", "") or os.getenv("GEMINI_MODEL", "")
    )
    candidates = [
        _normalize_model_name(preferred_model or DEFAULT_GEMINI_MODEL),
        *(_normalize_model_name(model) for model in fallback_models),
    ]

    models: list[str] = []
    for model in candidates:
        if model and model not in models:
            models.append(model)
    return models or [DEFAULT_GEMINI_MODEL]
