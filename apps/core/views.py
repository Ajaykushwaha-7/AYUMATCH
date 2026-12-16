"""Views for the core landing and health endpoints."""

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.http import HttpResponseNotAllowed, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core.i18n import (
    LANGUAGE_SESSION_KEY,
    SUPPORTED_LANGUAGES,
    SUPPORTED_UI_LANGUAGES,
    UI_LANGUAGE_SESSION_KEY,
    get_labels,
)
from apps.core.services.gemini_service import SymptomExtractionResult
from apps.recommender.forms import SymptomIntakeForm
from apps.recommender.models import RecommendationReport
from apps.recommender.services.action_plan import normalize_action_plan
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
        language = self.request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
        kwargs["language"] = (
            language if language in SUPPORTED_UI_LANGUAGES else "en"
        )
        return kwargs


class LocalizedLogoutView(LogoutView):
    """Keep the website language preference when Django clears auth session data."""

    next_page = "core:home"

    def post(self, request, *args, **kwargs):
        ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY)
        answer_language = request.session.get(LANGUAGE_SESSION_KEY)
        response = super().post(request, *args, **kwargs)
        if ui_language in SUPPORTED_UI_LANGUAGES:
            request.session[UI_LANGUAGE_SESSION_KEY] = ui_language
        if answer_language in SUPPORTED_LANGUAGES:
            request.session[LANGUAGE_SESSION_KEY] = answer_language
        return response


def register(request):
    """Register a user after they agree to save symptom searches for history."""
    language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if language not in SUPPORTED_UI_LANGUAGES:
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
    language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if language not in SUPPORTED_UI_LANGUAGES:
        language = "en"
    labels = get_labels(language)
    reports = [
        {
            "report": report,
            "language_name": get_labels(
                report.response_language
                if report.response_language in SUPPORTED_LANGUAGES
                else "en"
            )["language_name"],
            "severity_name": labels.get(
                f"severity_{report.severity}",
                labels["not_specified"],
            ),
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
    request.session[LANGUAGE_SESSION_KEY] = language
    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if ui_language not in SUPPORTED_UI_LANGUAGES:
        ui_language = "en"
    answer_labels = get_labels(language)
    form = SymptomIntakeForm(
        initial={"response_language": language},
        language=ui_language,
    )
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
    saved_action_plan = report.action_plan
    if not saved_action_plan and isinstance(report.ai_recommendations, dict):
        saved_action_plan = report.ai_recommendations.get("action_plan")
    action_plan = normalize_action_plan(saved_action_plan, language)
    if ai_recommendations is not None:
        ai_recommendations["action_plan"] = action_plan

    return render(
        request,
        "recommender/results_page.html",
        {
            "form": form,
            "submitted": {
                "symptoms": report.raw_symptom_text,
                "age": report.age,
                "gender": (
                    answer_labels.get(f"gender_{report.gender}", report.gender)
                    if report.gender
                    else answer_labels["not_specified"]
                ),
                "conditions": [
                    answer_labels.get(f"condition_{condition}", condition)
                    for condition in report.conditions
                ],
            },
            "extraction": extraction,
            "bundle": bundle,
            "ai_recommendations": ai_recommendations,
            "action_plan": action_plan,
            "ai_unavailable": False,
            "ai_unavailable_reason": "",
            "ai_model_name": "",
            "top_suggestions": top_suggestions,
            "debug": settings.DEBUG,
            "answer_ui": answer_labels,
            "response_language": language,
            "history_back": True,
            "result_page": True,
            "report_id": report.id,
        },
    )


def home(request):
    """Render the Ayurvedic symptom assessment intake page."""
    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if ui_language not in SUPPORTED_UI_LANGUAGES:
        ui_language = "en"
    answer_language = request.session.get(LANGUAGE_SESSION_KEY, ui_language)
    if answer_language not in SUPPORTED_LANGUAGES:
        answer_language = ui_language
    form = SymptomIntakeForm(
        initial={"response_language": answer_language},
        language=ui_language,
    )
    return render(
        request,
        "core/home.html",
        {
            "form": form,
            "response_language": answer_language,
            "ui_language": ui_language,
        },
    )


def set_ui_language(request):
    """Set the website UI language without changing the answer language."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    language = request.POST.get("language")
    if language in SUPPORTED_UI_LANGUAGES:
        request.session[UI_LANGUAGE_SESSION_KEY] = language
    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        next_url = ""
    return redirect(next_url or "core:home")


def health_check(request):
    """Lightweight health check endpoint."""
    return JsonResponse({"status": "ok", "app": "AyuMatch"})
