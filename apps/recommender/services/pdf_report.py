"""Build downloadable assessment PDFs from saved recommendation reports."""

import re
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.conf import settings
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from apps.core.i18n import get_labels
from apps.materia_medica.models import Formulation, Herb
from apps.recommender.models import RecommendationReport
from apps.recommender.services.action_plan import normalize_action_plan
from apps.recommender.services.recommendation_service import (
    alert_applies_to_patient,
)

FONT_NAME = "AyuMatchDevanagari"
FONT_PATH = Path(settings.BASE_DIR) / "static" / "fonts" / "NotoSansDevanagari.ttf"
AI_GENERATED_LABEL = "AI-generated, not verified"


def _register_font() -> None:
    if FONT_NAME in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH), shapable=True))
    pdfmetrics.registerFontFamily(
        FONT_NAME,
        normal=FONT_NAME,
        bold=FONT_NAME,
        italic=FONT_NAME,
        boldItalic=FONT_NAME,
    )


def _text(value, default: str = "") -> str:
    return value.strip() if isinstance(value, str) and value.strip() else default


def _paragraph_text(value) -> str:
    return escape(_text(value)).replace("\n", "<br/>")


def _normalize_name(value: str) -> str:
    return " ".join(re.sub(r"[^\w\s]+", " ", value.casefold()).split())


def _item_index(
    items: list[Herb] | list[Formulation],
) -> dict[str, Herb | Formulation]:
    result = {}
    for item in items:
        names = [item.name_english, item.name_sanskrit]
        if hasattr(item, "botanical_name"):
            names.append(item.botanical_name)
        if isinstance(item.synonyms, list):
            names.extend(alias for alias in item.synonyms if isinstance(alias, str))
        for name in names:
            if name:
                result[_normalize_name(name)] = item
    return result


def _find_saved_item(
    recommendation: dict,
    index: dict[str, Herb | Formulation],
) -> Herb | Formulation | None:
    database_match = recommendation.get("database_match")
    if not isinstance(database_match, dict):
        database_match = {}
    for name in (
        database_match.get("name_sanskrit"),
        database_match.get("name_english"),
        recommendation.get("name_sanskrit"),
        recommendation.get("name_english"),
    ):
        if isinstance(name, str) and name.strip():
            saved_item = index.get(_normalize_name(name))
            if saved_item is not None:
                return saved_item
    return None


def _property_value(
    item: Herb | Formulation | None,
    property_name: str,
    recommendation: dict,
    labels,
) -> str:
    properties = (
        item.properties
        if item is not None and item.properties_id is not None
        else None
    )
    if properties is not None:
        if property_name == "virya":
            return properties.get_virya_display()
        if property_name == "vipaka":
            return properties.get_vipaka_display()
        return getattr(properties, property_name, "") or labels["not_specified"]
    return _text(recommendation.get(property_name), labels["not_specified"])


def _reference_lines(item, recommendation: dict, labels) -> list[str]:
    if item is not None:
        references = []
        for reference in item.references.all():
            parts = [reference.text_name]
            if reference.section:
                parts.append(reference.section)
            if reference.chapter:
                parts.append(f"Ch. {reference.chapter}")
            if reference.verse:
                parts.append(f"v. {reference.verse}")
            status = labels["verified"] if reference.verified else labels["unverified"]
            references.append(f"{', '.join(parts)} — {status}")
        if references:
            return references

    reference = _text(recommendation.get("reference"))
    if reference:
        return [f"{reference} — {labels['unverified']}"]
    return [labels["reference_not_available"]]


def _applicable_alerts(item, report: RecommendationReport):
    if item is None:
        return []
    condition_set = set(report.conditions or [])
    return [
        alert
        for alert in item.safety_alerts.all()
        if alert_applies_to_patient(
            alert,
            conditions=condition_set,
            age=report.age,
            gender=report.gender,
        )
    ]


