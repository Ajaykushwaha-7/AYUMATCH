"""Admin registrations for Materia Medica models."""

from django.contrib import admin

from .models import (
    Formulation,
    FormulationIngredient,
    Herb,
    Property,
    Reference,
    SafetyAlert,
    Symptom,
    SymptomSynonym,
)


class SymptomSynonymInline(admin.TabularInline):
    model = SymptomSynonym
    extra = 1


class FormulationIngredientInline(admin.TabularInline):
    model = FormulationIngredient
    extra = 1
    autocomplete_fields = ("herb",)


@admin.register(Symptom)
class SymptomAdmin(admin.ModelAdmin):
    list_display = ("name", "sanskrit_name", "category", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("name", "sanskrit_name", "synonyms__term")
    prepopulated_fields = {"slug": ("name",)}
    inlines = [SymptomSynonymInline]


@admin.register(SymptomSynonym)
class SymptomSynonymAdmin(admin.ModelAdmin):
    list_display = ("term", "normalized_term", "symptom", "language")
    list_filter = ("language",)
    search_fields = ("term", "normalized_term", "symptom__name", "symptom__sanskrit_name")
    autocomplete_fields = ("symptom",)


@admin.register(Property)
class PropertyAdmin(admin.ModelAdmin):
    list_display = ("id", "rasa", "guna", "virya", "vipaka")
    list_filter = ("virya", "vipaka")
    search_fields = ("rasa", "guna", "prabhava", "dosha_effect")


@admin.register(Reference)
class ReferenceAdmin(admin.ModelAdmin):
    list_display = ("text_name", "section", "chapter", "verse", "verified")
    list_filter = ("text_name", "verified")
    list_editable = ("verified",)
    search_fields = ("text_name", "section", "chapter", "verse", "notes")


@admin.register(Herb)
class HerbAdmin(admin.ModelAdmin):
    list_display = ("name_sanskrit", "name_english", "botanical_name", "part_used", "is_active")
    list_filter = ("is_active", "properties__virya", "properties__vipaka")
    search_fields = ("name_sanskrit", "name_english", "botanical_name")
    prepopulated_fields = {"slug": ("name_sanskrit",)}
    filter_horizontal = ("indications", "references")


@admin.register(Formulation)
class FormulationAdmin(admin.ModelAdmin):
    list_display = ("name_sanskrit", "name_english", "formulation_type", "is_active")
    list_filter = ("formulation_type", "is_active")
    search_fields = ("name_sanskrit", "name_english")
    prepopulated_fields = {"slug": ("name_sanskrit",)}
    filter_horizontal = ("indications", "references")
    inlines = [FormulationIngredientInline]


@admin.register(FormulationIngredient)
class FormulationIngredientAdmin(admin.ModelAdmin):
    list_display = ("formulation", "herb", "part_used", "quantity_or_ratio", "role")
    list_filter = ("role",)
    search_fields = ("formulation__name_sanskrit", "herb__name_sanskrit", "herb__name_english")
    autocomplete_fields = ("formulation", "herb")


@admin.register(SafetyAlert)
class SafetyAlertAdmin(admin.ModelAdmin):
    list_display = ("title", "condition", "severity", "min_age", "max_age", "gender_restriction")
    list_filter = ("condition", "severity", "gender_restriction")
    search_fields = ("title", "message")
    filter_horizontal = ("herbs", "formulations")
