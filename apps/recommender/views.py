"""Views for Ayurvedic symptom assessment and HTMX recommendation partials."""

from django.shortcuts import redirect, render

from apps.core.services.gemini_service import extract_symptoms
from apps.recommender.services.recommendation_service import build_recommendations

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
    }

    if form.is_valid():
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
