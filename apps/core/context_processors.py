"""Shared template context processors for AyuMatch."""

from apps.core.i18n import (
    LANGUAGE_SESSION_KEY,
    SUPPORTED_LANGUAGES,
    SUPPORTED_UI_LANGUAGES,
    TRANSLATIONS,
    UI_LANGUAGE_SESSION_KEY,
    TranslationLookup,
    get_labels,
)


def site_context(request):
    """Expose shared configuration constants to all templates."""
    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if ui_language not in SUPPORTED_UI_LANGUAGES:
        ui_language = "en"
    answer_language = request.session.get(LANGUAGE_SESSION_KEY, ui_language)
    if answer_language not in SUPPORTED_LANGUAGES:
        answer_language = ui_language
    ui_labels = get_labels(ui_language)
    return {
        "ui": ui_labels,
        "translate": TranslationLookup(ui_language),
        "ui_language": ui_language,
        "answer_ui": get_labels(answer_language),
        "ui_translations": {
            code: {
                key: get_labels(code)[key]
                for key in ("disclaimer_heading", "medical_disclaimer")
            }
            for code in TRANSLATIONS
        },
        "response_language": answer_language,
        "medical_disclaimer": ui_labels["medical_disclaimer"],
    }
