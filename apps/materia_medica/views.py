"""Views for database-only Materia Medica search and detail pages."""

from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render

from apps.core.i18n import UI_LANGUAGE_SESSION_KEY
from apps.materia_medica.models import Formulation, FormulationIngredient, Herb
from apps.materia_medica.services.search_service import (
    EXAMPLE_SEARCH_TERMS,
    SearchResults,
    normalize_search_query,
    search_materia_medica,
)


def _format_safety_alerts(alerts, ui_language: str) -> list[dict]:
    """Prepare all SafetyAlert entries with localized display fields."""
    formatted = []
    use_hinglish = ui_language == "hinglish"
    for alert in alerts:
        title = (alert.hinglish_title or alert.title) if use_hinglish else alert.title
        message = (alert.hinglish_message or alert.message) if use_hinglish else alert.message
        formatted.append(
            {
                "alert": alert,
                "title": title,
                "message": message,
            }
        )
    return formatted


def search_page(request):
    """Render the database search page with optional initial query."""
    query = request.GET.get("q", "")
    results = search_materia_medica(query) if query else SearchResults(query="")
    return render(
        request,
        "materia_medica/search.html",
        {
            "results": results,
            "query": results.query,
            "example_terms": EXAMPLE_SEARCH_TERMS,
        },
    )


def search_results(request):
    """HTMX partial endpoint returning grouped Herbs, Formulations, and Symptoms."""
    results = search_materia_medica(request.GET.get("q", ""))
    return render(
        request,
        "materia_medica/partials/search_results.html",
        {
            "results": results,
            "query": results.query,
        },
    )


def herb_detail(request, pk: int):
    """Display full classical properties, indications, alerts, and references for a Herb."""
    herb = get_object_or_404(
        Herb.objects.select_related("properties").prefetch_related(
            "indications",
            "references",
            "safety_alerts",
        ),
        pk=pk,
        is_active=True,
    )
    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    alerts = _format_safety_alerts(herb.safety_alerts.all(), ui_language)
    back_query = normalize_search_query(request.GET.get("q"))
    return render(
        request,
        "materia_medica/herb_detail.html",
        {
            "herb": herb,
            "indications": list(herb.indications.filter(is_active=True)),
            "references": list(herb.references.all()),
            "safety_alerts": alerts,
            "back_query": back_query,
        },
    )


def formulation_detail(request, pk: int):
    """Display full classical properties, ingredients, alerts, and references for a Formulation."""
    formulation = get_object_or_404(
        Formulation.objects.select_related("properties").prefetch_related(
            "indications",
            "references",
            "safety_alerts",
            Prefetch(
                "ingredient_items",
                queryset=FormulationIngredient.objects.select_related("herb"),
            ),
        ),
        pk=pk,
        is_active=True,
    )
    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    alerts = _format_safety_alerts(formulation.safety_alerts.all(), ui_language)
    back_query = normalize_search_query(request.GET.get("q"))
    return render(
        request,
        "materia_medica/formulation_detail.html",
        {
            "formulation": formulation,
            "ingredients": list(formulation.ingredient_items.all()),
            "indications": list(formulation.indications.filter(is_active=True)),
            "references": list(formulation.references.all()),
            "safety_alerts": alerts,
            "back_query": back_query,
        },
    )
