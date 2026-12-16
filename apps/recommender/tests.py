"""Tests for symptom intake, database recommendations, safety filtering, and HTMX partials."""

from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from google.genai import errors as genai_errors

from apps.core.services.gemini_client import DEFAULT_REQUEST_TIMEOUT_MS
from apps.core.i18n import TRANSLATIONS, get_labels
from apps.core.services.gemini_service import SymptomExtractionResult
from apps.materia_medica.models import (
    Formulation,
    FormulationIngredient,
    Herb,
    Property,
    Reference,
    SafetyAlert,
    Symptom,
    SymptomSynonym,
)
from apps.recommender.models import RecommendationReport
from apps.recommender.forms import SymptomIntakeForm
from apps.recommender.services.gemini_recommender import (
    GeminiRecommendationResult,
    generate_recommendations,
)
from apps.recommender.services.pdf_report import _build_story, create_recommendation_pdf
from apps.recommender.services.recommendation_service import (
    alert_applies_to_patient,
    build_recommendations,
    build_top_suggestions,
)


def valid_intake_data(**overrides):
    """Provide required fields for tests that exercise valid assessment submissions."""
    data = {"age": "34", "consent_given": "on"}
    data.update(overrides)
    return data


class SymptomIntakeViewTests(TestCase):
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
        cls.cough = Symptom.objects.create(
            name="Cough",
            sanskrit_name="Kasa",
            category="Respiratory",
            description="Dry or productive cough.",
        )

        cls.ref = Reference.objects.create(
            text_name=Reference.ClassicalTextChoices.BHAVAPRAKASHA_NIGHANTU,
            section="Haritakyadi Varga",
            verified=False,
        )

        cls.amalaki_prop = Property.objects.create(
            rasa="Amla, Madhura, Kashaya",
            guna="Laghu, Ruksha, Shita",
            virya=Property.ViryaChoices.SHITA,
            vipaka=Property.VipakaChoices.MADHURA,
            dosha_effect="Pacifies Pitta",
        )
        cls.amalaki = Herb.objects.create(
            name_english="Indian Gooseberry",
            name_sanskrit="Amalaki",
            botanical_name="Emblica officinalis",
            synonyms=["Amla"],
            part_used="Fruit pericarp",
            typical_dosage="3-6 g churna",
            anupana="Lukewarm water",
            properties=cls.amalaki_prop,
        )
        cls.amalaki.indications.add(cls.hyperacidity)
        cls.amalaki.references.add(cls.ref)

        cls.yashti_prop = Property.objects.create(
            rasa="Madhura",
            guna="Guru, Snigdha",
            virya=Property.ViryaChoices.SHITA,
            vipaka=Property.VipakaChoices.MADHURA,
            dosha_effect="Pacifies Vata and Pitta",
        )
        cls.yashtimadhu = Herb.objects.create(
            name_english="Licorice",
            name_sanskrit="Yashtimadhu",
            botanical_name="Glycyrrhiza glabra",
            part_used="Root",
            typical_dosage="2-4 g churna",
            anupana="Warm milk",
            properties=cls.yashti_prop,
        )
        cls.yashtimadhu.indications.add(cls.hyperacidity, cls.cough)
        cls.yashtimadhu.references.add(cls.ref)

        cls.avipattikar_prop = Property.objects.create(
            rasa="Madhura, Katu",
            guna="Laghu, Snigdha",
            virya=Property.ViryaChoices.SHITA,
            vipaka=Property.VipakaChoices.MADHURA,
            dosha_effect="Pacifies Pitta",
        )
        cls.avipattikar = Formulation.objects.create(
            name_english="Avipattikar Powder",
            name_sanskrit="Avipattikar Churna",
            formulation_type=Formulation.FormulationTypeChoices.CHURNA,
            typical_dosage="3-6 g before meals",
            anupana="Water",
            properties=cls.avipattikar_prop,
        )
        cls.avipattikar.indications.add(cls.hyperacidity)
        cls.avipattikar.references.add(cls.ref)
        FormulationIngredient.objects.create(
            formulation=cls.avipattikar,
            herb=cls.amalaki,
            part_used="Fruit pericarp",
            quantity_or_ratio="1 part",
            role=FormulationIngredient.RoleChoices.PRIMARY,
        )

        cls.diabetes_alert = SafetyAlert.objects.create(
            title="Sugar base caution in Diabetes",
            condition=SafetyAlert.ConditionChoices.DIABETES,
            severity=SafetyAlert.SeverityChoices.CAUTION,
            message="Contains Sharkara; monitor blood glucose.",
            hinglish_title="Cheeni wali dava se savdhani",
            hinglish_message="Isme Sharkara hai; blood sugar par nazar rakhein.",
        )
        cls.diabetes_alert.formulations.add(cls.avipattikar)

        cls.htn_alert = SafetyAlert.objects.create(
            title="Licorice contraindication in Hypertension",
            condition=SafetyAlert.ConditionChoices.HYPERTENSION,
            severity=SafetyAlert.SeverityChoices.CONTRAINDICATED,
            message="Avoid prolonged licorice in high blood pressure.",
            hinglish_title="High blood pressure mein Yashtimadhu se bachein",
            hinglish_message="Yashtimadhu blood pressure badha sakta hai; ise lambe samay tak na lein.",
        )
        cls.htn_alert.herbs.add(cls.yashtimadhu)

    def setUp(self):
        patcher = patch(
            "apps.recommender.views.generate_recommendations",
            return_value=GeminiRecommendationResult(
                recommendations=None,
                fallback_reason="missing_api_key",
                model_name="gemini-3.5-flash-lite",
            ),
        )
        self.mock_generate_recommendations = patcher.start()
        self.addCleanup(patcher.stop)

    def test_response_language_choices_come_from_translation_dictionary(self):
        with patch.dict(TRANSLATIONS, {"fr": {"language_name": "Français"}}):
            form = SymptomIntakeForm()

        self.assertEqual(
            list(form.fields["response_language"].choices),
            [
                ("en", "English"),
                ("hi", "Hindi (Devanagari)"),
                ("hinglish", "Hinglish"),
                ("fr", "Français"),
            ],
        )
        self.assertEqual(set(TRANSLATIONS["en"]), set(TRANSLATIONS["hinglish"]))
        self.assertEqual(set(TRANSLATIONS["en"]), set(TRANSLATIONS["hi"]))

    def test_intake_form_strips_text_and_validates_age_consent_and_lengths(self):
        valid_form = SymptomIntakeForm(
            data=valid_intake_data(
                patient_name="  Patient Name  ",
                symptoms="  headache  ",
                current_medicines="  medicine A  ",
                conditions=["diabetes"],
                conditions_none="on",
            )
        )
        self.assertTrue(valid_form.is_valid(), valid_form.errors)
        self.assertEqual(valid_form.cleaned_data["patient_name"], "Patient Name")
        self.assertEqual(valid_form.cleaned_data["symptoms"], "headache")
        self.assertEqual(valid_form.cleaned_data["current_medicines"], "medicine A")
        self.assertEqual(valid_form.cleaned_data["conditions"], [])
        self.assertTrue(valid_form.cleaned_data["conditions_none"])

        invalid_form = SymptomIntakeForm(
            data={"age": "121", "symptoms": "headache", "consent_given": ""}
        )
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("age", invalid_form.errors)
        self.assertIn("consent_given", invalid_form.errors)

        long_text_form = SymptomIntakeForm(
            data=valid_intake_data(
                symptoms="x" * 1001,
                patient_name="x" * 81,
                current_medicines="x" * 301,
                other_conditions="x" * 301,
                allergy_details="x" * 301,
            )
        )
        self.assertFalse(long_text_form.is_valid())
        self.assertIn("symptoms", long_text_form.errors)
        self.assertIn("patient_name", long_text_form.errors)
        self.assertIn("current_medicines", long_text_form.errors)
        self.assertIn("other_conditions", long_text_form.errors)
        self.assertIn("allergy_details", long_text_form.errors)

    @patch("apps.recommender.views.extract_symptoms")
    def test_assessment_saves_all_intake_fields_without_sending_patient_name(
        self,
        mock_extract,
    ):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
        )
        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                patient_name="Private Patient Name",
                for_whom="family_member",
                age="0",
                gender="prefer_not_to_say",
                symptoms="  private symptom text  ",
                duration="3_7_days",
                severity="severe",
                conditions=["diabetes", "allergy"],
                other_conditions="asthma",
                current_medicines="medicine A",
                allergy_details="pollen",
                diet="vegetarian",
                sleep="less",
                water_intake="low",
                activity="medium",
                stress="high",
                response_language="hinglish",
            ),
        )

        self.assertEqual(response.status_code, 200)
        report = RecommendationReport.objects.get(
            raw_symptom_text="private symptom text"
        )
        self.assertEqual(report.patient_name, "Private Patient Name")
        self.assertEqual(report.for_whom, "family_member")
        self.assertEqual(report.age, 0)
        self.assertEqual(report.gender, "prefer_not_to_say")
        self.assertEqual(report.duration, "3_7_days")
        self.assertEqual(report.severity, "severe")
        self.assertEqual(report.conditions, ["diabetes", "allergy"])
        self.assertEqual(report.other_conditions, "asthma")
        self.assertEqual(report.current_medicines, "medicine A")
        self.assertEqual(report.allergy_details, "pollen")
        self.assertEqual(report.diet, "vegetarian")
        self.assertEqual(report.sleep, "less")
        self.assertEqual(report.water_intake, "low")
        self.assertEqual(report.activity, "medium")
        self.assertEqual(report.stress, "high")
        self.assertTrue(report.consent_given)
        self.assertEqual(report.response_language, "hinglish")

        gemini_call = self.mock_generate_recommendations.call_args
        self.assertNotIn("Private Patient Name", repr(gemini_call))
        self.assertEqual(gemini_call.kwargs["duration"], "3_7_days")
        self.assertEqual(gemini_call.kwargs["severity"], "severe")
        self.assertEqual(gemini_call.kwargs["current_medicines"], "medicine A")
        self.assertEqual(gemini_call.kwargs["allergy_details"], "pollen")

    def test_home_page_renders_form_htmx_and_disclaimer(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)

        content = response.content.decode("utf-8")
        self.assertIn("htmx.org", content)
        self.assertIn('hx-post="/recommend/results/"', content)
        self.assertIn('hx-target="#results-container"', content)
        self.assertIn('name="symptoms"', content)
        self.assertIn('name="age"', content)
        self.assertIn('name="gender"', content)
        self.assertIn('name="response_language"', content)
        self.assertIn('<option value="en" selected>English</option>', content)
        for condition in ("diabetes", "hypertension", "pregnancy", "kidney_issue", "allergy"):
            self.assertIn(f'value="{condition}"', content)
        self.assertIn("Medical Disclaimer:", content)
        self.assertIn("not provide medical diagnosis or replace consultation", content)
        self.assertIn("Gemini is preparing suggestions", content)

    @patch("apps.recommender.views.extract_symptoms")
    def test_selected_hindi_language_is_prompted_and_remembered(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity],
            matched_names=["Hyperacidity"],
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                symptoms="acid reflux",
                response_language="hi",
                conditions=["diabetes"],
            ),
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session["response_language"], "hi")
        self.assertEqual(
            self.mock_generate_recommendations.call_args.kwargs["response_language"],
            "hi",
        )
        content = response.content.decode("utf-8")
        self.assertIn("संक्षिप्त उत्तर", content)
        self.assertIn("डॉक्टर से मिलें यदि:", content)
        self.assertIn("डेटाबेस की सुरक्षा सूचना (मूल पाठ):", content)

        home_response = self.client.get(reverse("core:home"))
        home_content = home_response.content.decode("utf-8")
        self.assertIn('<html lang="en">', home_content)
        self.assertIn('<option value="hi" selected>Hindi (Devanagari)</option>', home_content)
        self.assertIn("Educational &amp; Medical Disclaimer", home_content)

    @override_settings(DEBUG=False)
    @patch("apps.recommender.views.extract_symptoms")
    def test_selected_hinglish_language_is_rendered_and_remembered(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity],
            matched_names=["Hyperacidity"],
            used_gemini=True,
            model_name="private-symptom-model",
        )
        self.mock_generate_recommendations.return_value = GeminiRecommendationResult(
            recommendations={
                "summary": "Aapko acidity ho rahi hai.",
                "herbs": [],
                "formulations": [
                    {
                        "name_sanskrit": "Avipattikar Churna",
                        "name_english": "Avipattikar Powder",
                        "why": "Yeh pet ki jalan mein madad kar sakta hai.",
                    }
                ],
                "general_advice": "Paani piyen aur aaram karein.",
                "see_doctor_if": "Takleef badhe ya theek na ho to doctor se milen.",
            },
            model_name="private-recommendation-model",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                symptoms="acidity",
                response_language="hinglish",
                conditions=["diabetes"],
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session["response_language"], "hinglish")
        self.assertEqual(
            self.mock_generate_recommendations.call_args.kwargs["response_language"],
            "hinglish",
        )
        content = response.content.decode("utf-8")
        self.assertIn('<html lang="en">', content)
        self.assertIn('lang="hinglish"', content)
        self.assertIn("Chhota Jawab", content)
        self.assertIn("Top sujhav", content)
        self.assertIn("Doctor ko kab dikhayein:", content)
        self.assertIn("Isme Sharkara hai; blood sugar par nazar rakhein.", content)
        self.assertIn("Zaroori suchna", content)
        self.assertIn("AI se bana, verify nahi kiya gaya", content)
        self.assertNotIn("Sujhav model", content)
        self.assertNotIn("Lakshan model", content)
        self.assertNotIn("private-recommendation-model", content)
        self.assertNotIn("private-symptom-model", content)

        home_response = self.client.get(reverse("core:home"))
        home_content = home_response.content.decode("utf-8")
        self.assertIn('<option value="hinglish" selected>Hinglish</option>', home_content)
        self.assertIn(
            "Medical Disclaimer: AyuMatch is an educational decision-support tool",
            home_content,
        )

    @patch("apps.recommender.views.extract_symptoms")
    def test_ai_results_render_with_missing_null_and_unmatched_recommendations(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity],
            matched_names=["Hyperacidity"],
        )
        self.mock_generate_recommendations.return_value = GeminiRecommendationResult(
            recommendations={
                "summary": "Safe summary despite incomplete recommendation data.",
                "herbs": [
                    None,
                    {
                        "name_english": "Unknown herb",
                        "name_sanskrit": None,
                        "why": None,
                        "cautions": None,
                        "reference": None,
                    },
                    {"name_sanskrit": "Unmatched Sanskrit name"},
                ],
                "formulations": [None, {}],
            },
            model_name="gemini-test",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="acid reflux"),
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Safe summary despite incomplete recommendation data.", content)
        self.assertIn("Unknown herb", content)
        self.assertIn("Name not provided", content)
        self.assertIn("Your step-by-step plan", content)
        self.assertIn("Rest and ease discomfort", content)

    @patch("apps.recommender.views.extract_symptoms")
    def test_action_plan_renders_in_order_and_is_saved(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity],
            matched_names=["Hyperacidity"],
        )
        plan = {
            "steps": [
                {"title": "Rest now", "details": "Use a comfortable posture."},
                {"title": "Choose light food", "details": "Drink water."},
                {"title": "Avoid triggers", "details": "Skip foods that worsen symptoms."},
                {"title": "Keep moving gently", "details": "Stretch if comfortable."},
                {"title": "Ask before using remedies", "details": "Ask your vaidya about form and amount."},
                {"title": "Watch for change", "details": "Notice how symptoms change."},
            ],
            "improve_in": "Speak with a clinician if there is no improvement.",
            "red_flags": ["Trouble breathing", "Chest pain", "Fainting"],
        }
        self.mock_generate_recommendations.return_value = GeminiRecommendationResult(
            recommendations={
                "summary": "A short summary.",
                "herbs": [],
                "formulations": [],
                "action_plan": plan,
            },
            model_name="gemini-test",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="acid reflux"),
        )
        content = response.content.decode("utf-8")
        ordered_titles = [
            "Rest now",
            "Choose light food",
            "Avoid triggers",
            "Keep moving gently",
            "Ask before using remedies",
            "Watch for change",
        ]
        title_positions = [content.index(title) for title in ordered_titles]
        report = RecommendationReport.objects.get(raw_symptom_text="acid reflux")

        self.assertEqual(title_positions, sorted(title_positions))
        self.assertLess(content.index("Trouble breathing"), content.index("Supporting Ayurvedic remedies"))
        self.assertEqual(report.action_plan["steps"], plan["steps"])
        self.assertEqual(report.action_plan["red_flags"], plan["red_flags"])

    @patch("apps.recommender.views.extract_symptoms")
    def test_database_fallback_saves_and_renders_hinglish_plan_without_devanagari(
        self,
        mock_extract,
    ):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="sir dard", response_language="hinglish"),
        )
        report = RecommendationReport.objects.get(raw_symptom_text="sir dard")
        content = response.content.decode("utf-8")
        result_start = content.index('<article class="results-card"')
        result_end = content.index("</article>", result_start)
        result_content = content[result_start:result_end]

        self.assertIn("Aapka step-by-step plan", result_content)
        self.assertIn("Aaram karein aur takleef kam karein", result_content)
        self.assertIn("matra vaidya se poochhein", result_content)
        self.assertRegex(result_content, r"Doctor ko kab dikhayein:")
        self.assertNotRegex(result_content, r"[\u0900-\u097f]")
        self.assertEqual(len(report.action_plan["steps"]), 6)
        self.assertEqual(len(report.action_plan["red_flags"]), 5)

    @patch("apps.recommender.views.extract_symptoms")
    def test_hindi_ai_results_render_with_empty_recommendation_lists(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity],
            matched_names=["Hyperacidity"],
        )
        self.mock_generate_recommendations.return_value = GeminiRecommendationResult(
            recommendations={
                "summary": "आपकी जानकारी के आधार पर यह एक सरल सुझाव है।",
                "herbs": [],
                "formulations": [],
            },
            model_name="gemini-test",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                symptoms="bukhar aur sir dard",
                response_language="hi",
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "आपकी जानकारी के आधार पर यह एक सरल सुझाव है।",
            response.content.decode("utf-8"),
        )

    @patch("apps.recommender.views.extract_symptoms")
    def test_logged_in_assessment_report_is_linked_to_user_and_language(self, mock_extract):
        user = get_user_model().objects.create_user(
            username="saved-report-user",
            password="Strong-Unique-Passphrase-742!",
        )
        self.client.force_login(user)
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                symptoms="bukhar aur sir dard",
                response_language="hinglish",
            ),
        )

        self.assertEqual(response.status_code, 200)
        report = RecommendationReport.objects.get(raw_symptom_text="bukhar aur sir dard")
        self.assertEqual(report.user, user)
        self.assertEqual(report.response_language, "hinglish")

    @override_settings(DEBUG=True)
    @patch("apps.recommender.views.extract_symptoms")
    def test_results_endpoint_htmx_post_returns_recommendations_properties_and_alerts(self, mock_extract):
        self.mock_generate_recommendations.return_value = GeminiRecommendationResult(
            recommendations=None,
            fallback_reason="servers_busy",
            model_name="gemini-3.1-flash-lite",
        )
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity, self.cough],
            matched_names=["Hyperacidity", "Cough"],
            used_gemini=True,
            model_name="gemini-3.5-flash-lite",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                symptoms="acid reflux and cough",
                age="42",
                gender="female",
                conditions=["diabetes", "hypertension"],
            ),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertNotIn("<html", content)
        self.assertIn("Symptom Match: Gemini AI", content)
        self.assertIn("Hyperacidity", content)
        self.assertIn("Avipattikar Churna", content)
        self.assertIn("Amalaki", content)
        self.assertIn("Yashtimadhu", content)
        self.assertIn("Sugar base caution in Diabetes", content)
        self.assertIn("Licorice contraindication in Hypertension", content)
        self.assertIn("Unverified (Pending Text Check)", content)
        self.assertNotIn("Typical Classical Dosage", content)
        self.assertNotIn("3-6 g churna", content)
        self.assertNotIn("Anupana (Vehicle)", content)
        self.assertNotIn("Lukewarm water", content)
        self.assertIn("AI suggestions are unavailable; showing database matches.", content)
        self.assertNotIn("Google servers busy, please retry in a minute", content)
        self.assertIn(
            "Symptom model: gemini-3.5-flash-lite",
            content,
        )
        self.assertNotIn("— model: gemini-3.5-flash-lite", content)
        self.assertNotIn("— model: gemini-3.1-flash-lite", content)

        # Verify RecommendationReport snapshot was persisted.
        report = RecommendationReport.objects.first()
        self.assertIsNotNone(report)
        self.assertIsNone(report.user)
        self.assertTrue(report.used_gemini)
        self.assertIn(self.avipattikar, report.recommended_formulations.all())
        self.assertIn(self.amalaki, report.recommended_herbs.all())

    @override_settings(DEBUG=True)
    @patch("apps.recommender.views.extract_symptoms")
    def test_ai_recommendations_render_verified_database_properties_and_are_saved(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity],
            matched_names=["Hyperacidity"],
            used_gemini=True,
            model_name="gemini-3.5-flash-lite",
        )
        self.mock_generate_recommendations.return_value = GeminiRecommendationResult(
            recommendations={
                "summary": "A classical-text-informed overview.",
                "herbs": [
                    {
                        "name_sanskrit": "aMLA",
                        "name_english": "Unknown common name",
                        "rasa": "AI rasa",
                        "guna": "AI guna",
                        "virya": "AI virya",
                        "vipaka": "AI vipaka",
                        "why": "A sample explanation.",
                        "reference": "reference not sure",
                        "cautions": "Check for individual allergies.",
                    }
                ],
                "formulations": [
                    {
                        "name_sanskrit": "AVIPATTIKAR CHURNA",
                        "name_english": "Avipattikar Powder",
                        "rasa": "AI formulation rasa",
                        "guna": "AI formulation guna",
                        "virya": "AI formulation virya",
                        "vipaka": "AI formulation vipaka",
                        "why": "A formulation explanation.",
                        "reference": "reference not sure",
                        "cautions": "Review with a practitioner.",
                    }
                ],
                "general_advice": "Seek personalized guidance.",
                "see_doctor_if": "Symptoms become severe.",
            },
            fallback_reason="",
            model_name="gemini-3.1-flash-lite",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="acidity", conditions=["diabetes"]),
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertNotIn("<html", content)
        self.assertIn("AI-generated, not verified", content)
        self.assertEqual(content.count("AI-generated, not verified"), 1)
        self.assertIn("Short Answer", content)
        self.assertIn("Top suggestions", content)
        self.assertIn(
            "Recommendation model: gemini-3.1-flash-lite",
            content,
        )
        self.assertIn(
            "Symptom model: gemini-3.5-flash-lite",
            content,
        )
        self.assertIn("Reported:", content)
        self.assertIn("<summary>More details</summary>", content)
        self.assertNotIn("<details open", content)
        self.assertIn("Amalaki", content)
        self.assertIn("Indian Gooseberry", content)
        self.assertIn("Amalaki (Indian Gooseberry)", content)
        self.assertNotIn("Emblica officinalis", content)
        self.assertIn("Madhura", content)
        self.assertNotIn("AI rasa", content)
        self.assertIn("A sample explanation.", content)
        self.assertIn("Check for individual allergies.", content)
        self.assertIn("Contains Sharkara; monitor blood glucose.", content)
        self.assertIn("A formulation explanation.", content)
        self.assertIn("See a doctor if:", content)
        self.assertIn("Use caution if", content)
        self.assertIn("Diabetes:", content)
        self.assertIn("Your step-by-step plan", content)

        report = RecommendationReport.objects.first()
        self.assertIsNotNone(report)
        self.assertTrue(report.used_gemini)
        self.assertEqual(report.ai_recommendations["herbs"][0]["name_sanskrit"], "aMLA")
        self.assertIn(self.amalaki, report.recommended_herbs.all())

    @patch("apps.recommender.views.extract_symptoms")
    def test_contraindicated_herb_is_sorted_after_safe_herb(self, mock_extract):
        extraction = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity, self.cough],
            matched_names=["Hyperacidity", "Cough"],
            used_gemini=False,
        )
        bundle = build_recommendations(
            raw_symptom_text="acidity and cough",
            extraction=extraction,
            conditions=["hypertension"],
            save_report=False,
        )
        herb_names = [rec.item.name_sanskrit for rec in bundle.herbs]
        # Even though Yashtimadhu matches 2 symptoms vs Amalaki's 1,
        # Yashtimadhu is contraindicated for hypertension so Amalaki comes first.
        self.assertEqual(herb_names, ["Amalaki", "Yashtimadhu"])
        self.assertTrue(bundle.has_contraindications)
        self.assertTrue(bundle.herbs[1].is_contraindicated)

    def test_alert_age_and_gender_filters(self):
        pediatric_alert = SafetyAlert(
            title="Pediatric caution",
            condition=SafetyAlert.ConditionChoices.ALLERGY,
            severity=SafetyAlert.SeverityChoices.CAUTION,
            min_age=12,
            gender_restriction="female",
            message="Avoid under age 12.",
        )
        self.assertTrue(
            alert_applies_to_patient(
                pediatric_alert,
                conditions={"allergy"},
                age=8,
                gender="female",
            )
        )
        self.assertFalse(
            alert_applies_to_patient(
                pediatric_alert,
                conditions={"allergy"},
                age=25,
                gender="female",
            )
        )
        self.assertFalse(
            alert_applies_to_patient(
                pediatric_alert,
                conditions={"allergy"},
                age=8,
                gender="male",
            )
        )

    @override_settings(DEBUG=False)
    @patch("apps.recommender.views.extract_symptoms")
    def test_results_endpoint_non_htmx_post_renders_full_page_with_fallback_badge(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.cough],
            matched_names=["Cough"],
            used_gemini=False,
            fallback_reason="missing_api_key",
            model_name="must-not-be-shown",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(
                symptoms="dry cough",
                age="42",
                gender="",
            ),
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("<html", content)
        self.assertIn("Symptom Match: Keyword Fallback", content)
        self.assertIn("Cough", content)
        self.assertIn("Yashtimadhu", content)
        self.assertIn("Not specified", content)
        self.assertIn("None selected", content)
        self.assertNotIn("must-not-be-shown", content)

    @patch("apps.recommender.views.extract_symptoms")
    def test_results_endpoint_renders_empty_match_message(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
            used_gemini=True,
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="unrelated text"),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("No matching symptoms were found", content)

    def test_results_endpoint_handles_blank_symptoms_gracefully(self):
        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="   "),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Please check your input", response.content.decode("utf-8"))

        hinglish_response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="   ", response_language="hinglish"),
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(hinglish_response.status_code, 200)
        self.assertIn(
            "This field is required.",
            hinglish_response.content.decode("utf-8"),
        )

    def test_results_endpoint_get_redirects_home(self):
        response = self.client.get(reverse("recommender:results"))
        self.assertRedirects(response, reverse("core:home"))


class AnalyticsDashboardTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.staff = user_model.objects.create_user(
            username="analytics-staff",
            password="Strong-Unique-Passphrase-742!",
            is_staff=True,
        )
        self.member = user_model.objects.create_user(
            username="analytics-member",
            password="Strong-Unique-Passphrase-742!",
        )
        self.fever = Symptom.objects.create(name="Fever", sanskrit_name="Jwara")
        self.cough = Symptom.objects.create(name="Cough", sanskrit_name="Kasa")
        self.licorice = Herb.objects.create(
            name_english="Licorice",
            name_sanskrit="Yashtimadhu",
        )
        self.triphala = Formulation.objects.create(
            name_english="Triphala Powder",
            name_sanskrit="Triphala Churna",
        )

    def test_non_staff_user_gets_forbidden_for_dashboard_and_details(self):
        report = RecommendationReport.objects.create(
            raw_symptom_text="private fever symptoms",
        )
        self.client.force_login(self.member)

        dashboard = self.client.get(reverse("recommender:analytics_dashboard"))
        detail = self.client.get(
            reverse("recommender:analytics_report_detail", args=[report.pk])
        )

        self.assertEqual(dashboard.status_code, 403)
        self.assertEqual(detail.status_code, 403)

    def test_dashboard_summarizes_counts_and_orders_top_searched_symptoms(self):
        registered_gemini_report = RecommendationReport.objects.create(
            user=self.member,
            raw_symptom_text="fever and headache",
            response_language="en",
            age=17,
            gender=RecommendationReport.GenderChoices.FEMALE,
            conditions=["diabetes"],
            patient_name="<b>Dashboard Patient</b>",
            for_whom="myself",
            duration="3_7_days",
            severity="severe",
            other_conditions="asthma",
            current_medicines="medicine B",
            allergy_details="pollen",
            diet="vegetarian",
            sleep="less",
            water_intake="low",
            activity="medium",
            stress="high",
            consent_given=True,
            used_gemini=True,
        )
        guest_fallback_report = RecommendationReport.objects.create(
            raw_symptom_text="fever since yesterday",
            response_language="hi",
            age=31,
            gender=RecommendationReport.GenderChoices.MALE,
            used_gemini=False,
        )
        guest_fallback_report.created_at = timezone.now() - timedelta(days=1)
        guest_fallback_report.save(update_fields=["created_at"])
        second_guest_report = RecommendationReport.objects.create(
            raw_symptom_text="persistent cough",
            response_language="hinglish",
            age=52,
            used_gemini=False,
        )

        registered_gemini_report.matched_symptoms.add(self.fever)
        guest_fallback_report.matched_symptoms.add(self.fever)
        second_guest_report.matched_symptoms.add(self.cough)
        registered_gemini_report.recommended_herbs.add(self.licorice)
        guest_fallback_report.recommended_herbs.add(self.licorice)
        second_guest_report.recommended_formulations.add(self.triphala)
        self.client.force_login(self.staff)

        response = self.client.get(reverse("recommender:analytics_dashboard"))

        self.assertEqual(response.status_code, 200)
        summary = response.context["summary"]
        self.assertEqual(summary["total_users"], 2)
        self.assertEqual(summary["total_assessments"], 3)
        self.assertEqual(summary["today_assessments"], 2)
        self.assertEqual(summary["gemini_assessments"], 1)
        self.assertEqual(summary["fallback_assessments"], 2)
        self.assertEqual(summary["guest_assessments"], 2)
        self.assertEqual(summary["registered_assessments"], 1)
        self.assertEqual(
            response.context["top_symptoms"][0],
            {"label": "Fever", "count": 2, "bar_width": 100},
        )
        self.assertEqual(
            response.context["top_herbs"][0]["label"],
            "Yashtimadhu (Licorice)",
        )
        self.assertEqual(response.context["top_herbs"][0]["count"], 2)
        self.assertEqual(
            response.context["top_formulations"][0]["label"],
            "Triphala Churna (Triphala Powder)",
        )
        self.assertEqual(len(response.context["daily_rows"]), 7)
        self.assertContains(response, "Recommender analytics")
        self.assertContains(response, "fever and headache")
        self.assertContains(response, "&lt;b&gt;Dashboard Patient&lt;/b&gt;")
        self.assertNotContains(response, "<b>Dashboard Patient</b>")
        self.assertContains(response, "3-7 days")
        self.assertContains(response, "Severe")
        self.assertContains(response, "medicine B")
        self.assertContains(response, "Vegetarian")
        self.assertContains(response, "Guest")

        detail = self.client.get(
            reverse(
                "recommender:analytics_report_detail",
                args=[registered_gemini_report.pk],
            )
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "fever and headache")
        self.assertContains(detail, "&lt;b&gt;Dashboard Patient&lt;/b&gt;")
        self.assertContains(detail, "pollen")
        self.assertContains(detail, "Consent given")
        self.assertContains(detail, "Recommendation data")

    def test_admin_export_action_returns_csv_and_neutralizes_formulas(self):
        admin_user = get_user_model().objects.create_superuser(
            username="analytics-admin",
            email="admin@example.com",
            password="Strong-Unique-Passphrase-742!",
        )
        report = RecommendationReport.objects.create(
            raw_symptom_text="=HYPERLINK(\"https://example.invalid\")",
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            reverse("admin:recommender_recommendationreport_changelist"),
            {
                "action": "export_selected_reports",
                "_selected_action": [str(report.pk)],
                "index": "0",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("text/csv"))
        self.assertIn(b"'=HYPERLINK", response.content)
        self.assertIn(b"patient_name", response.content)
        self.assertIn(b"current_medicines", response.content)
        self.assertIn(b"severity", response.content)


class GeminiRecommendationServiceTests(TestCase):
    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="models/models/gemini-3.5-flash-lite",
    )
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_generate_recommendations_parses_fenced_json_and_sends_patient_context(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(
            text='```json\n{"summary":"Summary","herbs":[{"name_sanskrit":"Tulsi"}]}\n```'
        )

        with self.assertLogs(
            "apps.core.services.gemini_client",
            level="INFO",
        ) as logs:
            result = generate_recommendations(
                "khansi aur gala kharab",
                age=30,
                gender="female",
                conditions=["pregnancy"],
                duration="more_than_1_month",
                severity="severe",
                other_conditions="asthma",
                current_medicines="medicine A",
                allergy_details="pollen allergy",
                diet="vegetarian",
                sleep="less",
                water_intake="low",
                activity="medium",
                stress="high",
            )

        self.assertTrue(result.used_gemini)
        self.assertEqual(result.recommendations["summary"], "Summary")
        self.assertEqual(result.recommendations["herbs"][0]["name_sanskrit"], "Tulsi")
        self.assertEqual(result.recommendations["herbs"][0]["reference"], "reference not sure")
        self.assertEqual(result.recommendations["formulations"], [])
        mock_client.assert_called_once()
        call = mock_client.return_value.models.generate_content.call_args
        self.assertIn("khansi aur gala kharab", call.kwargs["contents"])
        self.assertIn("pregnancy", call.kwargs["contents"])
        for context_value in (
            "more_than_1_month",
            "severe",
            "asthma",
            "medicine A",
            "pollen allergy",
            "vegetarian",
            "less",
            "low",
            "medium",
            "high",
        ):
            self.assertIn(context_value, call.kwargs["contents"])
        self.assertEqual(call.kwargs["model"], "gemini-3.5-flash-lite")
        self.assertEqual(result.model_name, "gemini-3.5-flash-lite")
        self.assertIn("model=gemini-3.5-flash-lite status=200", "\n".join(logs.output))
        self.assertNotIn("test-key", "\n".join(logs.output))
        self.assertEqual(
            mock_client.call_args.kwargs["http_options"].timeout,
            DEFAULT_REQUEST_TIMEOUT_MS,
        )
        self.assertIsInstance(call.kwargs["contents"], str)
        self.assertIsInstance(call.kwargs["config"].system_instruction, str)
        self.assertEqual(call.kwargs["config"].response_mime_type, "application/json")
        self.assertIsNone(call.kwargs["config"].response_schema)
        self.assertIsNone(call.kwargs["config"].temperature)
        system_instruction = call.kwargs["config"].system_instruction.lower()
        self.assertIn("charaka samhita", system_instruction)
        self.assertIn("do not give dosages", system_instruction)
        self.assertIn("pregnancy", system_instruction)
        self.assertIn("blood in stool", system_instruction)
        self.assertIn("simple, easy-to-understand english", system_instruction)
        self.assertIn("action_plan", system_instruction)
        self.assertIn("5 to 7 short steps", system_instruction)
        self.assertIn("possible interactions", system_instruction)
        self.assertIn("doctor se poochhein", system_instruction)
        self.assertIn("more_than_1_month", system_instruction)
        self.assertNotIn("patient_name", call.kwargs["contents"])

    @override_settings(GEMINI_API_KEY="test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_hindi_response_language_is_added_to_prompt_without_changing_json(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(
            text='{"summary":"सारांश","herbs":[],"formulations":[]}'
        )

        result = generate_recommendations(
            "bukhar aur sir dard",
            age=None,
            gender="",
            conditions=[],
            response_language="hi",
        )

        self.assertTrue(result.used_gemini)
        config = mock_client.return_value.models.generate_content.call_args.kwargs["config"]
        system_instruction = config.system_instruction
        self.assertIn("simple, easy Hindi", system_instruction)
        self.assertIn("Devanagari script", system_instruction)
        self.assertIn("summary, why, cautions, general_advice, and see_doctor_if", system_instruction)
        self.assertIn("Keep all JSON keys exactly as specified", system_instruction)
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertIsNone(config.response_schema)

    @override_settings(GEMINI_API_KEY="test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_hinglish_response_language_is_added_to_prompt(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(
            text='{"summary":"Aapko bukhar hai","herbs":[],"formulations":[]}'
        )

        result = generate_recommendations(
            "bukhar aur sir dard",
            age=None,
            gender="",
            conditions=[],
            response_language="hinglish",
        )

        self.assertTrue(result.used_gemini)
        config = mock_client.return_value.models.generate_content.call_args.kwargs["config"]
        system_instruction = config.system_instruction
        self.assertIn("simple Hinglish", system_instruction)
        self.assertIn("easy everyday Hindi written in Roman letters", system_instruction)
        self.assertIn("Address the user directly as 'Aap'", system_instruction)
        self.assertIn("Aapko do din se bukhar aur sir dard hai", system_instruction)
        self.assertIn("Keep all JSON keys exactly as specified", system_instruction)
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertIsNone(config.response_schema)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="hinglish-test-model",
        GEMINI_MODELS="hinglish-test-model",
    )
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_hinglish_devanagari_response_is_stripped(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(
            text='{"summary":"Aapko bukhar hai और dard hai","herbs":[],"formulations":[]}'
        )

        result = generate_recommendations(
            "bukhar aur dard",
            age=30,
            gender="female",
            conditions=["diabetes"],
            response_language="hinglish",
        )

        self.assertTrue(result.used_gemini)
        self.assertNotRegex(str(result.recommendations), r"[\u0900-\u097f]")
        self.assertIn("Aapko bukhar hai", result.recommendations["summary"])
        mock_client.assert_called_once()

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="dosage-test-model",
        GEMINI_MODELS="dosage-test-model",
    )
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_gemini_dosage_response_is_rejected(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(
            text='{"summary":"Summary","herbs":[{"name_sanskrit":"Tulsi","why":"Take 2 g daily"}],"formulations":[]}'
        )

        result = generate_recommendations(
            "cough",
            age=None,
            gender="",
            conditions=[],
        )

        self.assertIsNone(result.recommendations)
        self.assertEqual(result.fallback_reason, "invalid_json")

    @override_settings(GEMINI_API_KEY="")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_missing_api_key_returns_fallback_result_without_calling_gemini(self, mock_client):
        result = generate_recommendations("cough", age=None, gender="", conditions=[])

        self.assertIsNone(result.recommendations)
        self.assertEqual(result.fallback_reason, "missing_api_key")
        self.assertEqual(result.fallback_label, "Gemini API key is not configured")
        self.assertEqual(result.model_name, "gemini-3.5-flash-lite")
        mock_client.assert_not_called()

    @override_settings(GEMINI_API_KEY="test-key", GEMINI_MODEL="")
    @patch.dict("os.environ", {"GEMINI_MODEL": ""})
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_default_model_is_used_when_model_setting_is_empty(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(
            text='{"summary":"Summary"}'
        )

        result = generate_recommendations("cough", age=None, gender="", conditions=[])

        self.assertTrue(result.used_gemini)
        self.assertEqual(
            mock_client.return_value.models.generate_content.call_args.kwargs["model"],
            "gemini-3.5-flash-lite",
        )

    @override_settings(GEMINI_API_KEY="test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_invalid_json_and_timeout_return_fallback_results(self, mock_client):
        mock_client.return_value.models.generate_content.return_value = Mock(text="not json")
        invalid_result = generate_recommendations(
            "cough", age=None, gender="", conditions=[]
        )
        self.assertIsNone(invalid_result.recommendations)
        self.assertEqual(invalid_result.fallback_reason, "invalid_json")
        self.assertEqual(mock_client.return_value.models.generate_content.call_count, 3)

        mock_client.return_value.models.generate_content.side_effect = TimeoutError
        timeout_result = generate_recommendations(
            "cough", age=None, gender="", conditions=[]
        )
        self.assertIsNone(timeout_result.recommendations)
        self.assertEqual(timeout_result.fallback_reason, "timeout")

    @override_settings(GEMINI_API_KEY="test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    @patch("apps.core.services.gemini_client.time.sleep")
    def test_rate_limit_returns_database_fallback_reason(self, mock_sleep, mock_client):
        mock_client.return_value.models.generate_content.side_effect = genai_errors.APIError(
            429,
            {"error": {"message": "quota exceeded"}},
        )

        result = generate_recommendations("cough", age=None, gender="", conditions=[])

        self.assertIsNone(result.recommendations)
        self.assertEqual(result.fallback_reason, "rate_limit")
        self.assertEqual(
            result.fallback_label,
            "Google rate limit reached, please retry in a minute",
        )
        self.assertEqual(mock_client.return_value.models.generate_content.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 1)

    @override_settings(GEMINI_API_KEY="fake-test-key")
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_api_error_log_includes_type_and_message_but_redacts_api_key(self, mock_client):
        mock_client.return_value.models.generate_content.side_effect = genai_errors.APIError(
            401,
            {"error": {"message": "API key not valid: fake-test-key"}},
        )

        with self.assertLogs("apps.core.services.gemini_client", level="WARNING") as logs:
            result = generate_recommendations("cough", age=None, gender="", conditions=[])

        self.assertEqual(result.fallback_reason, "invalid_api_key")
        output = "\n".join(logs.output)
        self.assertIn("model=gemini-3.5-flash-lite status=401", output)
        self.assertNotIn("fake-test-key", output)

    @override_settings(
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="first-model",
        GEMINI_MODELS="first-model,second-model",
    )
    @patch("apps.core.services.gemini_client.genai.Client")
    def test_bad_request_moves_to_next_model_without_retry(self, mock_client):
        mock_client.return_value.models.generate_content.side_effect = [
            genai_errors.APIError(400, {"error": {"message": "invalid request"}}),
            Mock(text='{"summary":"Second model response"}'),
        ]

        result = generate_recommendations(
            "cough", age=None, gender="", conditions=[]
        )

        self.assertTrue(result.used_gemini)
        self.assertEqual(result.model_name, "second-model")
        self.assertEqual(
            [
                call.kwargs["model"]
                for call in mock_client.return_value.models.generate_content.call_args_list
            ],
            ["first-model", "second-model"],
        )


class RecommendationPdfExportTests(TestCase):
    def create_report(self, **kwargs):
        return RecommendationReport.objects.create(
            raw_symptom_text="headache and fever",
            **kwargs,
        )

    def test_top_suggestions_pair_sanskrit_and_common_name_without_botanical_name(self):
        suggestions = build_top_suggestions(
            {
                "herbs": [
                    {
                        "name_sanskrit": "Ashwagandha",
                        "name_english": "Indian Ginseng",
                        "botanical_name": "Withania somnifera",
                    }
                ],
                "formulations": [],
            }
        )

        self.assertEqual(suggestions, [{"name": "Ashwagandha (Indian Ginseng)"}])

    def test_guest_can_download_only_latest_report_in_the_session(self):
        older_report = self.create_report()
        latest_report = self.create_report(
            ai_recommendations={
                "summary": "Saved summary",
                "herbs": [],
                "formulations": [],
            }
        )
        session = self.client.session
        session["guest_latest_report_id"] = str(latest_report.id)
        session.save()
        self.assertEqual(
            self.client.session["guest_latest_report_id"],
            str(latest_report.id),
        )
        self.assertIsNone(latest_report.user)

        latest_response = self.client.get(
            reverse("recommender:download_report_pdf", args=[latest_report.id])
        )
        older_response = self.client.get(
            reverse("recommender:download_report_pdf", args=[older_report.id])
        )

        self.assertEqual(latest_response.status_code, 200)
        self.assertEqual(latest_response["Content-Type"], "application/pdf")
        self.assertTrue(latest_response.content.startswith(b"%PDF-"))
        self.assertIn(b"/FontFile2", latest_response.content)
        self.assertEqual(older_response.status_code, 404)

    def test_logged_in_user_can_download_only_their_own_report(self):
        owner = get_user_model().objects.create_user(
            username="pdf-owner",
            password="Strong-Unique-Passphrase-742!",
        )
        other_user = get_user_model().objects.create_user(
            username="pdf-other",
            password="Strong-Unique-Passphrase-742!",
        )
        own_report = self.create_report(user=owner)
        other_report = self.create_report(user=other_user)
        self.client.force_login(owner)

        own_response = self.client.get(
            reverse("recommender:download_report_pdf", args=[own_report.id])
        )
        other_response = self.client.get(
            reverse("recommender:download_report_pdf", args=[other_report.id])
        )

        self.assertEqual(own_response.status_code, 200)
        self.assertEqual(other_response.status_code, 404)

    def test_pdf_story_uses_saved_hindi_recommendations_and_unverified_references(self):
        properties = Property.objects.create(
            rasa="Tikta",
            guna="Laghu",
            virya=Property.ViryaChoices.USHNA,
            vipaka=Property.VipakaChoices.KATU,
        )
        herb = Herb.objects.create(
            name_english="Holy Basil",
            name_sanskrit="Tulsi",
            properties=properties,
        )
        reference = Reference.objects.create(
            text_name=Reference.ClassicalTextChoices.BHAVAPRAKASHA_NIGHANTU,
            section="Haritakyadi Varga",
            verified=False,
        )
        herb.references.add(reference)
        report = self.create_report(
            response_language="hi",
            age=32,
            gender="female",
            conditions=["diabetes"],
            action_plan={
                "steps": [
                    {"title": "आराम करें", "details": "आज आराम करें।"},
                    {"title": "हल्का भोजन चुनें", "details": "सादा भोजन करें।"},
                    {"title": "बचें", "details": "लक्षण बढ़ाने वाली चीज़ों से बचें।"},
                    {"title": "हल्की गतिविधि करें", "details": "धीरे चलें।"},
                    {"title": "पहले पूछें", "details": "मात्रा वैद्य से पूछें।"},
                    {"title": "बदलाव देखें", "details": "लक्षणों पर नज़र रखें।"},
                ],
                "improve_in": "दो दिन में सुधार न हो तो चिकित्सक से बात करें।",
                "red_flags": [
                    "साँस लेने में परेशानी हो।",
                    "सीने में दर्द हो।",
                    "उल्टी में खून दिखे।",
                ],
            },
            ai_recommendations={
                "summary": "आपकी जानकारी के आधार पर संक्षिप्त सारांश।",
                "herbs": [
                    {
                        "name_sanskrit": "Tulsi",
                        "name_english": "Holy Basil",
                        "why": "यह मदद कर सकता है।",
                        "cautions": "चिकित्सक से सलाह लें।",
                    }
                ],
                "formulations": [],
                "general_advice": "आराम करें और पानी पिएँ।",
                "see_doctor_if": "लक्षण बढ़ें तो डॉक्टर से मिलें।",
            },
        )
        report.recommended_herbs.add(herb)

        story = _build_story(report, get_labels("hi"))
        story_text = "\n".join(
            flowable.getPlainText()
            for flowable in story
            if hasattr(flowable, "getPlainText")
        )
        pdf_content = create_recommendation_pdf(report)

        self.assertIn("आपकी जानकारी के आधार पर संक्षिप्त सारांश।", story_text)
        self.assertIn("यह मदद कर सकता है।", story_text)
        self.assertIn("Tikta", story_text)
        self.assertIn("Haritakyadi Varga", story_text)
        self.assertIn("असत्यापित", story_text)
        self.assertIn("आराम करें", story_text)
        self.assertIn("दो दिन में सुधार न हो", story_text)
        self.assertIn("सीने में दर्द हो", story_text)
        self.assertIn("आराम करें और पानी पिएँ।", story_text)
        self.assertIn("लक्षण बढ़ें तो डॉक्टर से मिलें।", story_text)
        self.assertIn(b"/FontFile2", pdf_content)
        self.assertIn(b"/ToUnicode", pdf_content)

    @patch("apps.recommender.views.generate_recommendations")
    @patch("apps.recommender.views.extract_symptoms")
    def test_new_guest_result_sets_session_and_displays_download_button(
        self,
        mock_extract,
        mock_generate,
    ):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
        )
        mock_generate.return_value = GeminiRecommendationResult(
            recommendations={
                "summary": "Guest result",
                "herbs": [],
                "formulations": [],
            },
            model_name="test-model",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data=valid_intake_data(symptoms="headache"),
        )
        report = RecommendationReport.objects.get(raw_symptom_text="headache")

        self.assertContains(response, "Download PDF")
        self.assertEqual(
            self.client.session["guest_latest_report_id"],
            str(report.id),
        )
        self.assertEqual(
            self.client.get(
                reverse("recommender:download_report_pdf", args=[report.id])
            ).status_code,
            200,
        )
        mock_generate.assert_called_once()
