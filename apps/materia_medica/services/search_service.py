"""Database-only search and ranking service for Herbs, Formulations, and Symptoms."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Prefetch, Q

from apps.materia_medica.models import Formulation, Herb, Symptom

MAX_QUERY_LENGTH = 100
MIN_QUERY_LENGTH = 2
MAX_RESULTS_PER_GROUP = 20

EXAMPLE_SEARCH_TERMS = ("Guduchi", "Triphala", "fever", "acidity")


@dataclass
class SearchResults:
    """Grouped search results from the Materia Medica database."""

    query: str
    herbs: list[Herb] = field(default_factory=list)
    formulations: list[Formulation] = field(default_factory=list)
    symptoms: list[Symptom] = field(default_factory=list)
    herbs_total: int = 0
    formulations_total: int = 0
    symptoms_total: int = 0
    too_short: bool = False

    @property
    def has_results(self) -> bool:
        return bool(self.herbs or self.formulations or self.symptoms)


def normalize_search_query(raw_query: str | None) -> str:
    """Strip, collapse whitespace, and cap user search query at 100 characters."""
    clipped = (raw_query or "").strip()[:MAX_QUERY_LENGTH]
    return " ".join(clipped.split())


def _score_strings(values: list[str], q_lower: str) -> int | None:
    """Return best match tier (0=exact, 1=prefix, 2=word-prefix, 3=substring) or None."""
    best: int | None = None
    for raw_val in values:
        val = (raw_val or "").strip().lower()
        if not val:
            continue
        if val == q_lower:
            return 0
        if val.startswith(q_lower):
            best = 1 if best is None else min(best, 1)
        elif any(word.startswith(q_lower) for word in val.split()):
            best = 2 if best is None else min(best, 2)
        elif q_lower in val:
            best = 3 if best is None else min(best, 3)
    return best


def _score_indications(indications, q_lower: str) -> int:
    """Score matches across linked Symptom indications and their synonyms."""
    indication_terms: list[str] = []
    for symptom in indications:
        indication_terms.append(symptom.name)
        if symptom.sanskrit_name:
            indication_terms.append(symptom.sanskrit_name)
        for syn in symptom.synonyms.all():
            indication_terms.append(syn.normalized_term or syn.term)

    tier = _score_strings(indication_terms, q_lower)
    if tier is None:
        return 7
    if tier == 0:
        return 4
    if tier in (1, 2):
        return 5
    return 6


def _rank_herb(herb: Herb, q_lower: str) -> tuple[int, str]:
    primary_terms = [
        herb.name_sanskrit,
        herb.name_english,
        herb.botanical_name,
        *(herb.synonyms if isinstance(herb.synonyms, list) else []),
    ]
    direct_tier = _score_strings([str(t) for t in primary_terms], q_lower)
    if direct_tier is not None:
        return (direct_tier, herb.name_sanskrit.lower())
    return (_score_indications(herb.indications.all(), q_lower), herb.name_sanskrit.lower())


def _rank_formulation(formulation: Formulation, q_lower: str) -> tuple[int, str]:
    primary_terms = [
        formulation.name_sanskrit,
        formulation.name_english,
        *(formulation.synonyms if isinstance(formulation.synonyms, list) else []),
    ]
    direct_tier = _score_strings([str(t) for t in primary_terms], q_lower)
    if direct_tier is not None:
        return (direct_tier, formulation.name_sanskrit.lower())
    return (
        _score_indications(formulation.indications.all(), q_lower),
        formulation.name_sanskrit.lower(),
    )


def _rank_symptom(symptom: Symptom, q_lower: str) -> tuple[int, str]:
    terms = [symptom.name, symptom.sanskrit_name]
    for syn in symptom.synonyms.all():
        terms.append(syn.normalized_term or syn.term)
    tier = _score_strings(terms, q_lower)
    return (tier if tier is not None else 7, symptom.name.lower())


def search_materia_medica(raw_query: str | None) -> SearchResults:
    """Search Herbs, Formulations, and Symptoms using Django ORM only."""
    query = normalize_search_query(raw_query)
    if not query:
        return SearchResults(query="")
    if len(query) < MIN_QUERY_LENGTH:
        return SearchResults(query=query, too_short=True)

    q_lower = query.lower()

    herb_matches = list(
        Herb.objects.filter(is_active=True)
        .filter(
            Q(name_sanskrit__icontains=query)
            | Q(name_english__icontains=query)
            | Q(botanical_name__icontains=query)
            | Q(synonyms__icontains=query)
            | Q(indications__name__icontains=query)
            | Q(indications__sanskrit_name__icontains=query)
            | Q(indications__synonyms__term__icontains=query)
            | Q(indications__synonyms__normalized_term__icontains=q_lower)
        )
        .select_related("properties")
        .prefetch_related("indications__synonyms", "references")
        .distinct()
    )
    herb_matches.sort(key=lambda item: _rank_herb(item, q_lower))

    formulation_matches = list(
        Formulation.objects.filter(is_active=True)
        .filter(
            Q(name_sanskrit__icontains=query)
            | Q(name_english__icontains=query)
            | Q(synonyms__icontains=query)
            | Q(indications__name__icontains=query)
            | Q(indications__sanskrit_name__icontains=query)
            | Q(indications__synonyms__term__icontains=query)
            | Q(indications__synonyms__normalized_term__icontains=q_lower)
            | Q(ingredients__name_sanskrit__icontains=query)
            | Q(ingredients__name_english__icontains=query)
            | Q(ingredients__botanical_name__icontains=query)
        )
        .select_related("properties")
        .prefetch_related("indications__synonyms", "references")
        .distinct()
    )
    formulation_matches.sort(key=lambda item: _rank_formulation(item, q_lower))

    symptom_matches = list(
        Symptom.objects.filter(is_active=True)
        .filter(
            Q(name__icontains=query)
            | Q(sanskrit_name__icontains=query)
            | Q(synonyms__term__icontains=query)
            | Q(synonyms__normalized_term__icontains=q_lower)
        )
        .prefetch_related(
            "synonyms",
            Prefetch(
                "herbs",
                queryset=Herb.objects.filter(is_active=True).order_by("name_sanskrit"),
            ),
            Prefetch(
                "formulations",
                queryset=Formulation.objects.filter(is_active=True).order_by("name_sanskrit"),
            ),
        )
        .distinct()
    )
    symptom_matches.sort(key=lambda item: _rank_symptom(item, q_lower))

    return SearchResults(
        query=query,
        herbs=herb_matches[:MAX_RESULTS_PER_GROUP],
        formulations=formulation_matches[:MAX_RESULTS_PER_GROUP],
        symptoms=symptom_matches[:MAX_RESULTS_PER_GROUP],
        herbs_total=len(herb_matches),
        formulations_total=len(formulation_matches),
        symptoms_total=len(symptom_matches),
        too_short=False,
    )
