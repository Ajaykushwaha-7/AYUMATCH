from django.http import JsonResponse
from django.shortcuts import render


def home(request):
    """Render the landing page (full intake UI will be wired in a later phase)."""
    return render(request, "core/home.html")


def health_check(request):
    """Lightweight health check endpoint."""
    return JsonResponse({"status": "ok", "app": "AyuMatch"})
