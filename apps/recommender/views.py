"""Views for Ayurvedic symptom assessment and HTMX recommendation partials."""

import time

from django.shortcuts import redirect, render

from apps.core.services.gemini_client import DEFAULT_TOTAL_TIMEOUT_MS
from apps.core.services.gemini_service import extract_symptoms
from apps.recommender.services.gemini_recommender import generate_recommendations
from apps.recommender.services.recommendation_service import (
    build_recommendations,
    enrich_ai_recommendations,
)

from .forms import SymptomIntakeForm


def results(request):
    """Handle symptom intake submission, match classical remedies, and render results."""
    if request.method != "POST":
        return redirect("core:home")

    form = SymptomIntakeForm(request.POST)
    context = {
        "form": form,
        "submitted": None,
        "extraction": None,
        "bundle": None,
        "ai_recommendations": None,
        "ai_unavailable": False,
        "ai_unavailable_reason": "",
        "ai_model_name": "",
    }

    if form.is_valid():
        symptoms_text = form.cleaned_data["symptoms"]
        age = form.cleaned_data.get("age")
        gender_code = form.cleaned_data.get("gender") or ""
        gender_choices = dict(form.fields["gender"].choices)
        condition_choices = dict(form.fields["conditions"].choices)
        condition_codes = form.cleaned_data.get("conditions", [])

        gemini_deadline = time.monotonic() + DEFAULT_TOTAL_TIMEOUT_MS / 1000
        extraction = extract_symptoms(
            symptoms_text,
            total_timeout_ms=DEFAULT_TOTAL_TIMEOUT_MS,
        )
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
            total_timeout_ms=max(
                0,
                int((gemini_deadline - time.monotonic()) * 1000),
            ),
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
