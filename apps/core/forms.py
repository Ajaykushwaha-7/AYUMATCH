"""Authentication forms with translated labels and required history consent."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.forms.utils import ErrorList

from apps.core.i18n import get_labels


class RegistrationForm(UserCreationForm):
    """Create a built-in Django user after required history-storage consent."""

    consent = forms.BooleanField(required=True)

    class Meta:
        model = get_user_model()
        fields = ("username",)

    def __init__(self, *args, language: str = "en", **kwargs):
        super().__init__(*args, **kwargs)
        labels = get_labels(language)
        self.labels = labels
        self.error_messages = {
            **self.error_messages,
            "password_mismatch": labels["registration_password_mismatch"],
        }
        self.fields["consent"].label = labels["consent_text"]
        self.fields["consent"].error_messages["required"] = labels["consent_required"]
        for field_name, label in (
            ("username", "username_label"),
            ("password1", "password_label"),
            ("password2", "password_confirm_label"),
        ):
            self.fields[field_name].label = labels[label]
            self.fields[field_name].widget.attrs["class"] = "form-control"
            self.fields[field_name].error_messages["required"] = labels[
                "field_required"
            ]
        self.fields["username"].error_messages["unique"] = labels["username_taken"]
        self.fields["consent"].widget.attrs["class"] = "form-checkbox"

    def _post_clean(self):
        super()._post_clean()
        if (
            self.errors.get("password2")
            and self.cleaned_data.get("password1")
            and self.cleaned_data.get("password1")
            == self.cleaned_data.get("password2")
        ):
            self._errors["password2"] = ErrorList(
                [self.labels["password_validation_error"]]
            )


class LoginForm(AuthenticationForm):
    """Use Django's standard authentication and password verification."""

    def __init__(self, *args, language: str = "en", **kwargs):
        super().__init__(*args, **kwargs)
        labels = get_labels(language)
        self.error_messages = {
            **self.error_messages,
            "invalid_login": labels["login_invalid"],
        }
        self.fields["username"].label = labels["username_label"]
        self.fields["password"].label = labels["password_label"]
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"
            field.error_messages["required"] = labels["field_required"]
