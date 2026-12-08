"""Forms for symptom intake and patient safety context."""

from django import forms

from apps.materia_medica.models import SafetyAlert
from apps.recommender.models import RecommendationReport


class SymptomIntakeForm(forms.Form):
    """Capture user symptoms along with optional age, gender, and existing conditions."""

    symptoms = forms.CharField(
        label="Describe Your Symptoms",
        max_length=1500,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": "form-control",
                "placeholder": (
                    "e.g., burning sensation in chest after meals, sour belching, "
                    "mild constipation, and disturbed sleep..."
                ),
                "required": True,
            }
        ),
        help_text="Enter symptoms in plain English or common terms (e.g., acidity, dry cough, joint stiffness).",
    )
    age = forms.IntegerField(
        label="Age (years)",
        required=False,
        min_value=1,
        max_value=120,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "placeholder": "Optional (e.g., 34)",
                "min": 1,
                "max": 120,
            }
        ),
    )
    gender = forms.ChoiceField(
        label="Gender",
        required=False,
        choices=[("", "Prefer not to say"), *RecommendationReport.GenderChoices.choices],
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    conditions = forms.MultipleChoiceField(
        label="Existing Health Conditions",
        required=False,
        choices=SafetyAlert.ConditionChoices.choices,
        widget=forms.CheckboxSelectMultiple,
        help_text="Select any applicable conditions so safety alerts can be checked.",
    )

    def clean_symptoms(self) -> str:
        value = self.cleaned_data.get("symptoms", "").strip()
        if not value:
            raise forms.ValidationError("Please enter at least one symptom description.")
        return value
