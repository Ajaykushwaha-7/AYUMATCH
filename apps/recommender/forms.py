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
        max_length=1500,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "class": "form-control",
                "required": True,
            }
        ),
    )
    age = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=120,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "min": 1,
                "max": 120,
            }
        ),
    )
    gender = forms.ChoiceField(
        required=False,
        choices=[("", "Prefer not to say"), *RecommendationReport.GenderChoices.choices],
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    conditions = forms.MultipleChoiceField(
        required=False,
        choices=SafetyAlert.ConditionChoices.choices,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, language: str = "en", **kwargs):
        super().__init__(*args, **kwargs)
        self.language = language
        if "response_language" not in self.initial:
            self.initial["response_language"] = (
                language if language in {"en", "hi"} else "en"
            )
        labels = get_labels(language)
        self.fields["response_language"].label = labels["response_language"]
        self.fields["response_language"].choices = [
            (
                code,
                labels.get(
                    f"answer_option_{code}",
                    TRANSLATIONS[code].get("language_name", code),
                ),
            )
            for code in TRANSLATIONS
        ]
        self.fields["response_language"].error_messages["invalid_choice"] = labels[
            "invalid_choice"
        ]
        self.fields["symptoms"].label = labels["symptoms_label"]
        self.fields["symptoms"].help_text = labels["symptoms_help"]
        self.fields["symptoms"].widget.attrs["placeholder"] = labels[
            "symptoms_placeholder"
        ]
        self.fields["symptoms"].error_messages.update(
            {
                "required": labels["field_required"],
                "max_length": labels["symptoms_too_long"],
            }
        )
        self.fields["age"].label = labels["age_label"]
        self.fields["age"].widget.attrs["placeholder"] = labels["age_placeholder"]
        self.fields["age"].error_messages.update(
            {
                "invalid": labels["invalid_number"],
                "min_value": labels["age_minimum"],
                "max_value": labels["age_maximum"],
            }
        )
        self.fields["gender"].label = labels["gender_label"]
        self.fields["gender"].choices = [
            ("", labels["gender_prefer_not"]),
            *[
                (value, labels[f"gender_{value}"])
                for value, _display in RecommendationReport.GenderChoices.choices
            ],
        ]
        self.fields["gender"].error_messages["invalid_choice"] = labels[
            "invalid_choice"
        ]
        self.fields["conditions"].label = labels["conditions_label"]
        self.fields["conditions"].help_text = labels["conditions_help"]
        self.fields["conditions"].choices = [
            (value, labels[f"condition_{value}"])
            for value, _display in SafetyAlert.ConditionChoices.choices
        ]
        self.fields["conditions"].error_messages["invalid_choice"] = labels[
            "invalid_choice"
        ]
        self.fields["response_language"].widget.attrs["class"] = "form-control"
        self.fields["age"].error_messages["required"] = get_label(
            "field_required", language
        )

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
