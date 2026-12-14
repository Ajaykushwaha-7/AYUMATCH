"""Views for the core landing and health endpoints."""

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.i18n import (
    LANGUAGE_SESSION_KEY,
    SUPPORTED_LANGUAGES,
    get_labels,
)
from apps.core.services.gemini_service import SymptomExtractionResult
from apps.materia_medica.models import SafetyAlert
from apps.recommender.forms import SymptomIntakeForm
from apps.recommender.models import RecommendationReport
from apps.recommender.services.recommendation_service import (
    build_recommendations,
    build_top_suggestions,
    enrich_ai_recommendations,
)

from .forms import LoginForm, RegistrationForm


class LocalizedLoginView(LoginView):
    """Django's built-in login flow with labels from the selected language."""

    template_name = "accounts/login.html"
    authentication_form = LoginForm
    next_page = "core:history"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        language = self.request.session.get(LANGUAGE_SESSION_KEY, "en")
        kwargs["language"] = language if language in SUPPORTED_LANGUAGES else "en"
        return kwargs


def register(request):
    """Register a user after they agree to save symptom searches for history."""
    language = request.session.get(LANGUAGE_SESSION_KEY, "en")
    if language not in SUPPORTED_LANGUAGES:
        language = "en"
    form = RegistrationForm(
        request.POST if request.method == "POST" else None,
        language=language,
    )
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("core:history")
    return render(request, "accounts/register.html", {"form": form})


def privacy(request):
    """Explain stored assessment fields and external Gemini processing."""
    return render(request, "accounts/privacy.html")


@login_required
def history(request):
    """Show only the signed-in user's saved assessment reports."""
    language = request.session.get(LANGUAGE_SESSION_KEY, "en")
    if language not in SUPPORTED_LANGUAGES:
        language = "en"
    reports = [
        {
            "report": report,
            "language_name": get_labels(
                report.response_language
                if report.response_language in SUPPORTED_LANGUAGES
                else "en"
            )["language_name"],
        }
        for report in RecommendationReport.objects.filter(user=request.user)
    ]
    return render(
        request,
        "accounts/history.html",
        {"reports": reports, "response_language": language},
    )


@login_required
def history_result(request, report_id):
    """Reopen a saved report only for its owner, without calling Gemini."""
    report = get_object_or_404(
        RecommendationReport,
        id=report_id,
        user=request.user,
    )
    language = (
        report.response_language
        if report.response_language in SUPPORTED_LANGUAGES
        else "en"
    )
    form = SymptomIntakeForm(
        initial={"response_language": language},
        language=language,
    )
    gender_choices = dict(form.fields["gender"].choices)
    condition_choices = dict(SafetyAlert.ConditionChoices.choices)
    extraction = SymptomExtractionResult(
        matched_symptoms=list(report.matched_symptoms.all()),
        matched_names=report.extracted_terms or [],
        used_gemini=report.used_gemini,
    )
    bundle = build_recommendations(
        raw_symptom_text=report.raw_symptom_text,
        extraction=extraction,
        age=report.age,
        gender=report.gender,
        conditions=report.conditions,
        save_report=False,
    )
    ai_recommendations = None
    top_suggestions = []
    if isinstance(report.ai_recommendations, dict) and report.ai_recommendations:
        ai_recommendations, _, _ = enrich_ai_recommendations(
            report.ai_recommendations,
            conditions=report.conditions,
            age=report.age,
            gender=report.gender,
        )
        top_suggestions = build_top_suggestions(ai_recommendations)

    return render(
        request,
        "recommender/results_page.html",
        {
            "form": form,
            "submitted": {
                "symptoms": report.raw_symptom_text,
                "age": report.age,
                "gender": gender_choices.get(report.gender, "Not specified"),
                "conditions": [
                    condition_choices.get(condition, condition)
                    for condition in report.conditions
                ],
            },
            "extraction": extraction,
            "bundle": bundle,
            "ai_recommendations": ai_recommendations,
            "ai_unavailable": False,
            "ai_unavailable_reason": "",
            "ai_model_name": "",
            "top_suggestions": top_suggestions,
            "debug": settings.DEBUG,
            "ui": get_labels(language),
            "response_language": language,
            "history_back": True,
        },
    )


def home(request):
    """Render the Ayurvedic symptom assessment intake page."""
    language = request.session.get(LANGUAGE_SESSION_KEY, "en")
    form = SymptomIntakeForm(
        initial={"response_language": language},
        language=language,
    )
    return render(
        request,
        "core/home.html",
        {"form": form, "response_language": language},
    )


def health_check(request):
    """Lightweight health check endpoint."""
    return JsonResponse({"status": "ok", "app": "AyuMatch"})
