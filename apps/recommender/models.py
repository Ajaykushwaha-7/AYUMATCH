"""Models for storing recommendation query snapshots for PDF export and review."""

import uuid
from django.conf import settings
from django.db import models


class RecommendationReport(models.Model):
    """Snapshot of a user symptom query and database-derived recommendations."""

    class ForWhomChoices(models.TextChoices):
        MYSELF = "myself", "Myself"
        FAMILY_MEMBER = "family_member", "Family member"

    class GenderChoices(models.TextChoices):
        FEMALE = "female", "Female"
        MALE = "male", "Male"
        OTHER = "other", "Other"
        PREFER_NOT_TO_SAY = "prefer_not_to_say", "Prefer not to say"

    class DurationChoices(models.TextChoices):
        ONE_TO_TWO_DAYS = "1_2_days", "1-2 days"
        THREE_TO_SEVEN_DAYS = "3_7_days", "3-7 days"
        ONE_TO_FOUR_WEEKS = "1_4_weeks", "1-4 weeks"
        MORE_THAN_ONE_MONTH = "more_than_1_month", "More than 1 month"

    class SeverityChoices(models.TextChoices):
        MILD = "mild", "Mild"
        MODERATE = "moderate", "Moderate"
        SEVERE = "severe", "Severe"

    class DietChoices(models.TextChoices):
        VEGETARIAN = "vegetarian", "Vegetarian"
        NON_VEGETARIAN = "non_vegetarian", "Non-vegetarian"
        MIXED = "mixed", "Mixed"

    class SleepChoices(models.TextChoices):
        LESS = "less", "Less"
        NORMAL = "normal", "Normal"
        MORE = "more", "More"

    class LevelChoices(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    class WaterChoices(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="recommendation_reports",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    raw_symptom_text = models.TextField()
    patient_name = models.CharField(max_length=80, blank=True)
    for_whom = models.CharField(
        max_length=20,
        blank=True,
        choices=ForWhomChoices.choices,
    )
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
    conditions_none = models.BooleanField(default=False)
    other_conditions = models.CharField(max_length=300, blank=True)
    duration = models.CharField(max_length=30, blank=True, choices=DurationChoices.choices)
    severity = models.CharField(max_length=20, blank=True, choices=SeverityChoices.choices)
    current_medicines = models.CharField(max_length=300, blank=True)
    allergy_details = models.CharField(max_length=300, blank=True)
    diet = models.CharField(max_length=20, blank=True, choices=DietChoices.choices)
    sleep = models.CharField(max_length=20, blank=True, choices=SleepChoices.choices)
    water_intake = models.CharField(max_length=20, blank=True, choices=WaterChoices.choices)
    activity = models.CharField(max_length=20, blank=True, choices=LevelChoices.choices)
    stress = models.CharField(max_length=20, blank=True, choices=LevelChoices.choices)
    consent_given = models.BooleanField(default=False)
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
    action_plan = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured step-by-step guidance saved with the assessment.",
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
