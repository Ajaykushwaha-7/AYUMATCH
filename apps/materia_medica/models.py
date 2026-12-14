"""Classical Ayurvedic knowledge base models."""

from django.db import models
from django.utils.text import slugify


def _build_unique_slug(instance, source_value: str) -> str:
    """Return a unique slug for a model instance based on source_value."""
    base_slug = slugify(source_value) or "item"
    slug = base_slug
    model_cls = type(instance)
    counter = 2
    while model_cls.objects.filter(slug=slug).exclude(pk=instance.pk).exists():
        slug = f"{base_slug}-{counter}"
        counter += 1
    return slug


class Symptom(models.Model):
    """Canonical clinical symptom or Ayurvedic Roga/Lakshana indication."""

    name = models.CharField(max_length=150, unique=True)
    sanskrit_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="Classical Ayurvedic term (e.g., Amlapitta, Kasa, Jwara).",
    )
    slug = models.SlugField(max_length=170, unique=True, blank=True)
    category = models.CharField(
        max_length=100,
        blank=True,
        help_text="System category (e.g., Gastrointestinal, Respiratory, Metabolic).",
    )
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _build_unique_slug(self, self.name)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        if self.sanskrit_name:
            return f"{self.name} ({self.sanskrit_name})"
        return self.name


class SymptomSynonym(models.Model):
    """Lay, regional, or clinical synonym mapped to a canonical Symptom."""

    symptom = models.ForeignKey(
        Symptom,
        on_delete=models.CASCADE,
        related_name="synonyms",
    )
    term = models.CharField(
        max_length=150,
        db_index=True,
        help_text="Alternative symptom phrase (e.g., heartburn, acid reflux).",
    )
    normalized_term = models.CharField(
        max_length=150,
        db_index=True,
        editable=False,
    )
    language = models.CharField(
        max_length=30,
        default="en",
        help_text="Language code such as 'en', 'sa', or 'hi'.",
    )

    class Meta:
        ordering = ["term"]
        constraints = [
            models.UniqueConstraint(
                fields=["symptom", "normalized_term"],
                name="unique_symptom_normalized_synonym",
            )
        ]

    def save(self, *args, **kwargs):
        self.term = self.term.strip()
        self.normalized_term = " ".join(self.term.lower().split())
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.term} -> {self.symptom.name}"


class Property(models.Model):
    """Ayurvedic Dravyaguna pharmacodynamic properties."""

    class ViryaChoices(models.TextChoices):
        USHNA = "Ushna", "Ushna (Hot)"
        SHITA = "Shita", "Shita (Cold)"
        ANUSHNA_SHITA = "Anushna-Shita", "Anushna-Shita (Temperate)"

    class VipakaChoices(models.TextChoices):
        MADHURA = "Madhura", "Madhura (Sweet)"
        AMLA = "Amla", "Amla (Sour)"
        KATU = "Katu", "Katu (Pungent)"

    rasa = models.CharField(
        max_length=200,
        help_text="Taste(s): Madhura, Amla, Lavana, Katu, Tikta, Kashaya.",
    )
    guna = models.CharField(
        max_length=200,
        help_text="Qualities: Laghu, Guru, Snigdha, Ruksha, Tikshna, etc.",
    )
    virya = models.CharField(
        max_length=30,
        choices=ViryaChoices.choices,
        help_text="Potency (Ushna or Shita).",
    )
    vipaka = models.CharField(
        max_length=30,
        choices=VipakaChoices.choices,
        help_text="Post-digestive metabolic effect.",
    )
    prabhava = models.CharField(
        max_length=200,
        blank=True,
        help_text="Specific pharmacological action beyond Rasa-Virya-Vipaka.",
    )
    dosha_effect = models.CharField(
        max_length=200,
        blank=True,
        help_text="Effect on Vata, Pitta, and Kapha.",
    )

    class Meta:
        verbose_name_plural = "Properties"

    def __str__(self) -> str:
        return f"Rasa: {self.rasa} | Virya: {self.virya} | Vipaka: {self.vipaka}"


