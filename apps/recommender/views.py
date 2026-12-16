"""Views for Ayurvedic symptom assessment and HTMX recommendation partials."""

import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.core.i18n import (
    LANGUAGE_SESSION_KEY,
    SUPPORTED_LANGUAGES,
    SUPPORTED_UI_LANGUAGES,
    UI_LANGUAGE_SESSION_KEY,
    get_labels,
)
from apps.core.services.gemini_service import extract_symptoms
from apps.materia_medica.models import SafetyAlert
from apps.recommender.models import RecommendationReport
from apps.recommender.services.action_plan import normalize_action_plan
from apps.recommender.services.analytics_service import build_analytics_context
from apps.recommender.services.gemini_recommender import generate_recommendations
from apps.recommender.services.pdf_report import create_recommendation_pdf
from apps.recommender.services.recommendation_service import (
    build_recommendations,
    build_database_top_suggestions,
    build_top_suggestions,
    enrich_ai_recommendations,
)

from .forms import SymptomIntakeForm

GUEST_REPORT_SESSION_KEY = "guest_latest_report_id"


def results(request):
    """Handle symptom intake submission, match classical remedies, and render results."""
    if request.method != "POST":
        return redirect("core:home")

    ui_language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if ui_language not in SUPPORTED_UI_LANGUAGES:
        ui_language = "en"
    session_language = request.session.get(LANGUAGE_SESSION_KEY, ui_language)
    if session_language not in SUPPORTED_LANGUAGES:
        session_language = ui_language
    requested_language = request.POST.get("response_language", "")
    response_language = (
        requested_language
        if requested_language in SUPPORTED_LANGUAGES
        else session_language
    )
    form = SymptomIntakeForm(
        request.POST,
        initial={"response_language": response_language},
        language=ui_language,
    )
    form_valid = form.is_valid()
    response_language = form.cleaned_data.get("response_language", response_language)
    if response_language not in SUPPORTED_LANGUAGES:
        response_language = session_language
    request.session[LANGUAGE_SESSION_KEY] = response_language
    answer_labels = get_labels(response_language)
    context = {
        "form": form,
        "submitted": None,
        "extraction": None,
        "bundle": None,
        "ai_recommendations": None,
        "ai_unavailable": False,
        "ai_unavailable_reason": "",
        "ai_model_name": "",
        "top_suggestions": [],
        "action_plan": None,
        "debug": settings.DEBUG,
        "answer_ui": answer_labels,
        "response_language": response_language,
        "result_page": True,
        "report_id": None,
    }

    if form_valid:
        intake = form.cleaned_data
        symptoms_text = intake["symptoms"]
        age = intake["age"]
        gender_code = intake.get("gender") or ""
        condition_codes = intake.get("conditions", [])

        extraction = extract_symptoms(symptoms_text)
        bundle = build_recommendations(
            raw_symptom_text=symptoms_text,
            extraction=extraction,
            age=age,
            gender=gender_code,
            conditions=condition_codes,
            user=request.user if request.user.is_authenticated else None,
            response_language=response_language,
            patient_name=intake.get("patient_name", ""),
            for_whom=intake.get("for_whom", ""),
            conditions_none=intake.get("conditions_none", False),
            other_conditions=intake.get("other_conditions", ""),
            duration=intake.get("duration", ""),
            severity=intake.get("severity", ""),
            current_medicines=intake.get("current_medicines", ""),
            allergy_details=intake.get("allergy_details", ""),
            diet=intake.get("diet", ""),
            sleep=intake.get("sleep", ""),
            water_intake=intake.get("water_intake", ""),
            activity=intake.get("activity", ""),
            stress=intake.get("stress", ""),
            consent_given=intake.get("consent_given", False),
        )
        gemini_result = generate_recommendations(
            symptoms_text,
            age=age,
            gender=gender_code,
            conditions=condition_codes,
            response_language=response_language,
            duration=intake.get("duration", ""),
            severity=intake.get("severity", ""),
            other_conditions=intake.get("other_conditions", ""),
            current_medicines=intake.get("current_medicines", ""),
            allergy_details=intake.get("allergy_details", ""),
            diet=intake.get("diet", ""),
            sleep=intake.get("sleep", ""),
            water_intake=intake.get("water_intake", ""),
            activity=intake.get("activity", ""),
            stress=intake.get("stress", ""),
        )
        if gemini_result.recommendations is not None:
            action_plan = normalize_action_plan(
                gemini_result.recommendations.get("action_plan"),
                response_language,
            )
            context["ai_model_name"] = gemini_result.model_name
            (
                ai_recommendations,
                matched_herbs,
                matched_formulations,
            ) = enrich_ai_recommendations(
                gemini_result.recommendations,
                conditions=condition_codes,
                age=age,
                gender=gender_code,
            )
            ai_recommendations["action_plan"] = action_plan
            context["ai_recommendations"] = ai_recommendations
            context["top_suggestions"] = build_top_suggestions(ai_recommendations)
            if bundle.report is not None:
                bundle.report.ai_recommendations = gemini_result.recommendations
                bundle.report.action_plan = action_plan
                bundle.report.used_gemini = True
                bundle.report.save(
                    update_fields=["ai_recommendations", "action_plan", "used_gemini"]
                )
                bundle.report.recommended_herbs.add(*matched_herbs)
                bundle.report.recommended_formulations.add(*matched_formulations)
        else:
            action_plan = normalize_action_plan(None, response_language)
            context["top_suggestions"] = build_database_top_suggestions(bundle)
            context["ai_unavailable"] = True
            context["ai_unavailable_reason"] = gemini_result.fallback_label
            if bundle.report is not None:
                bundle.report.action_plan = action_plan
                bundle.report.save(update_fields=["action_plan"])

        context["submitted"] = {
            "symptoms": symptoms_text,
            "age": age,
            "gender": (
                answer_labels.get(f"gender_{gender_code}", gender_code)
                if gender_code
                else answer_labels["not_specified"]
            ),
            "conditions": [
                answer_labels.get(f"condition_{code}", code)
                for code in condition_codes
            ],
        }
        context["extraction"] = extraction
        context["bundle"] = bundle
        context["action_plan"] = action_plan
        if bundle.report is not None:
            context["report_id"] = bundle.report.id
            if not (request.user and request.user.is_authenticated):
                request.session[GUEST_REPORT_SESSION_KEY] = str(bundle.report.id)

    is_htmx = request.headers.get("HX-Request") == "true"
    template_name = (
        "recommender/partials/results_placeholder.html"
        if is_htmx
        else "recommender/results_page.html"
    )
    return render(request, template_name, context)


