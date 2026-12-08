"""Admin registration for Recommender models."""

from django.contrib import admin

from .models import RecommendationReport


@admin.register(RecommendationReport)
class RecommendationReportAdmin(admin.ModelAdmin):
    list_display = ("id", "age", "gender", "used_gemini", "created_at")
    list_filter = ("used_gemini", "gender", "created_at")
    search_fields = ("raw_symptom_text",)
    readonly_fields = ("id", "created_at")
    filter_horizontal = ("matched_symptoms", "recommended_herbs", "recommended_formulations")
