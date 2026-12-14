"""Views for Ayurvedic symptom assessment and HTMX recommendation partials."""

from django.conf import settings
from django.shortcuts import redirect, render

from apps.core.i18n import (
    LANGUAGE_SESSION_KEY,
    SUPPORTED_LANGUAGES,
    get_labels,
)
from apps.core.services.gemini_service import extract_symptoms
from apps.recommender.services.gemini_recommender import generate_recommendations
from apps.recommender.services.recommendation_service import (
    build_recommendations,
    enrich_ai_recommendations,
)

from .forms import SymptomIntakeForm


def _build_top_suggestions(recommendations: dict) -> list[dict[str, str]]:
    """Return up to three named AI suggestions in a template-safe shape."""
    suggestions = []
    for recommendation_type in ("formulations", "herbs"):
        entries = recommendations.get(recommendation_type)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            database_match = entry.get("database_match")
            if not isinstance(database_match, dict):
                database_match = {}
            name = next(
                (
                    value.strip()
                    for value in (
                        database_match.get("name_english"),
                        entry.get("name_english"),
                        database_match.get("name_sanskrit"),
                        entry.get("name_sanskrit"),
                    )
                    if isinstance(value, str) and value.strip()
                ),
                "",
            )
            if name:
                suggestions.append({"name": name})
                if len(suggestions) == 3:
                    return suggestions
    return suggestions


def results(request):
    """Handle symptom intake submission, match classical remedies, and render results."""
    if request.method != "POST":
        return redirect("core:home")

    session_language = request.session.get(LANGUAGE_SESSION_KEY, "en")
    if session_language not in SUPPORTED_LANGUAGES:
        session_language = "en"
    requested_language = request.POST.get("response_language", "")
    form_language = (
        requested_language
        if requested_language in SUPPORTED_LANGUAGES
        else session_language
    )
    form = SymptomIntakeForm(
        request.POST,
        initial={"response_language": session_language},
        language=form_language,
    )
    form_valid = form.is_valid()
    response_language = form.cleaned_data.get("response_language", form_language)
    if response_language not in SUPPORTED_LANGUAGES:
        response_language = session_language
    request.session[LANGUAGE_SESSION_KEY] = response_language
    context = {
        "form": form,
        "submitted": None,
        "extraction": None,
        "bundle": None,
        "ai_recommendations": None,
        "ai_unavailable": False,
        "ai_unavailable_reason": "",
        "ai_model_name": "",
        "top_suggestions": [],
        "debug": settings.DEBUG,
        "ui": get_labels(response_language),
        "response_language": response_language,
    }

    if form_valid:
        symptoms_text = form.cleaned_data["symptoms"]
        age = form.cleaned_data.get("age")
        gender_code = form.cleaned_data.get("gender") or ""
        gender_choices = dict(form.fields["gender"].choices)
        condition_choices = dict(form.fields["conditions"].choices)
        condition_codes = form.cleaned_data.get("conditions", [])

        extraction = extract_symptoms(symptoms_text)
        bundle = build_recommendations(
            raw_symptom_text=symptoms_text,
            extraction=extraction,
            age=age,
            gender=gender_code,
            conditions=condition_codes,
        )
        gemini_result = generate_recommendations(
            symptoms_text,
            age=age,
            gender=gender_code,
            conditions=condition_codes,
            response_language=response_language,
        )
        if gemini_result.recommendations is not None:
            context["ai_model_name"] = gemini_result.model_name
            (
                ai_recommendations,
                matched_herbs,
                matched_formulations,
            ) = enrich_ai_recommendations(
                gemini_result.recommendations,
                conditions=condition_codes,
                age=age,
                gender=gender_code,
            )
            context["ai_recommendations"] = ai_recommendations
            context["top_suggestions"] = _build_top_suggestions(ai_recommendations)
            if bundle.report is not None:
                bundle.report.ai_recommendations = gemini_result.recommendations
                bundle.report.used_gemini = True
                bundle.report.save(update_fields=["ai_recommendations", "used_gemini"])
                bundle.report.recommended_herbs.add(*matched_herbs)
                bundle.report.recommended_formulations.add(*matched_formulations)
        else:
            context["ai_unavailable"] = True
            context["ai_unavailable_reason"] = gemini_result.fallback_label

        context["submitted"] = {
            "symptoms": symptoms_text,
            "age": age,
            "gender": gender_choices.get(gender_code, "Not specified") if gender_code else "Not specified",
            "conditions": [condition_choices.get(code, code) for code in condition_codes],
        }
        context["extraction"] = extraction
        context["bundle"] = bundle

    is_htmx = request.headers.get("HX-Request") == "true"
    template_name = (
        "recommender/partials/results_placeholder.html"
        if is_htmx
        else "recommender/results_page.html"
    )
    return render(request, template_name, context)