def download_report_pdf(request, report_id):
    """Download a saved report only when it belongs to the current user/session."""
    reports = RecommendationReport.objects.select_related("user").prefetch_related(
        "recommended_herbs",
        "recommended_formulations",
    )
    if request.user.is_authenticated:
        report = get_object_or_404(reports, pk=report_id, user=request.user)
    else:
        if request.session.get(GUEST_REPORT_SESSION_KEY) != str(report_id):
            raise Http404
        report = get_object_or_404(reports, pk=report_id, user__isnull=True)

    pdf_content = create_recommendation_pdf(report)
    response = HttpResponse(pdf_content, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="ayumatch-report-{report.pk}.pdf"'
    )
    return response


@login_required
def analytics_dashboard(request):
    """Show aggregate recommender usage analytics to staff only."""
    if not request.user.is_staff:
        raise PermissionDenied
    language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if language not in SUPPORTED_UI_LANGUAGES:
        language = "en"
    labels = get_labels(language)
    context = build_analytics_context(labels)

    condition_labels = {
        value: labels[f"condition_{value}"]
        for value, _display in SafetyAlert.ConditionChoices.choices
    }

    def localized_choice(prefix, value):
        return labels.get(f"{prefix}_{value}", labels["not_specified"]) if value else labels["not_specified"]

    recent_assessments = []
    for report in context["recent_assessments"]:
        response_language_key = f"analytics_language_{report.response_language}"
        recent_assessments.append(
            {
                "report": report,
                "user_name": (
                    report.user.username if report.user else labels["analytics_no_user"]
                ),
                "gender": labels.get(
                    f"analytics_gender_{report.gender or 'unknown'}",
                    labels["analytics_gender_unknown"],
                ),
                "for_whom": localized_choice("for_whom", report.for_whom),
                "duration": localized_choice("duration", report.duration),
                "severity": localized_choice("severity", report.severity),
                "conditions": [
                    condition_labels.get(condition, condition)
                    for condition in report.conditions
                ],
                "diet": localized_choice("diet", report.diet),
                "sleep": localized_choice("sleep", report.sleep),
                "water_intake": localized_choice("water_intake", report.water_intake),
                "activity": localized_choice("activity", report.activity),
                "stress": localized_choice("stress", report.stress),
                "answer_language": labels.get(
                    response_language_key, report.response_language
                ),
                "source": labels[
                    "analytics_gemini_status"
                    if report.used_gemini
                    else "analytics_fallback_status"
                ],
            }
        )
    context.update({"ui": labels, "recent_assessments": recent_assessments})
    return render(request, "recommender/analytics_dashboard.html", context)