class Reference(models.Model):
    """Classical Ayurvedic textual citation."""

    class ClassicalTextChoices(models.TextChoices):
        CHARAKA_SAMHITA = "Charaka Samhita", "Charaka Samhita"
        SUSHRUTA_SAMHITA = "Sushruta Samhita", "Sushruta Samhita"
        BHAVAPRAKASHA_NIGHANTU = "Bhavaprakasha Nighantu", "Bhavaprakasha Nighantu"
        ASHTANGA_HRIDAYA = "Ashtanga Hridaya", "Ashtanga Hridaya"
        SHARANGADHARA_SAMHITA = "Sharangadhara Samhita", "Sharangadhara Samhita"
        OTHER = "Other", "Other Classical Text"

    text_name = models.CharField(
        max_length=120,
        choices=ClassicalTextChoices.choices,
    )
    section = models.CharField(
        max_length=120,
        blank=True,
        help_text="Optional Sthana / section (e.g., Chikitsa Sthana).",
    )
    chapter = models.CharField(max_length=120, blank=True)
    verse = models.CharField(max_length=80, blank=True)
    verified = models.BooleanField(
        default=False,
        help_text="True once cross-checked against a printed/critical classical edition.",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["text_name", "section", "chapter", "verse"]
        constraints = [
            models.UniqueConstraint(
                fields=["text_name", "section", "chapter", "verse"],
                name="unique_classical_reference",
            )
        ]

    def __str__(self) -> str:
        parts = [self.text_name]
        if self.section:
            parts.append(self.section)
        if self.chapter:
            parts.append(f"Ch. {self.chapter}")
        if self.verse:
            parts.append(f"v. {self.verse}")
        status = "Verified" if self.verified else "Unverified"
        return f"{', '.join(parts)} [{status}]"


class Herb(models.Model):
    """Single medicinal plant / Dravya."""

    name_english = models.CharField(max_length=150)
    name_sanskrit = models.CharField(max_length=150)
    synonyms = models.JSONField(
        default=list,
        blank=True,
        help_text="Alternative names used when matching recommendation results.",
    )
    botanical_name = models.CharField(max_length=150, blank=True)
    slug = models.SlugField(max_length=170, unique=True, blank=True)
    part_used = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    typical_dosage = models.CharField(max_length=150, blank=True)
    anupana = models.CharField(
        max_length=150,
        blank=True,
        help_text="Traditional vehicle/adjuvant (e.g., warm water, honey, ghee).",
    )
    properties = models.OneToOneField(
        Property,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="herb",
    )
    indications = models.ManyToManyField(
        Symptom,
        related_name="herbs",
        blank=True,
    )
    references = models.ManyToManyField(
        Reference,
        related_name="herbs",
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_sanskrit", "name_english"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _build_unique_slug(self, self.name_sanskrit or self.name_english)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name_sanskrit} ({self.name_english})"


class Formulation(models.Model):
    """Classical compound Ayurvedic formulation (Yoga)."""

    class FormulationTypeChoices(models.TextChoices):
        CHURNA = "Churna", "Churna (Powder)"
        KWATHA = "Kwatha", "Kwatha (Decoction)"
        VATI = "Vati", "Vati / Gutika (Tablet)"
        GHRITA = "Ghrita", "Ghrita (Medicated Ghee)"
        TAILA = "Taila", "Taila (Medicated Oil)"
        ASAVA_ARISHTA = "Asava/Arishta", "Asava / Arishta (Fermented)"
        LEHYA = "Lehya", "Avaleha / Lehya (Confection)"
        BHASMA = "Bhasma", "Bhasma / Rasa"
        OTHER = "Other", "Other"

    name_english = models.CharField(max_length=150)
    name_sanskrit = models.CharField(max_length=150)
    synonyms = models.JSONField(
        default=list,
        blank=True,
        help_text="Alternative names used when matching recommendation results.",
    )
    slug = models.SlugField(max_length=170, unique=True, blank=True)
    formulation_type = models.CharField(
        max_length=50,
        choices=FormulationTypeChoices.choices,
        default=FormulationTypeChoices.CHURNA,
    )
    description = models.TextField(blank=True)
    typical_dosage = models.CharField(max_length=150, blank=True)
    anupana = models.CharField(max_length=150, blank=True)
    properties = models.OneToOneField(
        Property,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="formulation",
    )
    indications = models.ManyToManyField(
        Symptom,
        related_name="formulations",
        blank=True,
    )
    ingredients = models.ManyToManyField(
        Herb,
        through="FormulationIngredient",
        related_name="formulations",
    )
    references = models.ManyToManyField(
        Reference,
        related_name="formulations",
        blank=True,
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_sanskrit", "name_english"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = _build_unique_slug(self, self.name_sanskrit or self.name_english)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.name_sanskrit} ({self.name_english})"


class FormulationIngredient(models.Model):
    """Ingredient mapping between a Formulation and a Herb."""

    class RoleChoices(models.TextChoices):
        PRIMARY = "primary", "Primary"
        SUPPORTING = "supporting", "Supporting"
        VEHICLE = "vehicle", "Base / Vehicle"

    formulation = models.ForeignKey(
        Formulation,
        on_delete=models.CASCADE,
        related_name="ingredient_items",
    )
    herb = models.ForeignKey(
        Herb,
        on_delete=models.PROTECT,
        related_name="formulation_usages",
    )
    part_used = models.CharField(max_length=100, blank=True)
    quantity_or_ratio = models.CharField(
        max_length=60,
        blank=True,
        help_text="Proportion or quantity (e.g., '1 part', '10 g').",
    )
    role = models.CharField(
        max_length=30,
        choices=RoleChoices.choices,
        default=RoleChoices.PRIMARY,
    )
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["formulation", "role", "herb__name_sanskrit"]
        constraints = [
            models.UniqueConstraint(
                fields=["formulation", "herb", "part_used"],
                name="unique_formulation_herb_part",
            )
        ]

    def __str__(self) -> str:
        ratio = f" ({self.quantity_or_ratio})" if self.quantity_or_ratio else ""
        return f"{self.formulation.name_sanskrit} <- {self.herb.name_sanskrit}{ratio}"


class SafetyAlert(models.Model):
    """Condition-, age-, or gender-linked safety alert for herbs and formulations."""

    class ConditionChoices(models.TextChoices):
        DIABETES = "diabetes", "Diabetes"
        HYPERTENSION = "hypertension", "Hypertension"
        PREGNANCY = "pregnancy", "Pregnancy"
        KIDNEY_ISSUE = "kidney_issue", "Kidney Issue"
        ALLERGY = "allergy", "Allergy"

    class SeverityChoices(models.TextChoices):
        INFO = "info", "Info"
        CAUTION = "caution", "Caution"
        CONTRAINDICATED = "contraindicated", "Contraindicated"

    class GenderRestrictionChoices(models.TextChoices):
        FEMALE = "female", "Female"
        MALE = "male", "Male"
        OTHER = "other", "Other"

    title = models.CharField(max_length=150)
    hinglish_title = models.CharField(max_length=200, blank=True)
    condition = models.CharField(
        max_length=50,
        choices=ConditionChoices.choices,
        db_index=True,
    )
    severity = models.CharField(
        max_length=20,
        choices=SeverityChoices.choices,
        default=SeverityChoices.CAUTION,
    )
    min_age = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Alert applies when patient age is below this minimum.",
    )
    max_age = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Alert applies when patient age exceeds this maximum.",
    )
    gender_restriction = models.CharField(
        max_length=20,
        blank=True,
        choices=GenderRestrictionChoices.choices,
        help_text="Optional gender filter for this alert.",
    )
    message = models.TextField()
    hinglish_message = models.TextField(blank=True)
    herbs = models.ManyToManyField(
        Herb,
        related_name="safety_alerts",
        blank=True,
    )
    formulations = models.ManyToManyField(
        Formulation,
        related_name="safety_alerts",
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["condition", "severity", "title"]

    def __str__(self) -> str:
        return f"[{self.get_severity_display()}] {self.title} ({self.get_condition_display()})"
