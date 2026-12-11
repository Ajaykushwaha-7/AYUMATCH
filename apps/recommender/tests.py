"""Tests for symptom intake, database recommendations, safety filtering, and HTMX partials."""

from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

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
from apps.recommender.services.recommendation_service import (
    alert_applies_to_patient,
    build_recommendations,
)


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
        )
        cls.diabetes_alert.formulations.add(cls.avipattikar)

        cls.htn_alert = SafetyAlert.objects.create(
            title="Licorice contraindication in Hypertension",
            condition=SafetyAlert.ConditionChoices.HYPERTENSION,
            severity=SafetyAlert.SeverityChoices.CONTRAINDICATED,
            message="Avoid prolonged licorice in high blood pressure.",
        )
        cls.htn_alert.herbs.add(cls.yashtimadhu)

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
        for condition in ("diabetes", "hypertension", "pregnancy", "kidney_issue", "allergy"):
            self.assertIn(f'value="{condition}"', content)
        self.assertIn("Medical Disclaimer:", content)
        self.assertIn("not provide medical diagnosis or replace consultation", content)

    @patch("apps.recommender.views.extract_symptoms")
    def test_results_endpoint_htmx_post_returns_recommendations_properties_and_alerts(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.hyperacidity, self.cough],
            matched_names=["Hyperacidity", "Cough"],
            used_gemini=True,
        )

        response = self.client.post(
            reverse("recommender:results"),
            data={
                "symptoms": "acid reflux and cough",
                "age": "42",
                "gender": "female",
                "conditions": ["diabetes", "hypertension"],
            },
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
        self.assertIn("3-6 g churna", content)

        # Verify RecommendationReport snapshot was persisted.
        report = RecommendationReport.objects.first()
        self.assertIsNotNone(report)
        self.assertTrue(report.used_gemini)
        self.assertIn(self.avipattikar, report.recommended_formulations.all())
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

    @patch("apps.recommender.views.extract_symptoms")
    def test_results_endpoint_non_htmx_post_renders_full_page_with_fallback_badge(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[self.cough],
            matched_names=["Cough"],
            used_gemini=False,
            fallback_reason="missing_api_key",
        )

        response = self.client.post(
            reverse("recommender:results"),
            data={
                "symptoms": "dry cough",
                "age": "",
                "gender": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("<html", content)
        self.assertIn("Symptom Match: Keyword Fallback", content)
        self.assertIn("Cough", content)
        self.assertIn("Yashtimadhu", content)
        self.assertIn("Not specified", content)
        self.assertIn("None selected", content)

    @patch("apps.recommender.views.extract_symptoms")
    def test_results_endpoint_renders_empty_match_message(self, mock_extract):
        mock_extract.return_value = SymptomExtractionResult(
            matched_symptoms=[],
            matched_names=[],
            used_gemini=True,
        )

        response = self.client.post(
            reverse("recommender:results"),
            data={"symptoms": "unrelated text"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("No matching symptoms were found", content)

    def test_results_endpoint_handles_blank_symptoms_gracefully(self):
        response = self.client.post(
            reverse("recommender:results"),
            data={"symptoms": "   "},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Please check your input", response.content.decode("utf-8"))

    def test_results_endpoint_get_redirects_home(self):
        response = self.client.get(reverse("recommender:results"))
        self.assertRedirects(response, reverse("core:home"))