@login_required
def analytics_report_detail(request, report_id):
    """Show a read-only assessment snapshot to staff."""
    if not request.user.is_staff:
        raise PermissionDenied
    language = request.session.get(UI_LANGUAGE_SESSION_KEY, "en")
    if language not in SUPPORTED_UI_LANGUAGES:
        language = "en"
    labels = get_labels(language)
    report = get_object_or_404(
        RecommendationReport.objects.select_related("user").prefetch_related(
            "matched_symptoms",
            "recommended_herbs",
            "recommended_formulations",
        ),
        pk=report_id,
    )
    condition_values = [
        labels.get(f"condition_{condition}", condition)
        for condition in report.conditions
    ]
    if not condition_values and report.conditions_none:
        condition_values = [labels["none_selected"]]
    intake_rows = [
        (labels["analytics_patient_name"], report.patient_name or labels["not_specified"]),
        (labels["analytics_for_whom"], labels.get(f"for_whom_{report.for_whom}", labels["not_specified"])),
        (labels["analytics_age"], report.age if report.age is not None else labels["not_specified"]),
        (labels["analytics_gender"], labels.get(f"analytics_gender_{report.gender or 'unknown'}", labels["analytics_gender_unknown"])),
        (labels["analytics_symptoms"], report.raw_symptom_text),
        (labels["analytics_duration"], labels.get(f"duration_{report.duration}", labels["not_specified"])),
        (labels["analytics_severity"], labels.get(f"severity_{report.severity}", labels["not_specified"])),
        (labels["analytics_conditions"], ", ".join(condition_values) or labels["not_specified"]),
        (labels["analytics_other_conditions"], report.other_conditions or labels["not_specified"]),
        (labels["analytics_current_medicines"], report.current_medicines or labels["not_specified"]),
        (labels["analytics_allergy_details"], report.allergy_details or labels["not_specified"]),
        (labels["analytics_diet"], labels.get(f"diet_{report.diet}", labels["not_specified"])),
        (labels["analytics_sleep"], labels.get(f"sleep_{report.sleep}", labels["not_specified"])),
        (labels["analytics_water_intake"], labels.get(f"water_intake_{report.water_intake}", labels["not_specified"])),
        (labels["analytics_activity"], labels.get(f"activity_{report.activity}", labels["not_specified"])),
        (labels["analytics_stress"], labels.get(f"stress_{report.stress}", labels["not_specified"])),
        (labels["analytics_answer_language"], labels.get(f"analytics_language_{report.response_language}", report.response_language)),
        (labels["analytics_consent"], labels["yes"] if report.consent_given else labels["no"]),
    ]
    context = {
        "ui": labels,
        "report": report,
        "user_name": report.user.username if report.user else labels["analytics_no_user"],
        "gender": labels.get(
            f"analytics_gender_{report.gender or 'unknown'}",
            labels["analytics_gender_unknown"],
        ),
        "conditions": condition_values,
        "intake_rows": intake_rows,
        "answer_language": labels.get(
            f"analytics_language_{report.response_language}",
            report.response_language,
        ),
        "source": labels[
            "analytics_gemini_status"
            if report.used_gemini
            else "analytics_fallback_status"
        ],
        "matched_symptoms": report.matched_symptoms.all(),
        "herbs": report.recommended_herbs.all(),
        "formulations": report.recommended_formulations.all(),
        "extracted_terms_json": json.dumps(
            report.extracted_terms,
            ensure_ascii=False,
            indent=2,
        ),
        "recommendations_json": json.dumps(
            report.ai_recommendations,
            ensure_ascii=False,
            indent=2,
        ),
    }
    return render(request, "recommender/analytics_report_detail.html", context)
