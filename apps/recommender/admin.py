"""Read-only Django admin for recommendation reports."""

import csv
import json

from django.contrib import admin
from django.http import HttpResponse

from .models import RecommendationReport


class AccountTypeFilter(admin.SimpleListFilter):
    title = "account type"
    parameter_name = "account_type"

    def lookups(self, request, model_admin):
        return (("guest", "Guest"), ("registered", "Registered"))

    def queryset(self, request, queryset):
        if self.value() == "guest":
            return queryset.filter(user__isnull=True)
        if self.value() == "registered":
            return queryset.filter(user__isnull=False)
        return queryset


def _csv_cell(value):
    """Prevent spreadsheet applications from evaluating user-controlled formulas."""
    value = "" if value is None else str(value)
    if value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@admin.register(RecommendationReport)
class RecommendationReportAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "account_type",
        "username",
        "created_at",
        "short_symptoms",
        "patient_name",
        "for_whom",
        "age",
        "gender",
        "duration",
        "severity",
        "conditions",
        "other_conditions",
        "current_medicines",
        "allergy_details",
        "diet",
        "sleep",
        "water_intake",
        "activity",
        "stress",
        "response_language",
        "consent_given",
        "used_gemini",
    )
    list_filter = (
        ("created_at", admin.DateFieldListFilter),
        "gender",
        "duration",
        "severity",
        "response_language",
        "used_gemini",
        AccountTypeFilter,
    )
    search_fields = ("user__username", "patient_name", "raw_symptom_text")
    readonly_fields = tuple(
        field.name
        for field in RecommendationReport._meta.get_fields()
        if not field.auto_created
    )
    actions = ("export_selected_reports",)

    @admin.display(description="Account")
    def account_type(self, obj):
        return "Guest" if obj.user_id is None else "Registered"

    @admin.display(description="User", ordering="user__username")
    def username(self, obj):
        return obj.user.username if obj.user_id else "Guest"

    @admin.display(description="Symptoms")
    def short_symptoms(self, obj):
        return obj.raw_symptom_text[:80]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Export selected reports to CSV")
    def export_selected_reports(self, request, queryset):
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            'attachment; filename="recommendation-reports.csv"'
        )
        writer = csv.writer(response)
        writer.writerow(
            (
                "id",
                "user",
                "created_at",
                "raw_symptom_text",
                "patient_name",
                "for_whom",
                "age",
                "gender",
                "duration",
                "severity",
                "conditions",
                "conditions_none",
                "other_conditions",
                "current_medicines",
                "allergy_details",
                "diet",
                "sleep",
                "water_intake",
                "activity",
                "stress",
                "response_language",
                "consent_given",
                "used_gemini",
                "extracted_terms",
                "ai_recommendations",
                "matched_symptoms",
                "recommended_herbs",
                "recommended_formulations",
            )
        )
        reports = queryset.select_related("user").prefetch_related(
            "matched_symptoms",
            "recommended_herbs",
            "recommended_formulations",
        )
        for report in reports:
            writer.writerow(
                _csv_cell(value)
                for value in (
                    report.pk,
                    report.user.username if report.user_id else "Guest",
                    report.created_at.isoformat(),
                    report.raw_symptom_text,
                    report.patient_name,
                    report.for_whom,
                    report.age,
                    report.gender,
                    report.duration,
                    report.severity,
                    json.dumps(report.conditions, ensure_ascii=False),
                    report.conditions_none,
                    report.other_conditions,
                    report.current_medicines,
                    report.allergy_details,
                    report.diet,
                    report.sleep,
                    report.water_intake,
                    report.activity,
                    report.stress,
                    report.response_language,
                    report.consent_given,
                    "Gemini" if report.used_gemini else "Database fallback",
                    json.dumps(report.extracted_terms, ensure_ascii=False),
                    json.dumps(report.ai_recommendations, ensure_ascii=False),
                    ", ".join(item.name for item in report.matched_symptoms.all()),
                    ", ".join(
                        f"{item.name_sanskrit} ({item.name_english})"
                        for item in report.recommended_herbs.all()
                    ),
                    ", ".join(
                        f"{item.name_sanskrit} ({item.name_english})"
                        for item in report.recommended_formulations.all()
                    ),
                )
            )
        return response
