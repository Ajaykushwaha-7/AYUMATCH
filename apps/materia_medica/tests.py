"""Tests for Materia Medica models, admin registrations, and data loader."""

from io import StringIO

from django.contrib import admin
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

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
from apps.materia_medica.services.search_service import search_materia_medica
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


class MateriaMedicaSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.fever = Symptom.objects.create(
            name="Fever",
            sanskrit_name="Jwara",
            category="Systemic",
            description="Elevated body temperature.",
        )
        SymptomSynonym.objects.create(symptom=cls.fever, term="bukhar", language="hi")
        SymptomSynonym.objects.create(symptom=cls.fever, term="pyrexia", language="en")

        cls.acidity = Symptom.objects.create(
            name="Hyperacidity",
            sanskrit_name="Amlapitta",
            category="Gastrointestinal",
            description="Burning sensation and sour belching.",
        )
        SymptomSynonym.objects.create(symptom=cls.acidity, term="acid reflux", language="en")

        cls.ref_unverified = Reference.objects.create(
            text_name=Reference.ClassicalTextChoices.BHAVAPRAKASHA_NIGHANTU,
            section="Guduchyadi Varga",
            verified=False,
        )

        cls.guduchi_prop = Property.objects.create(
            rasa="Tikta, Kashaya",
            guna="Guru, Snigdha",
            virya=Property.ViryaChoices.USHNA,
            vipaka=Property.VipakaChoices.MADHURA,
            prabhava="Tridoshahara, Jwaraghna",
            dosha_effect="Balances all three Doshas",
        )
        cls.guduchi = Herb.objects.create(
            name_english="Heart-leaved Moonseed",
            name_sanskrit="Guduchi",
            botanical_name="Tinospora cordifolia",
            part_used="Stem",
            description="Classical Amrita climber for fever and immunity.",
            typical_dosage="SECRET-DOSAGE-3-6G",
            anupana="SECRET-ANUPANA-HONEY",
            properties=cls.guduchi_prop,
        )
        cls.guduchi.indications.add(cls.fever)
        cls.guduchi.references.add(cls.ref_unverified)

        cls.amalaki_prop = Property.objects.create(
            rasa="Amla, Madhura",
            guna="Laghu, Ruksha",
            virya=Property.ViryaChoices.SHITA,
            vipaka=Property.VipakaChoices.MADHURA,
            prabhava="Rasayana",
            dosha_effect="Pacifies Pitta",
        )
        cls.amalaki = Herb.objects.create(
            name_english="Indian Gooseberry",
            name_sanskrit="Amalaki",
            botanical_name="Emblica officinalis",
            part_used="Fruit",
            description="Cooling fruit supporting hyperacidity relief.",
            typical_dosage="SECRET-AMALAKI-DOSE",
            anupana="SECRET-AMALAKI-ANUPANA",
            properties=cls.amalaki_prop,
        )
        cls.amalaki.indications.add(cls.acidity)
        cls.amalaki.references.add(cls.ref_unverified)

        cls.triphala_prop = Property.objects.create(
            rasa="Kashaya, Amla",
            guna="Laghu, Ruksha",
            virya=Property.ViryaChoices.ANUSHNA_SHITA,
            vipaka=Property.VipakaChoices.MADHURA,
            prabhava="Anulomana",
            dosha_effect="Balances Tridosha",
        )
        cls.triphala = Formulation.objects.create(
            name_english="Three Myrobalans Powder",
            name_sanskrit="Triphala Churna",
            formulation_type=Formulation.FormulationTypeChoices.CHURNA,
            description="Classical bowel and digestive formulation.",
            typical_dosage="SECRET-FORM-DOSE",
            anupana="SECRET-FORM-ANUPANA",
            properties=cls.triphala_prop,
        )
        cls.triphala.indications.add(cls.acidity)
        cls.triphala.references.add(cls.ref_unverified)
        FormulationIngredient.objects.create(
            formulation=cls.triphala,
            herb=cls.amalaki,
            part_used="Fruit",
            quantity_or_ratio="1 part",
            role=FormulationIngredient.RoleChoices.PRIMARY,
        )

        cls.amritarishta_prop = Property.objects.create(
            rasa="Tikta, Madhura",
            guna="Laghu",
            virya=Property.ViryaChoices.USHNA,
            vipaka=Property.VipakaChoices.MADHURA,
        )
        cls.amritarishta = Formulation.objects.create(
            name_english="Fermented Guduchi Tonic",
            name_sanskrit="Amritarishta",
            formulation_type=Formulation.FormulationTypeChoices.ASAVA_ARISHTA,
            description="Guduchi-based fermented preparation for fever.",
            properties=cls.amritarishta_prop,
        )
        cls.amritarishta.indications.add(cls.fever)
        cls.amritarishta.references.add(cls.ref_unverified)
        FormulationIngredient.objects.create(
            formulation=cls.amritarishta,
            herb=cls.guduchi,
            part_used="Stem",
            quantity_or_ratio="Primary",
            role=FormulationIngredient.RoleChoices.PRIMARY,
        )

        cls.diabetes_alert = SafetyAlert.objects.create(
            title="Monitor glucose with Guduchi",
            condition=SafetyAlert.ConditionChoices.DIABETES,
            severity=SafetyAlert.SeverityChoices.CAUTION,
            message="May enhance glucose-lowering therapy.",
        )
        cls.diabetes_alert.herbs.add(cls.guduchi)

        cls.pregnancy_alert = SafetyAlert.objects.create(
            title="Fermented Arishta contraindication",
            condition=SafetyAlert.ConditionChoices.PREGNANCY,
            severity=SafetyAlert.SeverityChoices.CONTRAINDICATED,
            gender_restriction=SafetyAlert.GenderRestrictionChoices.FEMALE,
            message="Avoid fermented preparations during pregnancy.",
        )
        cls.pregnancy_alert.formulations.add(cls.amritarishta)

    def test_search_page_and_navbar_link_render_htmx_and_examples(self):
        response = self.client.get(reverse("materia_medica:search"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")

        self.assertIn(reverse("materia_medica:search"), html)
        self.assertIn(f'hx-get="{reverse("materia_medica:search_results")}"', html)
        self.assertIn("delay:300ms", html)
        self.assertIn('maxlength="100"', html)
        for example in ("Guduchi", "Triphala", "fever", "acidity"):
            self.assertIn(f'data-search-term="{example}"', html)

    def test_search_matches_sanskrit_english_latin_and_synonyms_with_three_groups(self):
        # Sanskrit exact match ranks Guduchi first in Herbs and shows all 3 groups.
        resp = self.client.get(reverse("materia_medica:search_results"), {"q": "Guduchi"})
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("Herbs (1)", html)
        self.assertIn("Formulations (1)", html)
        self.assertIn("Symptoms (0)", html)
        self.assertIn("Heart-leaved Moonseed", html)
        self.assertIn("Unverified", html)
        self.assertIn(reverse("materia_medica:herb_detail", args=[self.guduchi.pk]), html)
        self.assertNotIn("SECRET-DOSAGE-3-6G", html)
        self.assertNotIn("SECRET-ANUPANA-HONEY", html)

        # English partial match
        english_results = search_materia_medica("Gooseberry")
        self.assertEqual([h.pk for h in english_results.herbs], [self.amalaki.pk])

        # Latin botanical name match
        latin_results = search_materia_medica("Tinospora")
        self.assertEqual([h.pk for h in latin_results.herbs], [self.guduchi.pk])

        # SymptomSynonym match in Hindi ("bukhar") links Symptom -> Herb & Formulation
        syn_resp = self.client.get(reverse("materia_medica:search_results"), {"q": "bukhar"})
        self.assertEqual(syn_resp.status_code, 200)
        syn_html = syn_resp.content.decode("utf-8")
        self.assertIn("Symptoms (1)", syn_html)
        self.assertIn("Fever", syn_html)
        self.assertIn(reverse("materia_medica:herb_detail", args=[self.guduchi.pk]), syn_html)
        self.assertIn(reverse("materia_medica:formulation_detail", args=[self.amritarishta.pk]), syn_html)

    def test_search_ranks_exact_and_prefix_matches_first_and_caps_at_20(self):
        # Create 22 herbs containing "PrefixTest" so cap=20 and exact/prefix ordering are exercised.
        Herb.objects.create(name_sanskrit="Zeta MidPrefixTest", name_english="Other")
        exact = Herb.objects.create(name_sanskrit="PrefixTest", name_english="Exact Herb")
        prefix = Herb.objects.create(name_sanskrit="PrefixTest Alpha", name_english="Prefix Herb")
        for idx in range(21):
            Herb.objects.create(
                name_sanskrit=f"Mid {idx:02d} PrefixTest",
                name_english="Bulk Herb",
            )

        res = search_materia_medica("PrefixTest")
        self.assertEqual(res.herbs_total, 24)
        self.assertEqual(len(res.herbs), 20)
        self.assertEqual(res.herbs[0].pk, exact.pk)
        self.assertEqual(res.herbs[1].pk, prefix.pk)

    def test_search_no_results_and_minimum_length(self):
        short_resp = self.client.get(reverse("materia_medica:search_results"), {"q": "g"})
        self.assertEqual(short_resp.status_code, 200)
        self.assertIn("at least 2 characters", short_resp.content.decode("utf-8"))

        empty_resp = self.client.get(reverse("materia_medica:search_results"), {"q": "zzzzunknown"})
        self.assertEqual(empty_resp.status_code, 200)
        self.assertIn("No results found, try another word.", empty_resp.content.decode("utf-8"))

    def test_detail_pages_return_200_and_hide_dosage_and_anupana(self):
        herb_resp = self.client.get(
            reverse("materia_medica:herb_detail", args=[self.guduchi.pk]),
            {"q": "Guduchi"},
        )
        self.assertEqual(herb_resp.status_code, 200)
        herb_html = herb_resp.content.decode("utf-8")
        self.assertIn("Guduchi", herb_html)
        self.assertIn("Tridoshahara, Jwaraghna", herb_html)
        self.assertIn("Balances all three Doshas", herb_html)
        self.assertIn("Monitor glucose with Guduchi", herb_html)
        self.assertIn("Unverified", herb_html)
        self.assertIn(reverse("materia_medica:search"), herb_html)
        self.assertNotIn("SECRET-DOSAGE-3-6G", herb_html)
        self.assertNotIn("SECRET-ANUPANA-HONEY", herb_html)

        form_resp = self.client.get(
            reverse("materia_medica:formulation_detail", args=[self.triphala.pk])
        )
        self.assertEqual(form_resp.status_code, 200)
        form_html = form_resp.content.decode("utf-8")
        self.assertIn("Triphala Churna", form_html)
        self.assertIn("Anulomana", form_html)
        self.assertIn(reverse("materia_medica:herb_detail", args=[self.amalaki.pk]), form_html)
        self.assertNotIn("SECRET-FORM-DOSE", form_html)
        self.assertNotIn("SECRET-FORM-ANUPANA", form_html)

    def test_xss_input_is_escaped_and_query_truncated_to_100_chars(self):
        payload = '<script>alert("xss")</script>' + ("x" * 120)
        resp = self.client.get(reverse("materia_medica:search"), {"q": payload})
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertNotIn('<script>alert("xss")</script>', html)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", html)
        self.assertEqual(len(resp.context["query"]), 100)