def _recommendation_story(
    *,
    recommendation: dict,
    item: Herb | Formulation | None,
    report: RecommendationReport,
    labels,
    styles: dict[str, ParagraphStyle],
) -> list:
    database_match = recommendation.get("database_match")
    if not isinstance(database_match, dict):
        database_match = {}
    name = _text(
        database_match.get("name_sanskrit")
        or recommendation.get("name_sanskrit")
        or (item.name_sanskrit if item is not None else ""),
        labels["name_not_provided"],
    )
    english_name = _text(
        database_match.get("name_english")
        or recommendation.get("name_english")
        or (item.name_english if item is not None else "")
    )
    if english_name and english_name.casefold() != name.casefold():
        name = f"{name} ({english_name})"

    why = _text(recommendation.get("why"))
    if not why and item is not None:
        why = _text(
            item.description
            if report.response_language == "en"
            else labels["fallback_why"]
        )
    why = why or labels["fallback_why"]

    cautions = _text(recommendation.get("cautions"))
    caution_lines = [cautions] if cautions else []
    for alert in _applicable_alerts(item, report):
        if report.response_language == "hinglish":
            title = alert.hinglish_title or alert.title
            message = alert.hinglish_message or labels["untranslated_database_alert"]
        else:
            title, message = alert.title, alert.message
        caution_lines.append(f"{title}: {message}")
    if not caution_lines:
        caution_lines.append(labels["check_with_practitioner"])

    story = [
        Paragraph(_paragraph_text(name), styles["item_heading"]),
        Paragraph(
            f"<b>{_paragraph_text(labels['why_this_may_help'])}</b> "
            f"{_paragraph_text(why)}",
            styles["body"],
        ),
        Paragraph(
            f"<b>{_paragraph_text(labels['safety'])}</b> "
            f"{_paragraph_text('; '.join(caution_lines))}",
            styles["body"],
        ),
    ]
    for property_name in ("rasa", "guna", "virya", "vipaka"):
        story.append(
            Paragraph(
                f"<b>{_paragraph_text(labels[property_name])}:</b> "
                f"{_paragraph_text(_property_value(item, property_name, recommendation, labels))}",
                styles["body"],
            )
        )
    references = _reference_lines(item, recommendation, labels)
    story.append(
        Paragraph(
            f"<b>{_paragraph_text(labels['references'])}:</b> "
            f"{_paragraph_text('; '.join(references))}",
            styles["body"],
        )
    )
    story.append(Spacer(1, 8))
    return story


