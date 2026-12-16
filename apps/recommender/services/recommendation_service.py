"""Database-backed Ayurvedic herb/formulation recommendation and safety screening service."""

from __future__ import annotations

import re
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


def build_top_suggestions(recommendations: dict | None) -> list[dict[str, str]]:
    """Return up to three named AI suggestions in a template-safe shape."""
    if not isinstance(recommendations, dict):
        return []

    suggestions = []
    for recommendation_type in ("formulations", "herbs"):
        entries = recommendations.get(recommendation_type)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            database_match = entry.get("database_match")
            if not isinstance(database_match, dict):
                database_match = {}
            sanskrit_name = next(
                (
                    value.strip()
                    for value in (
                        database_match.get("name_sanskrit"),
                        entry.get("name_sanskrit"),
                    )
                    if isinstance(value, str) and value.strip()
                ),
                "",
            )
            common_name = next(
                (
                    value.strip()
                    for value in (
                        database_match.get("name_english"),
                        entry.get("name_english"),
                    )
                    if isinstance(value, str) and value.strip()
                ),
                "",
            )
            name = sanskrit_name or common_name
            if sanskrit_name and common_name and common_name.casefold() != sanskrit_name.casefold():
                name = f"{sanskrit_name} ({common_name})"
            if name:
                suggestions.append({"name": name})
                if len(suggestions) == 3:
                    return suggestions
    return suggestions


def build_database_top_suggestions(bundle: RecommendationBundle) -> list[dict[str, str]]:
    """Return up to three saved database suggestions using Sanskrit and common names."""
    suggestions = []
    for recommendation in [*bundle.formulations, *bundle.herbs]:
        sanskrit_name = recommendation.item.name_sanskrit.strip()
        common_name = recommendation.item.name_english.strip()
        name = sanskrit_name or common_name
        if sanskrit_name and common_name and common_name.casefold() != sanskrit_name.casefold():
            name = f"{sanskrit_name} ({common_name})"
        if name:
            suggestions.append({"name": name})
        if len(suggestions) == 3:
            break
    return suggestions


def _normalize_item_name(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]+", " ", value.casefold()).split())


def enrich_ai_recommendations(
    recommendations: dict,
    *,
    conditions: list[str],
    age: int | None,
    gender: str,
) -> tuple[dict, list[Herb], list[Formulation]]:
    """Attach verified local properties and applicable safety alerts to AI matches."""
    condition_set = set(conditions)
    herbs = list(
        Herb.objects.filter(is_active=True)
        .select_related("properties")
        .prefetch_related("references", "safety_alerts")
    )
    formulations = list(
        Formulation.objects.filter(is_active=True)
        .select_related("properties")
        .prefetch_related("references", "safety_alerts")
    )

    def find_match(names: list[str], items: list[Herb] | list[Formulation], *, is_herb: bool):
        wanted = {
            _normalize_item_name(name)
            for name in names
            if isinstance(name, str) and name.strip()
        }
        for item in items:
            item_names = [item.name_english, item.name_sanskrit]
            if is_herb:
                item_names.append(item.botanical_name)
            if isinstance(item.synonyms, list):
                item_names.extend(alias for alias in item.synonyms if isinstance(alias, str))
            if wanted.intersection(
                _normalize_item_name(name)
                for name in item_names
                if isinstance(name, str) and name.strip()
            ):
                return item
        return None

    def build_cards(
        recommendations_key: str,
        items: list[Herb] | list[Formulation],
        *,
        is_herb: bool,
    ) -> tuple[list[dict], list]:
        cards = []
        matched_items = []
        recommendations_for_type = recommendations.get(recommendations_key)
        if not isinstance(recommendations_for_type, list):
            recommendations_for_type = []
        for recommendation in recommendations_for_type:
            if not isinstance(recommendation, dict):
                continue
            sanskrit_name = recommendation.get("name_sanskrit")
            english_name = recommendation.get("name_english")
            matched = find_match(
                [sanskrit_name, english_name],
                items,
                is_herb=is_herb,
            )
            card = dict(recommendation)
            card["database_match"] = None
            if matched is not None:
                matched_items.append(matched)
                properties = matched.properties
                database_properties = None
                if properties is not None:
                    database_properties = {
                        "rasa": properties.rasa,
                        "guna": properties.guna,
                        "virya": properties.get_virya_display(),
                        "vipaka": properties.get_vipaka_display(),
                    }
                applicable_alerts = [
                    alert
                    for alert in matched.safety_alerts.all()
                    if alert_applies_to_patient(
                        alert,
                        conditions=condition_set,
                        age=age,
                        gender=gender,
                    )
                ]
                card["database_match"] = {
                    "name_sanskrit": matched.name_sanskrit,
                    "name_english": matched.name_english,
                    "properties": database_properties,
                    "references": [
                        {
                            "text_name": reference.text_name,
                            "section": reference.section,
                            "chapter": reference.chapter,
                            "verse": reference.verse,
                            "verified": reference.verified,
                        }
                        for reference in matched.references.all()
                    ],
                    "cautions": [
                        {
                            "title": alert.title,
                            "hinglish_title": alert.hinglish_title,
                            "condition": alert.get_condition_display(),
                            "condition_code": alert.condition,
                            "severity": alert.get_severity_display(),
                            "severity_code": alert.severity,
                            "message": alert.message,
                            "hinglish_message": alert.hinglish_message,
                        }
                        for alert in applicable_alerts
                    ],
                }
            cards.append(card)
        return cards, matched_items

    enriched = dict(recommendations)
    enriched["herbs"], matched_herbs = build_cards("herbs", herbs, is_herb=True)
    enriched["formulations"], matched_formulations = build_cards(
        "formulations", formulations, is_herb=False
    )
    return enriched, matched_herbs, matched_formulations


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
    user=None,
    response_language: str = "en",
    patient_name: str = "",
    for_whom: str = "",
    conditions_none: bool = False,
    other_conditions: str = "",
    duration: str = "",
    severity: str = "",
    current_medicines: str = "",
    allergy_details: str = "",
    diet: str = "",
    sleep: str = "",
    water_intake: str = "",
    activity: str = "",
    stress: str = "",
    consent_given: bool = False,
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
                patient_name=patient_name,
                for_whom=for_whom,
                age=age,
                gender=gender,
                conditions=condition_list,
                conditions_none=conditions_none,
                other_conditions=other_conditions,
                duration=duration,
                severity=severity,
                current_medicines=current_medicines,
                allergy_details=allergy_details,
                diet=diet,
                sleep=sleep,
                water_intake=water_intake,
                activity=activity,
                stress=stress,
                consent_given=consent_given,
                user=user,
                response_language=response_language,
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
            patient_name=patient_name,
            for_whom=for_whom,
            age=age,
            gender=gender,
            conditions=condition_list,
            conditions_none=conditions_none,
            other_conditions=other_conditions,
            duration=duration,
            severity=severity,
            current_medicines=current_medicines,
            allergy_details=allergy_details,
            diet=diet,
            sleep=sleep,
            water_intake=water_intake,
            activity=activity,
            stress=stress,
            consent_given=consent_given,
            user=user,
            response_language=response_language,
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
