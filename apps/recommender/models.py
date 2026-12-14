"""Models for storing recommendation query snapshots for PDF export and review."""

import uuid
from django.conf import settings
from django.db import models


class RecommendationReport(models.Model):
    """Snapshot of a user symptom query and database-derived recommendations."""

    class GenderChoices(models.TextChoices):
        FEMALE = "female", "Female"
        MALE = "male", "Male"
        OTHER = "other", "Other"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="recommendation_reports",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    raw_symptom_text = models.TextField()
    response_language = models.CharField(max_length=20, default="en")
    age = models.PositiveSmallIntegerField(null=True, blank=True)
    gender = models.CharField(
        max_length=20,
        blank=True,
        choices=GenderChoices.choices,
    )
    conditions = models.JSONField(
        default=list,
        blank=True,
        help_text="List of selected condition keys (e.g., ['diabetes']).",
    )
    extracted_terms = models.JSONField(
        default=list,
        blank=True,
        help_text="Structured symptom terms returned by Gemini / fallback extractor.",
    )
    ai_recommendations = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured Gemini recommendation output for later report/PDF rendering.",
    )
    matched_symptoms = models.ManyToManyField(
        "materia_medica.Symptom",
        related_name="recommendation_reports",
        blank=True,
    )
    recommended_herbs = models.ManyToManyField(
        "materia_medica.Herb",
        related_name="recommendation_reports",
        blank=True,
    )
    recommended_formulations = models.ManyToManyField(
        "materia_medica.Formulation",
        related_name="recommendation_reports",
        blank=True,
    )
    used_gemini = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Report {self.id} ({self.created_at:%Y-%m-%d %H:%M})"
