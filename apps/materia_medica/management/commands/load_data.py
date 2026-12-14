"""Management command to idempotently load Ayurvedic knowledge base data from JSON files."""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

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


def _read_json(path: Path) -> list[dict]:
    """Read and validate a JSON list file from disk."""
    if not path.exists():
        raise CommandError(f"Required data file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, list):
        raise CommandError(f"Expected a JSON array in {path}")
    return payload


def _upsert_properties(instance, prop_data: dict | None) -> tuple[bool, bool]:
    """Create or update the OneToOne Property record for a Herb or Formulation."""
    if not prop_data:
        return False, False

    fields = {
        "rasa": prop_data["rasa"],
        "guna": prop_data["guna"],
        "virya": prop_data["virya"],
        "vipaka": prop_data["vipaka"],
        "prabhava": prop_data.get("prabhava", ""),
        "dosha_effect": prop_data.get("dosha_effect", ""),
    }

    if instance.properties_id is not None:
        prop = instance.properties
        for attr, value in fields.items():
            setattr(prop, attr, value)
        prop.save()
        return False, True

    prop = Property.objects.create(**fields)
    instance.properties = prop
    instance.save(update_fields=["properties", "updated_at"])
    return True, False


class Command(BaseCommand):
    """Load symptoms, references, herbs, formulations, properties, and safety alerts."""

    help = "Idempotently load Ayurvedic knowledge base data from JSON files in data/."

    def add_arguments(self, parser):
        parser.add_argument(
            "--data-dir",
            type=str,
            default=str(Path(settings.BASE_DIR) / "data"),
            help="Path to directory containing JSON seed files (default: <BASE_DIR>/data).",
        )

    def handle(self, *args, **options):
        data_dir = Path(options["data_dir"])
        if not data_dir.is_dir():
            raise CommandError(f"Data directory does not exist: {data_dir}")

        symptoms_data = _read_json(data_dir / "symptoms.json")
        references_data = _read_json(data_dir / "references.json")
        herbs_data = _read_json(data_dir / "herbs.json")
        formulations_data = _read_json(data_dir / "formulations.json")
        alerts_data = _read_json(data_dir / "safety_alerts.json")

        with transaction.atomic():
            symptom_map, sym_stats = self._load_symptoms(symptoms_data)
            ref_map, ref_stats = self._load_references(references_data)
            herb_map, herb_stats, prop_stats = self._load_herbs(
                herbs_data, symptom_map, ref_map
            )
            formulation_map, form_stats, ing_stats, form_prop_stats = (
                self._load_formulations(formulations_data, symptom_map, ref_map, herb_map)
            )
            alert_stats = self._load_safety_alerts(alerts_data, herb_map, formulation_map)

        total_prop_created = prop_stats["created"] + form_prop_stats["created"]
        total_prop_updated = prop_stats["updated"] + form_prop_stats["updated"]

        self.stdout.write(self.style.SUCCESS("AyuMatch data load complete (idempotent):"))
        self.stdout.write(
            f"  Symptoms:     created={sym_stats['symptoms_created']}, "
            f"updated={sym_stats['symptoms_updated']} (total={Symptom.objects.count()})"
        )
        self.stdout.write(
            f"  Synonyms:     created={sym_stats['synonyms_created']}, "
            f"updated={sym_stats['synonyms_updated']} (total={SymptomSynonym.objects.count()})"
        )
        self.stdout.write(
            f"  References:   created={ref_stats['created']}, "
            f"updated={ref_stats['updated']} (total={Reference.objects.count()}, "
            f"unverified={Reference.objects.filter(verified=False).count()})"
        )
        self.stdout.write(
            f"  Properties:   created={total_prop_created}, "
            f"updated={total_prop_updated} (total={Property.objects.count()})"
        )
        self.stdout.write(
            f"  Herbs:        created={herb_stats['created']}, "
            f"updated={herb_stats['updated']} (total={Herb.objects.count()})"
        )
        self.stdout.write(
            f"  Formulations: created={form_stats['created']}, "
            f"updated={form_stats['updated']} (total={Formulation.objects.count()})"
        )
        self.stdout.write(
            f"  Ingredients:  created={ing_stats['created']}, "
            f"updated={ing_stats['updated']} (total={FormulationIngredient.objects.count()})"
        )
        self.stdout.write(
            f"  SafetyAlerts: created={alert_stats['created']}, "
            f"updated={alert_stats['updated']} (total={SafetyAlert.objects.count()})"
        )

    def _load_symptoms(self, items: list[dict]) -> tuple[dict[str, Symptom], dict[str, int]]:
        symptom_map: dict[str, Symptom] = {}
        stats = {
            "symptoms_created": 0,
            "symptoms_updated": 0,
            "synonyms_created": 0,
            "synonyms_updated": 0,
        }

        for item in items:
            slug = item["slug"]
            symptom, created = Symptom.objects.update_or_create(
                slug=slug,
                defaults={
                    "name": item["name"],
                    "sanskrit_name": item.get("sanskrit_name", ""),
                    "category": item.get("category", ""),
                    "description": item.get("description", ""),
                    "is_active": item.get("is_active", True),
                },
            )
            symptom_map[slug] = symptom
            if created:
                stats["symptoms_created"] += 1
            else:
                stats["symptoms_updated"] += 1

            for syn in item.get("synonyms", []):
                term = syn["term"].strip()
                normalized = " ".join(term.lower().split())
                _, syn_created = SymptomSynonym.objects.update_or_create(
                    symptom=symptom,
                    normalized_term=normalized,
                    defaults={
                        "term": term,
                        "language": syn.get("language", "en"),
                    },
                )
                if syn_created:
                    stats["synonyms_created"] += 1
                else:
                    stats["synonyms_updated"] += 1

        return symptom_map, stats

    def _load_references(self, items: list[dict]) -> tuple[dict[str, Reference], dict[str, int]]:
        ref_map: dict[str, Reference] = {}
        stats = {"created": 0, "updated": 0}

        for item in items:
            ref, created = Reference.objects.update_or_create(
                text_name=item["text_name"],
                section=item.get("section", ""),
                chapter=item.get("chapter", ""),
                verse=item.get("verse", ""),
                defaults={
                    "verified": bool(item.get("verified", False)),
                    "notes": item.get("notes", ""),
                },
            )
            ref_map[item["key"]] = ref
            if created:
                stats["created"] += 1
            else:
                stats["updated"] += 1

        return ref_map, stats

    def _load_herbs(
        self,
        items: list[dict],
        symptom_map: dict[str, Symptom],
        ref_map: dict[str, Reference],
    ) -> tuple[dict[str, Herb], dict[str, int], dict[str, int]]:
        herb_map: dict[str, Herb] = {}
        herb_stats = {"created": 0, "updated": 0}
        prop_stats = {"created": 0, "updated": 0}

        for item in items:
            slug = item["slug"]
            herb, created = Herb.objects.update_or_create(
                slug=slug,
                defaults={
                    "name_english": item["name_english"],
                    "name_sanskrit": item["name_sanskrit"],
                    "botanical_name": item.get("botanical_name", ""),
                    "part_used": item.get("part_used", ""),
                    "description": item.get("description", ""),
                    "typical_dosage": item.get("typical_dosage", ""),
                    "anupana": item.get("anupana", ""),
                    "is_active": item.get("is_active", True),
                },
            )
            if "synonyms" in item:
                herb.synonyms = item["synonyms"]
                herb.save(update_fields=["synonyms"])
            if created:
                herb_stats["created"] += 1
            else:
                herb_stats["updated"] += 1

            p_created, p_updated = _upsert_properties(herb, item.get("properties"))
            prop_stats["created"] += int(p_created)
            prop_stats["updated"] += int(p_updated)

            indications = [
                self._resolve(symptom_map, sym_slug, "symptom", slug)
                for sym_slug in item.get("indications", [])
            ]
            herb.indications.set(indications)

            references = [
                self._resolve(ref_map, ref_key, "reference", slug)
                for ref_key in item.get("references", [])
            ]
            herb.references.set(references)

            herb_map[slug] = herb

        return herb_map, herb_stats, prop_stats

    def _load_formulations(
        self,
        items: list[dict],
        symptom_map: dict[str, Symptom],
        ref_map: dict[str, Reference],
        herb_map: dict[str, Herb],
    ) -> tuple[dict[str, Formulation], dict[str, int], dict[str, int], dict[str, int]]:
        formulation_map: dict[str, Formulation] = {}
        form_stats = {"created": 0, "updated": 0}
        ing_stats = {"created": 0, "updated": 0}
        prop_stats = {"created": 0, "updated": 0}

        for item in items:
            slug = item["slug"]
            formulation, created = Formulation.objects.update_or_create(
                slug=slug,
                defaults={
                    "name_english": item["name_english"],
                    "name_sanskrit": item["name_sanskrit"],
                    "formulation_type": item["formulation_type"],
                    "description": item.get("description", ""),
                    "typical_dosage": item.get("typical_dosage", ""),
                    "anupana": item.get("anupana", ""),
                    "is_active": item.get("is_active", True),
                },
            )
            if "synonyms" in item:
                formulation.synonyms = item["synonyms"]
                formulation.save(update_fields=["synonyms"])
            if created:
                form_stats["created"] += 1
            else:
                form_stats["updated"] += 1

            p_created, p_updated = _upsert_properties(formulation, item.get("properties"))
            prop_stats["created"] += int(p_created)
            prop_stats["updated"] += int(p_updated)

            indications = [
                self._resolve(symptom_map, sym_slug, "symptom", slug)
                for sym_slug in item.get("indications", [])
            ]
            formulation.indications.set(indications)

            references = [
                self._resolve(ref_map, ref_key, "reference", slug)
                for ref_key in item.get("references", [])
            ]
            formulation.references.set(references)

            active_ingredient_keys = set()
            for ing in item.get("ingredients", []):
                herb = self._resolve(herb_map, ing["herb_slug"], "herb", slug)
                part_used = ing.get("part_used", "")
                _, ing_created = FormulationIngredient.objects.update_or_create(
                    formulation=formulation,
                    herb=herb,
                    part_used=part_used,
                    defaults={
                        "quantity_or_ratio": ing.get("quantity_or_ratio", ""),
                        "role": ing.get("role", FormulationIngredient.RoleChoices.PRIMARY),
                        "notes": ing.get("notes", ""),
                    },
                )
                active_ingredient_keys.add((herb.pk, part_used))
                if ing_created:
                    ing_stats["created"] += 1
                else:
                    ing_stats["updated"] += 1

            # Remove ingredients that were removed from JSON so re-runs stay exact.
            for existing in formulation.ingredient_items.all():
                if (existing.herb_id, existing.part_used) not in active_ingredient_keys:
                    existing.delete()

            formulation_map[slug] = formulation

        return formulation_map, form_stats, ing_stats, prop_stats

    def _load_safety_alerts(
        self,
        items: list[dict],
        herb_map: dict[str, Herb],
        formulation_map: dict[str, Formulation],
    ) -> dict[str, int]:
        stats = {"created": 0, "updated": 0}

        for item in items:
            alert, created = SafetyAlert.objects.update_or_create(
                title=item["title"],
                condition=item["condition"],
                defaults={
                    "severity": item.get("severity", SafetyAlert.SeverityChoices.CAUTION),
                    "min_age": item.get("min_age"),
                    "max_age": item.get("max_age"),
                    "gender_restriction": item.get("gender_restriction", ""),
                    "message": item["message"],
                    "hinglish_title": item.get("hinglish_title", ""),
                    "hinglish_message": item.get("hinglish_message", ""),
                },
            )
            if created:
                stats["created"] += 1
            else:
                stats["updated"] += 1

            herbs = [
                self._resolve(herb_map, herb_slug, "herb", item["title"])
                for herb_slug in item.get("herbs", [])
            ]
            alert.herbs.set(herbs)

            formulations = [
                self._resolve(formulation_map, form_slug, "formulation", item["title"])
                for form_slug in item.get("formulations", [])
            ]
            alert.formulations.set(formulations)

        return stats

    @staticmethod
    def _resolve(mapping: dict, key: str, entity_type: str, owner: str):
        if key not in mapping:
            raise CommandError(f"Unknown {entity_type} key '{key}' referenced by '{owner}'.")
        return mapping[key]
