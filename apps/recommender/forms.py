"""Forms for symptom intake and patient safety context."""

from django import forms

from apps.core.i18n import TRANSLATIONS, get_label, get_labels
from apps.materia_medica.models import SafetyAlert
from apps.recommender.models import RecommendationReport


class SymptomIntakeForm(forms.Form):
    """Capture user symptoms along with optional age, gender, and existing conditions."""

    response_language = forms.ChoiceField(
        required=False,
        choices=[
            ("en", "English"),
            ("hi", "Hindi (Devanagari)"),
            ("hinglish", "Hinglish"),
        ],
        initial="en",
        widget=forms.Select(attrs={"class": "form-control"}),
    )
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
        help_text="Describe symptoms in English, Hindi, or Hinglish. Typos are okay.",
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

    def __init__(self, *args, language: str = "en", **kwargs):
        super().__init__(*args, **kwargs)
        self.language = language
        labels = get_labels(language)
        self.fields["response_language"].label = labels["response_language"]
        self.fields["symptoms"].error_messages["required"] = get_label(
            "field_required",
            language,
        )
        self.fields["response_language"].choices = [
            (code, get_labels(code)["language_name"])
            for code in TRANSLATIONS
        ]

    def clean_response_language(self) -> str:
        return (
            self.cleaned_data.get("response_language")
            or self.initial.get("response_language")
            or "en"
        )

    def clean_symptoms(self) -> str:
        value = self.cleaned_data.get("symptoms", "").strip()
        if not value:
            raise forms.ValidationError(
                get_label("symptoms_required", self.language)
            )
        return value
