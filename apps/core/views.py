"""Views for the core landing and health endpoints."""

from django.http import JsonResponse
from django.shortcuts import render

from apps.recommender.forms import SymptomIntakeForm


def home(request):
    """Render the Ayurvedic symptom assessment intake page."""
    form = SymptomIntakeForm()
    return render(request, "core/home.html", {"form": form})


def health_check(request):
    """Lightweight health check endpoint."""
    return JsonResponse({"status": "ok", "app": "AyuMatch"})
