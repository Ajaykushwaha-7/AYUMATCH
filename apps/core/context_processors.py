"""Shared template context processors for AyuMatch."""

from django.conf import settings


def site_context(request):
    """Expose shared configuration constants to all templates."""
    return {
        "medical_disclaimer": settings.MEDICAL_DISCLAIMER,
    }
