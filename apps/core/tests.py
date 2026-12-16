"""Unit tests for Gemini symptom extraction service (all API calls mocked)."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from google.genai import errors as genai_errors

from apps.recommender.models import RecommendationReport
from apps.core.i18n import TRANSLATIONS, TranslationLookup
from apps.core.services.gemini_service import (
    SymptomExtractionResult,
    extract_symptoms,
    fallback_keyword_match,
)
from apps.core.services.gemini_config import get_gemini_models
from apps.core.services.gemini_client import (
    DEFAULT_REQUEST_TIMEOUT_MS,
    get_gemini_timeout_ms,
)
from apps.materia_medica.models import Symptom, SymptomSynonym


class GeminiServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.hyperacidity = Symptom.objects.create(
            name="Hyperacidity",
            sanskrit_name="Amlapitta",
            category="Gastrointestinal",
            description="Burning sensation and sour belching.",
        )
        SymptomSynonym.objects.create(
            symptom=cls.hyperacidity, term="acid reflux", language="en"
        )
        SymptomSynonym.objects.create(
            symptom=cls.hyperacidity, term="khatti dakar", language="hi"
        )

        cls.insomnia = Symptom.objects.create(
            name="Insomnia",
            sanskrit_name="Anidra",
            category="Neurological",
            description="Difficulty falling asleep.",
        )
        SymptomSynonym.objects.create(
            symptom=cls.insomnia, term="neend na aana", language="hi"
        )

        cls.cough = Symptom.objects.create(
            name="Cough",
            sanskrit_name="Kasa",
            category="Respiratory",
            description="Dry or productive cough.",
        )
        SymptomSynonym.objects.create(symptom=cls.cough, term="khansi", language="hi")

        cls.memory = Symptom.objects.create(
            name="Memory and Concentration Issues",
            sanskrit_name="Smriti Daurbalya",
            category="Neurological",
        )

    @override_settings(
        GEMINI_API_KEY="fake-test-key",
        GEMINI_MODEL="models/gemini-3.5-flash-lite",
    )
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_extract_symptoms_success_and_prompt_grounding(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(
            text='["Hyperacidity", "Insomnia"]'
        )
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("pet me jalan aur neend nahi aati")

        self.assertTrue(result.used_gemini)
        self.assertEqual(result.fallback_reason, "")
        self.assertEqual(result.matched_names, ["Hyperacidity", "Insomnia"])
        self.assertEqual(json.loads(result.to_json()), ["Hyperacidity", "Insomnia"])

        # Verify prompt contains canonical DB symptoms + synonyms and forbids herbs/dosages.
        call_kwargs = mock_client.models.generate_content.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-3.5-flash-lite")
        self.assertIn("Hyperacidity", call_kwargs["contents"])
        self.assertIn("khatti dakar", call_kwargs["contents"])
        self.assertIn("neend na aana", call_kwargs["contents"])
        self.assertIn("NEVER suggest", call_kwargs["config"].system_instruction)
        self.assertIsInstance(call_kwargs["contents"], str)
        self.assertIsInstance(call_kwargs["config"].system_instruction, str)
        self.assertEqual(call_kwargs["config"].response_mime_type, "application/json")
        self.assertIsNone(call_kwargs["config"].response_schema)
        self.assertIsNone(call_kwargs["config"].temperature)

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_extract_symptoms_filters_out_non_db_items(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(
            text='["Hyperacidity", "Triphala Churna", "Unknown Condition"]'
        )
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("acid reflux")

        self.assertTrue(result.used_gemini)
        self.assertEqual(result.matched_names, ["Hyperacidity"])

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_extract_symptoms_returns_empty_list_when_nothing_matches(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(text="[]")
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("my car engine is making noise")

        self.assertTrue(result.used_gemini)
        self.assertEqual(result.matched_names, [])
        self.assertEqual(result.to_json(), "[]")

    @override_settings(GEMINI_API_KEY="")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_missing_api_key_falls_back_to_keyword_matching(self, mock_client_cls):
        result = extract_symptoms("having khatti dakar and khansi since yesterday")

        mock_client_cls.assert_not_called()
        self.assertFalse(result.used_gemini)
        self.assertEqual(result.fallback_reason, "missing_api_key")
        self.assertEqual(result.matched_names, ["Cough", "Hyperacidity"])

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_timeout_falls_back_gracefully(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = TimeoutError("Request timed out")
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("neend na aana")

        self.assertFalse(result.used_gemini)
        self.assertEqual(result.fallback_reason, "timeout")
        self.assertEqual(result.matched_names, ["Insomnia"])

    @override_settings(GEMINI_TIMEOUT_SECONDS=5)
    def test_configured_gemini_timeout_is_clamped_to_ten_seconds(self):
        self.assertEqual(get_gemini_timeout_ms(), 10000)

    @override_settings(GEMINI_TIMEOUT_SECONDS=20)
    def test_configured_gemini_timeout_is_converted_to_milliseconds(self):
        self.assertEqual(get_gemini_timeout_ms(), 20000)

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_explicit_timeout_cannot_go_below_ten_seconds(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(
            text='["Cough"]'
        )
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("khansi", timeout_ms=4000)

        self.assertTrue(result.used_gemini)
        self.assertEqual(
            mock_client_cls.call_args.kwargs["http_options"].timeout,
            10000,
        )

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_invalid_json_falls_back_gracefully(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.return_value = SimpleNamespace(
            text="Not valid JSON at all"
        )
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("acid reflux")

        self.assertFalse(result.used_gemini)
        self.assertEqual(result.fallback_reason, "invalid_json")
        self.assertEqual(result.matched_names, ["Hyperacidity"])

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    @patch("apps.core.services.gemini_client.time.sleep")
    def test_rate_limit_api_error_falls_back_gracefully(self, mock_sleep, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = genai_errors.APIError(
            429, {"error": {"message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}}
        )
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("khansi")

        self.assertFalse(result.used_gemini)
        self.assertEqual(result.fallback_reason, "rate_limit")
        self.assertEqual(result.matched_names, ["Cough"])
        self.assertEqual(mock_client.models.generate_content.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 1)

    @override_settings(GEMINI_API_KEY="bad-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_invalid_api_key_error_falls_back_gracefully(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = genai_errors.APIError(
            401, {"error": {"message": "API key not valid", "status": "UNAUTHENTICATED"}}
        )
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("coughing all night")

        self.assertFalse(result.used_gemini)
        self.assertEqual(result.fallback_reason, "invalid_api_key")
        self.assertEqual(result.matched_names, ["Cough"])

    @override_settings(
        GEMINI_API_KEY="secret-test-key",
        GEMINI_MODEL="test-model",
        GEMINI_MODELS="test-model",
    )
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_bad_request_logs_google_details_without_api_key(self, mock_client_cls):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = genai_errors.APIError(
            400,
            {
                "error": {
                    "message": (
                        "Unsupported generation config secret-test-key. "
                        "Manually set deadline 4s is too short."
                    ),
                    "status": "INVALID_ARGUMENT",
                    "details": [
                        {
                            "fieldViolations": [
                                {"field": "generationConfig.responseSchema"}
                            ]
                        }
                    ],
                }
            },
        )
        mock_client_cls.return_value = mock_client

        with self.assertLogs("apps.core.services.gemini_client", level="WARNING") as logs:
            result = extract_symptoms("khansi")

        self.assertFalse(result.used_gemini)
        output = "\n".join(logs.output)
        self.assertIn("http_status=400", output)
        self.assertIn("google_status=INVALID_ARGUMENT", output)
        self.assertIn("Unsupported generation config [REDACTED]", output)
        self.assertIn("Gemini timeout configuration bug", output)
        self.assertIn(f"timeout_ms={DEFAULT_REQUEST_TIMEOUT_MS}", output)
        self.assertIn("generationConfig.responseSchema", output)
        self.assertNotIn("secret-test-key", output)
        self.assertEqual(mock_client.models.generate_content.call_count, 1)

    @override_settings(
        GEMINI_MODEL="models/preferred",
        GEMINI_MODELS="preferred,models/backup,preferred",
    )
    def test_model_chain_keeps_preferred_first_and_removes_duplicates(self):
        self.assertEqual(get_gemini_models(), ["preferred", "backup"])

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="first-model",
        GEMINI_MODELS="first-model,second-model",
    )
    @patch("apps.core.services.gemini_client.time.sleep")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_503_retries_same_model_then_falls_back_to_next_model(
        self,
        mock_client_cls,
        mock_sleep,
    ):
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = [
            genai_errors.APIError(503, {"error": {"message": "high demand"}}),
            genai_errors.APIError(503, {"error": {"message": "high demand"}}),
            SimpleNamespace(text='["Cough"]'),
        ]
        mock_client_cls.return_value = mock_client

        result = extract_symptoms("khansi")

        self.assertTrue(result.used_gemini)
        self.assertEqual(result.model_name, "second-model")
        self.assertEqual(
            [
                call.kwargs["model"]
                for call in mock_client.models.generate_content.call_args_list
            ],
            ["first-model", "first-model", "second-model"],
        )
        mock_sleep.assert_called_once_with(1)

    def test_fallback_keyword_match_avoids_stopword_false_positives(self):
        matches = fallback_keyword_match("having stomach issues and acidity")
        names = [s.name for s in matches]
        self.assertEqual(names, ["Hyperacidity"])
        self.assertNotIn("Memory and Concentration Issues", names)


class AccountViewTests(TestCase):
    def test_base_template_includes_theme_toggle_and_early_theme_script(self):
        response = self.client.get(reverse("core:home"))

        self.assertContains(response, 'aria-label="Toggle dark mode"')
        self.assertContains(response, 'setAttribute("data-theme", theme)')
        self.assertContains(response, 'localStorage.getItem("ayumatch-theme")')

    def test_navbar_changes_for_authenticated_users(self):
        guest_response = self.client.get(reverse("core:home"))
        self.assertContains(guest_response, reverse("core:login"))
        self.assertContains(guest_response, reverse("core:register"))

        user = get_user_model().objects.create_user(
            username="nav-user",
            password="Strong-Unique-Passphrase-742!",
        )
        self.client.force_login(user)
        member_response = self.client.get(reverse("core:home"))

        self.assertContains(member_response, "Hi, nav-user")
        self.assertContains(member_response, reverse("core:history"))
        self.assertContains(member_response, reverse("core:logout"))
        self.assertContains(member_response, 'method="post"')

    def test_registration_requires_consent_and_creates_a_hashed_password(self):
        registration_url = reverse("core:register")
        password = "Strong-Unique-Passphrase-742!"

        rejected = self.client.post(
            registration_url,
            {
                "username": "history-user",
                "password1": password,
                "password2": password,
            },
        )
        self.assertEqual(rejected.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username="history-user").exists())

        response = self.client.post(
            registration_url,
            {
                "username": "history-user",
                "password1": password,
                "password2": password,
                "consent": "on",
            },
        )

        self.assertRedirects(response, reverse("core:history"))
        user = get_user_model().objects.get(username="history-user")
        self.assertTrue(user.check_password(password))
        self.assertNotEqual(user.password, password)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_login_uses_django_authentication_and_redirects_to_history(self):
        user = get_user_model().objects.create_user(
            username="login-user",
            password="Strong-Unique-Passphrase-742!",
        )

        response = self.client.post(
            reverse("core:login"),
            {
                "username": "login-user",
                "password": "Strong-Unique-Passphrase-742!",
            },
        )

        self.assertRedirects(response, reverse("core:history"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_history_lists_only_the_signed_in_users_reports(self):
        owner = get_user_model().objects.create_user(
            username="history-owner",
            password="Strong-Unique-Passphrase-742!",
        )
        other_user = get_user_model().objects.create_user(
            username="history-other",
            password="Strong-Unique-Passphrase-742!",
        )
        RecommendationReport.objects.create(
            user=owner,
            raw_symptom_text="my symptom search",
            response_language="hinglish",
            patient_name="History Patient",
            severity=RecommendationReport.SeverityChoices.MODERATE,
        )
        RecommendationReport.objects.create(
            user=other_user,
            raw_symptom_text="someone-else-private-search",
        )
        self.client.force_login(owner)

        response = self.client.get(reverse("core:history"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "my symptom search")
        self.assertContains(response, "History Patient")
        self.assertContains(response, "Moderate")
        self.assertContains(response, "Hinglish")
        self.assertContains(response, "Download PDF")
        self.assertNotContains(response, "someone-else-private-search")

    def test_history_result_is_owner_only_and_guests_are_redirected(self):
        owner = get_user_model().objects.create_user(
            username="report-owner",
            password="Strong-Unique-Passphrase-742!",
        )
        other_user = get_user_model().objects.create_user(
            username="report-other",
            password="Strong-Unique-Passphrase-742!",
        )
        report = RecommendationReport.objects.create(
            user=owner,
            raw_symptom_text="reopen this assessment",
            response_language="hinglish",
            ai_recommendations={
                "summary": "Saved assessment summary.",
                "herbs": [],
                "formulations": [],
            },
            used_gemini=True,
        )
        result_url = reverse("core:history_result", args=[report.id])

        self.assertRedirects(
            self.client.get(result_url),
            f"{reverse('core:login')}?next={result_url}",
            fetch_redirect_response=False,
        )

        self.client.force_login(other_user)
        self.assertEqual(self.client.get(result_url).status_code, 404)

        self.client.force_login(owner)
        response = self.client.get(result_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'lang="hinglish"')
        self.assertContains(response, "Chhota Jawab")
        self.assertContains(response, "Saved assessment summary.")
        self.assertContains(response, "reopen this assessment")
        self.assertContains(response, "PDF download karein")

    def test_privacy_page_discloses_stored_fields_and_gemini_processing(self):
        response = self.client.get(reverse("core:privacy"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "response language")
        self.assertContains(response, "Google Gemini")
        self.assertContains(response, "not shared with other site users")

    def test_ui_language_switch_updates_nav_and_defaults_answer_language(self):
        response = self.client.post(
            reverse("core:set_ui_language"),
            {"language": "hi", "next": reverse("core:home")},
        )
        self.assertRedirects(response, reverse("core:home"))

        home_response = self.client.get(reverse("core:home"))

        self.assertContains(home_response, 'lang="hi"')
        self.assertContains(home_response, "लक्षण आकलन")
        self.assertNotContains(home_response, ">Symptom Assessment<")
        self.assertEqual(
            home_response.context["form"].initial["response_language"],
            "hi",
        )

    def test_hinglish_is_supported_as_a_website_ui_language(self):
        response = self.client.post(
            reverse("core:set_ui_language"),
            {"language": "hinglish", "next": reverse("core:home")},
        )
        self.assertRedirects(response, reverse("core:home"))

        home_response = self.client.get(reverse("core:home"))
        self.assertContains(home_response, '<html lang="hinglish">')
        self.assertContains(home_response, "Health history")
        self.assertContains(home_response, "HINGLISH")
        self.assertEqual(home_response.context["ui_language"], "hinglish")

    def test_ui_and_answer_languages_remain_independent(self):
        self.client.post(
            reverse("core:set_ui_language"),
            {"language": "hi", "next": reverse("core:home")},
        )
        recommendations = {
            "summary": "Aapko bukhar aur sir dard hai.",
            "herbs": [],
            "formulations": [],
            "see_doctor_if": "Bukhar badhe to doctor se baat karein.",
        }
        bundle = SimpleNamespace(
            report=None,
            herbs=[],
            formulations=[],
            triggered_alerts=[],
        )
        extraction = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
            used_gemini=True,
        )
        with (
            patch("apps.recommender.views.extract_symptoms", return_value=extraction),
            patch("apps.recommender.views.build_recommendations", return_value=bundle),
            patch(
                "apps.recommender.views.generate_recommendations",
                return_value=SimpleNamespace(
                    recommendations=recommendations,
                    model_name="test-model",
                    fallback_label="",
                ),
            ) as generate,
            patch(
                "apps.recommender.views.enrich_ai_recommendations",
                return_value=(recommendations, [], []),
            ),
            patch("apps.recommender.views.build_top_suggestions", return_value=[]),
        ):
            response = self.client.post(
                reverse("recommender:results"),
                {
                    "symptoms": "bukhar aur sir dard",
                    "age": "34",
                    "consent_given": "on",
                    "response_language": "hinglish",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "लक्षण आकलन")
        self.assertContains(response, "Chhota Jawab")
        self.assertContains(response, "Aapko bukhar aur sir dard hai.")
        self.assertContains(response, 'lang="hi"')
        self.assertContains(response, 'lang="hinglish"')
        self.assertEqual(response.context["ui_language"], "hi")
        self.assertEqual(response.context["response_language"], "hinglish")
        self.assertEqual(
            generate.call_args.kwargs["response_language"],
            "hinglish",
        )

        self.client.post(
            reverse("core:set_ui_language"),
            {"language": "en", "next": reverse("core:home")},
        )
        home_response = self.client.get(reverse("core:home"))
        self.assertEqual(
            home_response.context["form"].initial["response_language"],
            "hinglish",
        )

    def test_translation_helper_falls_back_to_english_for_missing_ui_keys(self):
        with patch.dict(TRANSLATIONS["hi"], {}, clear=True):
            helper = TranslationLookup("hi")
            self.assertEqual(
                helper["site_tagline"],
                TRANSLATIONS["en"]["site_tagline"],
            )
        response = self.client.get(reverse("core:home"))
        self.assertIsInstance(response.context["translate"], TranslationLookup)

    def test_non_staff_users_do_not_see_the_knowledge_admin_link(self):
        user = get_user_model().objects.create_user(
            username="regular-member",
            password="Strong-Unique-Passphrase-742!",
        )
        self.client.force_login(user)

        response = self.client.get(reverse("core:home"))

        self.assertNotContains(response, "Knowledge Admin")
        self.assertNotContains(response, reverse("recommender:analytics_dashboard"))

        staff_user = get_user_model().objects.create_user(
            username="analytics-navbar-staff",
            password="Strong-Unique-Passphrase-742!",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        english_response = self.client.get(reverse("core:home"))
        self.assertContains(english_response, "Dashboard")
        self.assertContains(
            english_response,
            reverse("recommender:analytics_dashboard"),
        )

        self.client.post(
            reverse("core:set_ui_language"),
            {"language": "hi", "next": reverse("core:home")},
        )
        hindi_response = self.client.get(reverse("core:home"))
        self.assertContains(hindi_response, "डैशबोर्ड")
        self.assertContains(hindi_response, "प्रशासन")
        self.assertContains(hindi_response, 'aria-label="मेनू"')

    def test_navbar_dropdowns_and_privacy_placement(self):
        privacy_url = reverse("core:privacy")

        # Guest sees Login and Register, no user/admin dropdowns, Privacy in footer only.
        guest_response = self.client.get(reverse("core:home"))
        guest_html = guest_response.content.decode("utf-8")
        self.assertNotIn('data-dropdown="admin"', guest_html)
        self.assertNotIn('data-dropdown="user"', guest_html)
        self.assertIn(reverse("core:login"), guest_html)
        self.assertIn(reverse("core:register"), guest_html)

        nav_start = guest_html.index("<header class=\"site-header\">")
        nav_end = guest_html.index("</header>")
        footer_start = guest_html.index("<footer class=\"site-footer\"")
        header_html = guest_html[nav_start:nav_end]
        footer_html = guest_html[footer_start:]
        self.assertNotIn(privacy_url, header_html)
        self.assertIn(privacy_url, footer_html)

        # Normal authenticated user sees user dropdown, does NOT see Admin dropdown.
        normal_user = get_user_model().objects.create_user(
            username="plain-user",
            password="Strong-Unique-Passphrase-742!",
        )
        self.client.force_login(normal_user)
        user_html = self.client.get(reverse("core:home")).content.decode("utf-8")
        self.assertNotIn('data-dropdown="admin"', user_html)
        self.assertIn('data-dropdown="user"', user_html)
        self.assertIn("plain-user", user_html)
        self.assertIn(reverse("core:history"), user_html)
        self.assertIn(reverse("core:logout"), user_html)

        # Staff user sees Admin dropdown containing Dashboard and Knowledge Admin.
        staff_user = get_user_model().objects.create_user(
            username="staff-admin",
            password="Strong-Unique-Passphrase-742!",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        staff_html = self.client.get(reverse("core:home")).content.decode("utf-8")
        self.assertIn('data-dropdown="admin"', staff_html)
        self.assertIn("admin-menu-panel", staff_html)
        self.assertIn(reverse("recommender:analytics_dashboard"), staff_html)
        self.assertIn("/admin/", staff_html)
        self.assertIn('data-dropdown="user"', staff_html)
