"""Database aggregations for the staff recommender analytics dashboard."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.materia_medica.models import Formulation, Herb, Symptom
from apps.recommender.models import RecommendationReport


def _bar_rows(rows):
    rows = list(rows)
    maximum = max((row["count"] for row in rows), default=0)
    for row in rows:
        row["bar_width"] = round(row["count"] * 100 / maximum) if maximum else 0
    return rows


def build_analytics_context(labels):
    """Return all dashboard data with presentation labels supplied by the view."""
    reports = RecommendationReport.objects.all()
    today = timezone.localdate()
    total_assessments = reports.count()

    summary = {
        "total_users": get_user_model().objects.count(),
        "total_assessments": total_assessments,
        "today_assessments": reports.filter(created_at__date=today).count(),
        "gemini_assessments": reports.filter(used_gemini=True).count(),
        "fallback_assessments": reports.filter(used_gemini=False).count(),
        "guest_assessments": reports.filter(user__isnull=True).count(),
        "registered_assessments": reports.filter(user__isnull=False).count(),
    }

    top_symptoms = Symptom.objects.annotate(
        count=Count("recommendation_reports", distinct=True)
    ).filter(count__gt=0).order_by("-count", "name")[:10]
    top_herbs = Herb.objects.annotate(
        count=Count("recommendation_reports", distinct=True)
    ).filter(count__gt=0).order_by("-count", "name_sanskrit")[:10]
    top_formulations = Formulation.objects.annotate(
        count=Count("recommendation_reports", distinct=True)
    ).filter(count__gt=0).order_by("-count", "name_sanskrit")[:10]

    language_counts = dict(
        reports.values("response_language")
        .annotate(count=Count("pk"))
        .values_list("response_language", "count")
    )
    language_rows = [
        {"label": labels[f"analytics_language_{language}"], "count": language_counts.get(language, 0)}
        for language in ("en", "hi", "hinglish")
    ]

    gender_counts = reports.aggregate(
        female=Count("pk", filter=Q(gender="female")),
        male=Count("pk", filter=Q(gender="male")),
        other=Count("pk", filter=Q(gender="other")),
        prefer_not_to_say=Count("pk", filter=Q(gender="prefer_not_to_say")),
        unknown=Count("pk", filter=Q(gender="")),
    )
    gender_rows = [
        {"label": labels[f"analytics_gender_{gender}"], "count": gender_counts[gender]}
        for gender in ("female", "male", "other", "prefer_not_to_say", "unknown")
    ]

    age_counts = reports.aggregate(
        age_0_17=Count("pk", filter=Q(age__gte=0, age__lte=17)),
        age_18_30=Count("pk", filter=Q(age__gte=18, age__lte=30)),
        age_31_50=Count("pk", filter=Q(age__gte=31, age__lte=50)),
        age_51_plus=Count("pk", filter=Q(age__gte=51)),
    )
    age_rows = [
        {"label": labels[f"analytics_{age_group}"], "count": age_counts[age_group]}
        for age_group in ("age_0_17", "age_18_30", "age_31_50", "age_51_plus")
    ]

    first_day = today - timedelta(days=6)
    daily_counts = dict(
        reports.filter(created_at__date__gte=first_day, created_at__date__lte=today)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("pk"))
        .values_list("day", "count")
    )
    daily_rows = [
        {
            "label": day.strftime("%b %d"),
            "date": day,
            "count": daily_counts.get(day, 0),
        }
        for day in (first_day + timedelta(days=offset) for offset in range(7))
    ]

    return {
        "summary": summary,
        "top_symptoms": _bar_rows(
            [
                {"label": symptom.name, "count": symptom.count}
                for symptom in top_symptoms
            ]
        ),
        "language_rows": _bar_rows(language_rows),
        "gender_rows": _bar_rows(gender_rows),
        "age_rows": _bar_rows(age_rows),
        "daily_rows": _bar_rows(daily_rows),
        "top_herbs": _bar_rows(
            [
                {
                    "label": f"{herb.name_sanskrit} ({herb.name_english})",
                    "count": herb.count,
                }
                for herb in top_herbs
            ]
        ),
        "top_formulations": _bar_rows(
            [
                {
                    "label": f"{formulation.name_sanskrit} ({formulation.name_english})",
                    "count": formulation.count,
                }
                for formulation in top_formulations
            ]
        ),
        "recent_assessments": reports.select_related("user")[:25],
    }