def _build_story(report: RecommendationReport, labels) -> list:
    body = ParagraphStyle(
        "AyuMatchBody",
        fontName=FONT_NAME,
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#28312c"),
        spaceAfter=4,
        shaping=1,
        wordWrap="CJK",
    )
    styles = {
        "body": body,
        "title": ParagraphStyle(
            "AyuMatchTitle",
            parent=body,
            fontSize=20,
            leading=25,
            textColor=colors.HexColor("#1c553d"),
            spaceAfter=2,
        ),
        "section": ParagraphStyle(
            "AyuMatchSection",
            parent=body,
            fontSize=13,
            leading=17,
            textColor=colors.HexColor("#1c553d"),
            spaceBefore=8,
            spaceAfter=5,
        ),
        "item_heading": ParagraphStyle(
            "AyuMatchItem",
            parent=body,
            fontSize=10,
            leading=14,
            spaceBefore=4,
            spaceAfter=3,
        ),
    }

    ai_data = report.ai_recommendations
    has_ai_data = isinstance(ai_data, dict) and bool(ai_data)
    ai_data = ai_data if isinstance(ai_data, dict) else {}
    action_plan = normalize_action_plan(
        report.action_plan or ai_data.get("action_plan"),
        report.response_language,
    )
    herbs = list(
        report.recommended_herbs.select_related("properties").prefetch_related(
            "references", "safety_alerts"
        )
    )
    formulations = list(
        report.recommended_formulations.select_related("properties").prefetch_related(
            "references", "safety_alerts"
        )
    )
    indexes = {"herbs": _item_index(herbs), "formulations": _item_index(formulations)}

    created_at = timezone.localtime(report.created_at)
    story = [
        Paragraph("AyuMatch", styles["title"]),
        Paragraph(
            f"{_paragraph_text(labels['history_date'])}: "
            f"{created_at.strftime('%Y-%m-%d %H:%M')}",
            styles["body"],
        ),
        Paragraph(
            f"<b>{_paragraph_text(AI_GENERATED_LABEL)}</b>",
            styles["body"],
        ),
        Spacer(1, 8),
        Paragraph(
            f"<b>{_paragraph_text(labels['reported'])}</b> "
            f"{_paragraph_text(report.raw_symptom_text)}",
            styles["body"],
        ),
        Paragraph(
            f"<b>{_paragraph_text(labels['age'])}:</b> "
            f"{report.age if report.age is not None else _paragraph_text(labels['not_specified'])} "
            f"{_paragraph_text(labels['years']) if report.age is not None else ''}",
            styles["body"],
        ),
        Paragraph(
            f"<b>{_paragraph_text(labels['gender'])}:</b> "
            f"{_paragraph_text(labels.get(f'gender_{report.gender}', labels['not_specified']) if report.gender else labels['not_specified'])}",
            styles["body"],
        ),
    ]
    condition_labels = [
        labels.get(f"condition_{condition}", condition)
        for condition in (report.conditions or [])
    ]
    story.append(
        Paragraph(
            f"<b>{_paragraph_text(labels['conditions'])}:</b> "
            f"{_paragraph_text(', '.join(condition_labels) or labels['none_selected'])}",
            styles["body"],
        )
    )
    story.extend(
        [
            Paragraph(_paragraph_text(labels["short_answer"]), styles["section"]),
            Paragraph(
                _paragraph_text(
                    _text(ai_data.get("summary"), labels["fallback_summary"])
                ),
                styles["body"],
            ),
            Paragraph(_paragraph_text(labels["action_plan_heading"]), styles["section"]),
        ]
    )
    for step_number, step in enumerate(action_plan["steps"], start=1):
        story.append(
            Paragraph(
                f"<b>{step_number}. {_paragraph_text(step['title'])}</b> "
                f"{_paragraph_text(step['details'])}",
                styles["body"],
            )
        )
    story.append(
        Paragraph(
            f"<b>{_paragraph_text(labels['improve_in_heading'])}:</b> "
            f"{_paragraph_text(action_plan['improve_in'])}",
            styles["body"],
        )
    )
    story.append(
        Paragraph(_paragraph_text(labels["red_flags_heading"]), styles["section"])
    )
    for warning in action_plan["red_flags"]:
        story.append(
            Paragraph(f"• {_paragraph_text(warning)}", styles["body"])
        )

    for kind, label_key, fallback_items in (
        ("herbs", "herbs", herbs),
        ("formulations", "formulations", formulations),
    ):
        story.append(Paragraph(_paragraph_text(labels[label_key]), styles["section"]))
        if has_ai_data:
            entries = ai_data.get(kind)
            entries = entries if isinstance(entries, list) else []
            recommendations = [entry for entry in entries if isinstance(entry, dict)]
            for recommendation in recommendations:
                item = _find_saved_item(recommendation, indexes[kind])
                story.extend(
                    _recommendation_story(
                        recommendation=recommendation,
                        item=item,
                        report=report,
                        labels=labels,
                        styles=styles,
                    )
                )
            if not recommendations:
                story.append(
                    Paragraph(_paragraph_text(labels[f"no_{kind}"]), styles["body"])
                )
        else:
            for item in fallback_items:
                story.extend(
                    _recommendation_story(
                        recommendation={},
                        item=item,
                        report=report,
                        labels=labels,
                        styles=styles,
                    )
                )
            if not fallback_items:
                story.append(
                    Paragraph(_paragraph_text(labels[f"no_{kind}"]), styles["body"])
                )

    story.extend(
        [
            Paragraph(_paragraph_text(labels["general_advice"]), styles["section"]),
            Paragraph(
                _paragraph_text(
                    _text(
                        ai_data.get("general_advice"),
                        labels["check_with_practitioner"],
                    )
                ),
                styles["body"],
            ),
            Paragraph(_paragraph_text(labels["see_doctor_if"]), styles["section"]),
            Paragraph(
                _paragraph_text(
                    _text(ai_data.get("see_doctor_if"), labels["fallback_doctor"])
                ),
                styles["body"],
            ),
        ]
    )
    return story


def create_recommendation_pdf(report: RecommendationReport) -> bytes:
    """Render a saved assessment report into a Unicode-capable PDF."""
    _register_font()
    labels = get_labels(
        report.response_language
        if report.response_language in ("en", "hi", "hinglish")
        else "en"
    )
    output = BytesIO()
    doc = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=48,
        rightMargin=48,
        topMargin=42,
        bottomMargin=88,
        title="AyuMatch Assessment",
    )
    footer_style = ParagraphStyle(
        "AyuMatchFooter",
        fontName=FONT_NAME,
        fontSize=7,
        leading=9,
        textColor=colors.HexColor("#505a54"),
        shaping=1,
    )
    disclaimer = (
        f"<b>{_paragraph_text(labels['disclaimer_heading'])}</b><br/>"
        f"{_paragraph_text(labels['medical_disclaimer'])}"
    )

    def draw_footer(canvas, document) -> None:
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#cbd5ce"))
        canvas.line(document.leftMargin, 75, A4[0] - document.rightMargin, 75)
        footer = Paragraph(disclaimer, footer_style)
        footer.wrap(document.width, 56)
        footer.drawOn(canvas, document.leftMargin, 14)
        canvas.setFont(FONT_NAME, 7)
        canvas.drawRightString(
            A4[0] - document.rightMargin,
            7,
            str(document.page),
        )
        canvas.restoreState()

    doc.build(
        _build_story(report, labels),
        onFirstPage=draw_footer,
        onLaterPages=draw_footer,
    )
    return output.getvalue()
