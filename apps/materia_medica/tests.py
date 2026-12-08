"""Tests for Materia Medica models, admin registrations, and data loader."""

from io import StringIO

from django.contrib import admin
from django.core.management import call_command
from django.test import TestCase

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


class MateriaMedicaModelTests(TestCase):
    def test_models_and_relationships(self):
        symptom = Symptom.objects.create(
            name="Hyperacidity",
            sanskrit_name="Amlapitta",
            category="Gastrointestinal",
        )
        synonym = SymptomSynonym.objects.create(
            symptom=symptom,
            term="  Acid   Reflux ",
            language="en",
        )
        self.assertEqual(synonym.normalized_term, "acid reflux")

        prop = Property.objects.create(
            rasa="Madhura, Tikta",
            guna="Laghu, Snigdha",
            virya=Property.ViryaChoices.SHITA,
            vipaka=Property.VipakaChoices.MADHURA,
            dosha_effect="Pacifies Pitta",
        )
        ref = Reference.objects.create(
            text_name=Reference.ClassicalTextChoices.BHAVAPRAKASHA_NIGHANTU,
            chapter="Haritakyadi Varga",
            verse="12",
        )
        self.assertFalse(ref.verified)

        herb = Herb.objects.create(
            name_english="Indian Gooseberry",
            name_sanskrit="Amalaki",
            botanical_name="Emblica officinalis",
            part_used="Fruit",
            properties=prop,
        )
        herb.indications.add(symptom)
        herb.references.add(ref)

        formulation = Formulation.objects.create(
            name_english="Avipattikar Powder",
            name_sanskrit="Avipattikar Churna",
            formulation_type=Formulation.FormulationTypeChoices.CHURNA,
        )
        formulation.indications.add(symptom)
        FormulationIngredient.objects.create(
            formulation=formulation,
            herb=herb,
            part_used="Fruit",
            quantity_or_ratio="1 part",
            role=FormulationIngredient.RoleChoices.PRIMARY,
        )

        alert = SafetyAlert.objects.create(
            title="Sugar base caution",
            condition=SafetyAlert.ConditionChoices.DIABETES,
            severity=SafetyAlert.SeverityChoices.CAUTION,
            message="Contains Sharkara; monitor blood glucose.",
        )
        alert.formulations.add(formulation)

        self.assertIn(formulation, symptom.formulations.all())
        self.assertIn(herb, formulation.ingredients.all())
        self.assertIn(alert, formulation.safety_alerts.all())

    def test_all_models_registered_in_admin(self):
        expected_models = [
            Symptom,
            SymptomSynonym,
            Property,
            Reference,
            Herb,
            Formulation,
            FormulationIngredient,
            SafetyAlert,
            RecommendationReport,
        ]
        for model in expected_models:
            self.assertIn(model, admin.site._registry)


class LoadDataCommandTests(TestCase):
    def test_load_data_is_idempotent_and_marks_references_unverified(self):
        out_first = StringIO()
        call_command("load_data", stdout=out_first)

        self.assertEqual(Herb.objects.count(), 15)
        self.assertEqual(Formulation.objects.count(), 10)
        self.assertEqual(Symptom.objects.count(), 18)
        self.assertEqual(Reference.objects.count(), 11)
        self.assertEqual(Property.objects.count(), 25)
        self.assertEqual(SafetyAlert.objects.count(), 8)
        self.assertGreater(SymptomSynonym.objects.count(), 0)
        self.assertGreater(FormulationIngredient.objects.count(), 0)

        # Every loaded reference must remain unverified without invented verse numbers.
        self.assertFalse(Reference.objects.filter(verified=True).exists())
        for ref in Reference.objects.all():
            self.assertEqual(ref.chapter, "")
            self.assertEqual(ref.verse, "")

        # Every herb and formulation must have properties, indications, and references.
        for herb in Herb.objects.all():
            self.assertIsNotNone(herb.properties)
            self.assertTrue(herb.indications.exists())
            self.assertTrue(herb.references.exists())

        for formulation in Formulation.objects.all():
            self.assertIsNotNone(formulation.properties)
            self.assertTrue(formulation.indications.exists())
            self.assertTrue(formulation.references.exists())
            self.assertTrue(formulation.ingredients.exists())

        alert_conditions = set(SafetyAlert.objects.values_list("condition", flat=True))
        self.assertTrue({"diabetes", "hypertension", "pregnancy"}.issubset(alert_conditions))

        # Running load_data a second time must not create duplicates.
        counts_before = {
            "symptoms": Symptom.objects.count(),
            "synonyms": SymptomSynonym.objects.count(),
            "references": Reference.objects.count(),
            "properties": Property.objects.count(),
            "herbs": Herb.objects.count(),
            "formulations": Formulation.objects.count(),
            "ingredients": FormulationIngredient.objects.count(),
            "alerts": SafetyAlert.objects.count(),
        }

        out_second = StringIO()
        call_command("load_data", stdout=out_second)

        counts_after = {
            "symptoms": Symptom.objects.count(),
            "synonyms": SymptomSynonym.objects.count(),
            "references": Reference.objects.count(),
            "properties": Property.objects.count(),
            "herbs": Herb.objects.count(),
            "formulations": Formulation.objects.count(),
            "ingredients": FormulationIngredient.objects.count(),
            "alerts": SafetyAlert.objects.count(),
        }
        self.assertEqual(counts_before, counts_after)
        self.assertIn("Herbs:        created=0, updated=15", out_second.getvalue())
        self.assertIn("Formulations: created=0, updated=10", out_second.getvalue())
