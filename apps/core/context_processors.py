"""Shared template context processors for AyuMatch."""

from apps.core.i18n import LANGUAGE_SESSION_KEY, TRANSLATIONS, get_labels


def site_context(request):
    """Expose shared configuration constants to all templates."""
    language = request.session.get(LANGUAGE_SESSION_KEY, "en")
    if language not in TRANSLATIONS:
        language = "en"
    labels = get_labels(language)
    return {
        "ui": labels,
        "ui_translations": {
            code: {
                key: get_labels(code)[key]
                for key in ("disclaimer_heading", "medical_disclaimer")
            }
            for code in TRANSLATIONS
        },
        "response_language": language,
        "medical_disclaimer": labels["medical_disclaimer"],
    }
