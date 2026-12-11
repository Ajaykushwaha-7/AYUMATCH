"""Database-backed Ayurvedic herb/formulation recommendation and safety screening service."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Prefetch

from apps.core.services.gemini_service import SymptomExtractionResult
from apps.materia_medica.models import (
    Formulation,
    FormulationIngredient,
    Herb,
    Reference,
    SafetyAlert,
    Symptom,
)
from apps.recommender.models import RecommendationReport

SEVERITY_RANK = {
    SafetyAlert.SeverityChoices.CONTRAINDICATED: 3,
    SafetyAlert.SeverityChoices.CAUTION: 2,
    SafetyAlert.SeverityChoices.INFO: 1,
}


@dataclass
class RankedRecommendation:
    """A recommended Herb or Formulation paired with matched indications and active safety alerts."""

    item: Herb | Formulation
    matched_indications: list[Symptom] = field(default_factory=list)
    active_alerts: list[SafetyAlert] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    ingredients: list[FormulationIngredient] = field(default_factory=list)
    is_contraindicated: bool = False
    highest_severity: str = ""


@dataclass
class RecommendationBundle:
    """Complete database-grounded recommendation output for a user query."""

    extraction: SymptomExtractionResult
    herbs: list[RankedRecommendation] = field(default_factory=list)
    formulations: list[RankedRecommendation] = field(default_factory=list)
    triggered_alerts: list[SafetyAlert] = field(default_factory=list)
    has_contraindications: bool = False
    report: RecommendationReport | None = None


def alert_applies_to_patient(
    alert: SafetyAlert,
    *,
    conditions: set[str],
    age: int | None,
    gender: str,
) -> bool:
    """Return True if a SafetyAlert applies to the user's selected conditions, age, and gender."""
    if alert.condition not in conditions:
        return False

    if alert.gender_restriction and gender and gender != alert.gender_restriction:
        return False

    has_age_bounds = alert.min_age is not None or alert.max_age is not None
    if has_age_bounds:
        if age is None:
            return False
        below_min = alert.min_age is not None and age < alert.min_age
        above_max = alert.max_age is not None and age > alert.max_age
        if not (below_min or above_max):
            return False

    return True


def _rank_candidates(
    queryset,
    *,
    matched_symptom_ids: set[int],
    conditions: set[str],
    age: int | None,
    gender: str,
    is_formulation: bool = False,
) -> list[RankedRecommendation]:
    """Build ranked recommendations for Herbs or Formulations matching extracted symptoms."""
    ranked: list[RankedRecommendation] = []

    for item in queryset:
        matched_indications = [
            sym for sym in item.indications.all() if sym.pk in matched_symptom_ids
        ]
        if not matched_indications:
            continue

        active_alerts = sorted(
            [
                alert
                for alert in item.safety_alerts.all()
                if alert_applies_to_patient(
                    alert,
                    conditions=conditions,
                    age=age,
                    gender=gender,
                )
            ],
            key=lambda a: (-SEVERITY_RANK.get(a.severity, 0), a.title),
        )

        highest_severity = active_alerts[0].severity if active_alerts else ""
        is_contraindicated = (
            highest_severity == SafetyAlert.SeverityChoices.CONTRAINDICATED
        )

        ingredients = (
            list(item.ingredient_items.all()) if is_formulation else []
        )

        ranked.append(
            RankedRecommendation(
                item=item,
                matched_indications=matched_indications,
                active_alerts=active_alerts,
                references=list(item.references.all()),
                ingredients=ingredients,
                is_contraindicated=is_contraindicated,
                highest_severity=highest_severity,
            )
        )

    ranked.sort(
        key=lambda rec: (
            1 if rec.is_contraindicated else 0,
            -len(rec.matched_indications),
            rec.item.name_sanskrit.lower(),
        )
    )
    return ranked


def build_recommendations(
    *,
    raw_symptom_text: str,
    extraction: SymptomExtractionResult,
    age: int | None = None,
    gender: str = "",
    conditions: list[str] | None = None,
    save_report: bool = True,
) -> RecommendationBundle:
    """Query the classical Materia Medica database for herbs, formulations, and safety alerts."""
    condition_list = list(conditions or [])
    condition_set = set(condition_list)
    matched_symptoms = extraction.matched_symptoms
    matched_symptom_ids = {sym.pk for sym in matched_symptoms}

    if not matched_symptom_ids:
        report = None
        if save_report:
            report = RecommendationReport.objects.create(
                raw_symptom_text=raw_symptom_text,
                age=age,
                gender=gender,
                conditions=condition_list,
                extracted_terms=extraction.matched_names,
                used_gemini=extraction.used_gemini,
            )
        return RecommendationBundle(extraction=extraction, report=report)

    herb_qs = (
        Herb.objects.filter(is_active=True, indications__in=matched_symptoms)
        .select_related("properties")
        .prefetch_related("indications", "references", "safety_alerts")
        .distinct()
    )
    formulation_qs = (
        Formulation.objects.filter(is_active=True, indications__in=matched_symptoms)
        .select_related("properties")
        .prefetch_related(
            "indications",
            "references",
            "safety_alerts",
            Prefetch(
                "ingredient_items",
                queryset=FormulationIngredient.objects.select_related("herb"),
            ),
        )
        .distinct()
    )

    herbs = _rank_candidates(
        herb_qs,
        matched_symptom_ids=matched_symptom_ids,
        conditions=condition_set,
        age=age,
        gender=gender,
        is_formulation=False,
    )
    formulations = _rank_candidates(
        formulation_qs,
        matched_symptom_ids=matched_symptom_ids,
        conditions=condition_set,
        age=age,
        gender=gender,
        is_formulation=True,
    )

    triggered_map: dict[int, SafetyAlert] = {}
    for rec in [*formulations, *herbs]:
        for alert in rec.active_alerts:
            triggered_map[alert.pk] = alert

    triggered_alerts = sorted(
        triggered_map.values(),
        key=lambda a: (-SEVERITY_RANK.get(a.severity, 0), a.condition, a.title),
    )
    has_contraindications = any(
        alert.severity == SafetyAlert.SeverityChoices.CONTRAINDICATED
        for alert in triggered_alerts
    )

    report = None
    if save_report:
        report = RecommendationReport.objects.create(
            raw_symptom_text=raw_symptom_text,
            age=age,
            gender=gender,
            conditions=condition_list,
            extracted_terms=extraction.matched_names,
            used_gemini=extraction.used_gemini,
        )
        report.matched_symptoms.set(matched_symptoms)
        report.recommended_herbs.set([rec.item for rec in herbs])
        report.recommended_formulations.set([rec.item for rec in formulations])

    return RecommendationBundle(
        extraction=extraction,
        herbs=herbs,
        formulations=formulations,
        triggered_alerts=triggered_alerts,
        has_contraindications=has_contraindications,
        report=report,
    )
