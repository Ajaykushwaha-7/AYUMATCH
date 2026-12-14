"""Views for the core landing and health endpoints."""

from django.http import JsonResponse
from django.shortcuts import render

from apps.core.i18n import LANGUAGE_SESSION_KEY
from apps.recommender.forms import SymptomIntakeForm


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
