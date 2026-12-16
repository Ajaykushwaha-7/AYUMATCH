"""Forms for detailed symptom intake and patient safety context."""

from django import forms

from apps.core.i18n import TRANSLATIONS, get_labels
from apps.materia_medica.models import SafetyAlert
from apps.recommender.models import RecommendationReport


class SymptomIntakeForm(forms.Form):
    """Collect a localized symptom assessment and optional health context."""

    patient_name = forms.CharField(max_length=80, required=False)
    for_whom = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Select"),
            *RecommendationReport.ForWhomChoices.choices,
        ],
    )
    age = forms.IntegerField(min_value=0, max_value=120)
    gender = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Select"),
            *RecommendationReport.GenderChoices.choices,
        ],
    )
    symptoms = forms.CharField(
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    duration = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Select"),
            *RecommendationReport.DurationChoices.choices,
        ],
    )
    severity = forms.ChoiceField(
        required=False,
        choices=RecommendationReport.SeverityChoices.choices,
        widget=forms.RadioSelect,
    )
    conditions = forms.MultipleChoiceField(
        required=False,
        choices=SafetyAlert.ConditionChoices.choices,
        widget=forms.CheckboxSelectMultiple,
    )
    conditions_none = forms.BooleanField(required=False)
    other_conditions = forms.CharField(max_length=300, required=False)
    current_medicines = forms.CharField(max_length=300, required=False)
    allergy_details = forms.CharField(max_length=300, required=False)
    diet = forms.ChoiceField(
        required=False,
        choices=[("", "Select"), *RecommendationReport.DietChoices.choices],
    )
    sleep = forms.ChoiceField(
        required=False,
        choices=[("", "Select"), *RecommendationReport.SleepChoices.choices],
    )
    water_intake = forms.ChoiceField(
        required=False,
        choices=[("", "Select"), *RecommendationReport.WaterChoices.choices],
    )
    activity = forms.ChoiceField(
        required=False,
        choices=[("", "Select"), *RecommendationReport.LevelChoices.choices],
    )
    stress = forms.ChoiceField(
        required=False,
        choices=[("", "Select"), *RecommendationReport.LevelChoices.choices],
    )
    response_language = forms.ChoiceField(
        required=False,
        choices=[
            ("en", "English"),
            ("hi", "Hindi (Devanagari)"),
            ("hinglish", "Hinglish"),
        ],
        initial="en",
    )
    consent_given = forms.BooleanField(required=True)

    def __init__(self, *args, language: str = "en", **kwargs):
        super().__init__(*args, **kwargs)
        self.language = language
        labels = get_labels(language)
        if "response_language" not in self.initial:
            self.initial["response_language"] = (
                language if language in {"en", "hi", "hinglish"} else "en"
            )

        model_choices = {
            "for_whom": RecommendationReport.ForWhomChoices.choices,
            "gender": [
                (RecommendationReport.GenderChoices.MALE, "Male"),
                (RecommendationReport.GenderChoices.FEMALE, "Female"),
                (RecommendationReport.GenderChoices.OTHER, "Other"),
                (
                    RecommendationReport.GenderChoices.PREFER_NOT_TO_SAY,
                    "Prefer not to say",
                ),
            ],
            "duration": RecommendationReport.DurationChoices.choices,
            "severity": RecommendationReport.SeverityChoices.choices,
            "diet": RecommendationReport.DietChoices.choices,
            "sleep": RecommendationReport.SleepChoices.choices,
            "water_intake": RecommendationReport.WaterChoices.choices,
            "activity": RecommendationReport.LevelChoices.choices,
            "stress": RecommendationReport.LevelChoices.choices,
        }
        for field_name, choices in model_choices.items():
            field = self.fields[field_name]
            translated = [
                (value, labels[f"{field_name}_{value}"])
                for value, _display in choices
            ]
            if field_name != "severity":
                field.choices = [("", labels["select_option"]), *translated]
            else:
                field.choices = translated

        self.fields["conditions"].choices = [
            (value, labels[f"condition_{value}"])
            for value, _display in SafetyAlert.ConditionChoices.choices
        ]
        self.fields["response_language"].choices = [
            (code, labels.get(f"answer_option_{code}", TRANSLATIONS[code]["language_name"]))
            for code in TRANSLATIONS
        ]
        self.fields["patient_name"].label = labels["patient_name_label"]
        self.fields["for_whom"].label = labels["for_whom_label"]
        self.fields["age"].label = labels["age_label"]
        self.fields["gender"].label = labels["gender_label"]
        self.fields["symptoms"].label = labels["symptoms_label"]
        self.fields["symptoms"].help_text = labels["symptoms_help"]
        self.fields["duration"].label = labels["duration_label"]
        self.fields["severity"].label = labels["severity_label"]
        self.fields["conditions"].label = labels["conditions_label"]
        self.fields["conditions_none"].label = labels["conditions_none"]
        self.fields["other_conditions"].label = labels["other_conditions_label"]
        self.fields["current_medicines"].label = labels["current_medicines_label"]
        self.fields["allergy_details"].label = labels["allergy_details_label"]
        for field_name in ("diet", "sleep", "water_intake", "activity", "stress"):
            self.fields[field_name].label = labels[f"{field_name}_label"]
        self.fields["response_language"].label = labels["response_language"]
        self.fields["consent_given"].label = labels["assessment_consent"]

        self.fields["patient_name"].widget.attrs["maxlength"] = 80
        self.fields["patient_name"].widget.attrs["placeholder"] = labels["patient_name_placeholder"]
        self.fields["age"].widget.attrs.update({"min": 0, "max": 120})
        self.fields["symptoms"].widget.attrs.update(
            {
                "rows": 4,
                "maxlength": 1000,
                "placeholder": labels["symptoms_placeholder"],
            }
        )
        self.fields["current_medicines"].widget.attrs["maxlength"] = 300
        self.fields["other_conditions"].widget.attrs["maxlength"] = 300
        self.fields["allergy_details"].widget.attrs["maxlength"] = 300
        for field in self.fields.values():
            if isinstance(field.widget, (forms.Select, forms.NumberInput, forms.TextInput, forms.Textarea)):
                field.widget.attrs["class"] = "form-control"
        self.fields["severity"].widget.attrs["class"] = "severity-radio-input"
        self.fields["conditions"].widget.attrs["class"] = "condition-checkbox"
        self.fields["conditions_none"].widget.attrs["class"] = "condition-checkbox"
        self.fields["consent_given"].widget.attrs["class"] = "consent-checkbox"

        for field_name in self.fields:
            self.fields[field_name].error_messages["invalid_choice"] = labels["invalid_choice"]
            self.fields[field_name].error_messages["required"] = labels["field_required"]
        self.fields["symptoms"].error_messages["max_length"] = labels["symptoms_too_long"]
        self.fields["patient_name"].error_messages["max_length"] = labels["name_too_long"]
        self.fields["current_medicines"].error_messages["max_length"] = labels["medicines_too_long"]
        self.fields["other_conditions"].error_messages["max_length"] = labels[
            "other_conditions_too_long"
        ]
        self.fields["allergy_details"].error_messages["max_length"] = labels[
            "allergy_details_too_long"
        ]
        self.fields["age"].error_messages.update(
            {
                "invalid": labels["invalid_number"],
                "min_value": labels["age_minimum"],
                "max_value": labels["age_maximum"],
            }
        )
        self.fields["conditions"].error_messages["invalid_choice"] = labels["invalid_choice"]
        self.fields["consent_given"].error_messages["required"] = labels[
            "assessment_consent_required"
        ]
        self.quick_symptoms = [
            (term, labels[f"quick_symptom_{term}"])
            for term in (
                "fever",
                "headache",
                "acidity",
                "constipation",
                "cough",
                "joint_pain",
                "insomnia",
                "back_pain",
            )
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
            raise forms.ValidationError(self.fields["symptoms"].error_messages["required"])
        return value

    def clean(self):
        cleaned_data = super().clean()
        cleaned_data["patient_name"] = cleaned_data.get("patient_name", "").strip()
        cleaned_data["other_conditions"] = cleaned_data.get("other_conditions", "").strip()
        cleaned_data["current_medicines"] = cleaned_data.get("current_medicines", "").strip()
        cleaned_data["allergy_details"] = cleaned_data.get("allergy_details", "").strip()
        if cleaned_data.get("conditions_none"):
            cleaned_data["conditions"] = []
        return cleaned_data
