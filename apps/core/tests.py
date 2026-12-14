"""Unit tests for Gemini symptom extraction service (all API calls mocked)."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from google.genai import errors as genai_errors

from apps.core.services.gemini_service import (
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
