"""Views for Ayurvedic symptom assessment and HTMX recommendation partials."""

from django.conf import settings
from django.shortcuts import redirect, render

from apps.core.i18n import (
    LANGUAGE_SESSION_KEY,
    SUPPORTED_LANGUAGES,
    SUPPORTED_UI_LANGUAGES,
    UI_LANGUAGE_SESSION_KEY,
    get_labels,
)
from apps.core.services.gemini_service import extract_symptoms
from apps.recommender.services.gemini_recommender import generate_recommendations
from apps.recommender.services.recommendation_service import (
    build_recommendations,
    build_top_suggestions,
    enrich_ai_recommendations,
)

from .forms import SymptomIntakeForm


def results(request):
    """Handle symptom intake submission, match classical remedies, and render results."""
    if request.method != "POST":
        return redirect("core:home")

    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if ui_language not in SUPPORTED_UI_LANGUAGES:
        ui_language = "en"
    session_language = request.session.get(LANGUAGE_SESSION_KEY, ui_language)
    if session_language not in SUPPORTED_LANGUAGES:
        session_language = ui_language
    requested_language = request.POST.get("response_language", "")
    response_language = (
        requested_language
        if requested_language in SUPPORTED_LANGUAGES
        else session_language
    )
    form = SymptomIntakeForm(
        request.POST,
        initial={"response_language": response_language},
        language=ui_language,
    )
    form_valid = form.is_valid()
    response_language = form.cleaned_data.get("response_language", response_language)
    if response_language not in SUPPORTED_LANGUAGES:
        response_language = session_language
    request.session[LANGUAGE_SESSION_KEY] = response_language
    answer_labels = get_labels(response_language)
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
        "answer_ui": answer_labels,
        "response_language": response_language,
        "result_page": True,
    }

    if form_valid:
        symptoms_text = form.cleaned_data["symptoms"]
        age = form.cleaned_data.get("age")
        gender_code = form.cleaned_data.get("gender") or ""
        condition_codes = form.cleaned_data.get("conditions", [])

        extraction = extract_symptoms(symptoms_text)
        bundle = build_recommendations(
            raw_symptom_text=symptoms_text,
            extraction=extraction,
            age=age,
            gender=gender_code,
            conditions=condition_codes,
            user=request.user if request.user.is_authenticated else None,
            response_language=response_language,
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
            context["top_suggestions"] = build_top_suggestions(ai_recommendations)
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
            "gender": (
                answer_labels.get(f"gender_{gender_code}", gender_code)
                if gender_code
                else answer_labels["not_specified"]
            ),
            "conditions": [
                answer_labels.get(f"condition_{code}", code)
                for code in condition_codes
            ],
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
