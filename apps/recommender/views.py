"""Views for Ayurvedic symptom assessment and HTMX recommendation partials."""

from django.shortcuts import redirect, render

from .forms import SymptomIntakeForm


def results(request):
    """Handle symptom intake submission and return a placeholder summary partial."""
    if request.method != "POST":
        return redirect("core:home")

    form = SymptomIntakeForm(request.POST)
    context = {"form": form, "submitted": None}

    if form.is_valid():
        gender_code = form.cleaned_data.get("gender") or ""
        gender_choices = dict(form.fields["gender"].choices)
        condition_choices = dict(form.fields["conditions"].choices)
        condition_codes = form.cleaned_data.get("conditions", [])

        context["submitted"] = {
            "symptoms": form.cleaned_data["symptoms"],
            "age": form.cleaned_data.get("age"),
            "gender": gender_choices.get(gender_code, "Not specified") if gender_code else "Not specified",
            "conditions": [condition_choices.get(code, code) for code in condition_codes],
        }

    is_htmx = request.headers.get("HX-Request") == "true"
    template_name = (
        "recommender/partials/results_placeholder.html"
        if is_htmx
        else "recommender/results_page.html"
    )
    return render(request, template_name, context)
