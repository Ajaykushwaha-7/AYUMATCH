"""Tests for symptom intake page, HTMX attributes, and placeholder results endpoint."""

from django.test import TestCase
from django.urls import reverse


class SymptomIntakeViewTests(TestCase):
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

    def test_results_endpoint_htmx_post_returns_partial_with_submitted_data(self):
        response = self.client.post(
            reverse("recommender:results"),
            data={
                "symptoms": "acid reflux and disturbed sleep",
                "age": "42",
                "gender": "female",
                "conditions": ["diabetes", "hypertension"],
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertNotIn("<html", content)
        self.assertIn("acid reflux and disturbed sleep", content)
        self.assertIn("42 years", content)
        self.assertIn("Female", content)
        self.assertIn("Diabetes", content)
        self.assertIn("Hypertension", content)

    def test_results_endpoint_non_htmx_post_renders_full_page(self):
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
        self.assertIn("dry cough", content)
        self.assertIn("Not specified", content)
        self.assertIn("None selected", content)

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
