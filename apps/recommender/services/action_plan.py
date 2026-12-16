"""Normalize stored action plans and provide a safe localized fallback plan."""

from typing import TypedDict

from apps.core.i18n import SUPPORTED_LANGUAGES, get_labels


class ActionPlanStep(TypedDict):
    title: str
    details: str


class ActionPlan(TypedDict):
    steps: list[ActionPlanStep]
    improve_in: str
    red_flags: list[str]


FALLBACK_RED_FLAG_KEYS = (
    "fallback_red_flag_breathing",
    "fallback_red_flag_chest",
    "fallback_red_flag_confusion",
    "fallback_red_flag_fever",
    "fallback_red_flag_blood",
)


def build_fallback_action_plan(language: str) -> ActionPlan:
    """Return a short general-care plan without medication instructions."""
    language = language if language in SUPPORTED_LANGUAGES else "en"
    labels = get_labels(language)
    steps: list[ActionPlanStep] = [
        {
            "title": labels[f"action_{key}_title"],
            "details": labels[f"action_{key}_details"],
        }
        for key in ("today", "food", "avoid", "habits", "remedy", "monitor")
    ]
    return {
        "steps": steps,
        "improve_in": labels["fallback_improve_in"],
        "red_flags": [labels[key] for key in FALLBACK_RED_FLAG_KEYS],
    }


def normalize_action_plan(value, language: str) -> ActionPlan:
    """Fill missing plan fields with localized guidance while preserving valid steps."""
    fallback = build_fallback_action_plan(language)
    if not isinstance(value, dict):
        return fallback

    raw_steps = value.get("steps")
    steps: list[ActionPlanStep] = []
    if isinstance(raw_steps, list):
        for step in raw_steps:
            if not isinstance(step, dict):
                continue
            title = step.get("title")
            details = step.get("details")
            if (
                isinstance(title, str)
                and title.strip()
                and isinstance(details, str)
                and details.strip()
            ):
                steps.append({"title": title.strip(), "details": details.strip()})
    if not 5 <= len(steps) <= 7:
        steps = fallback["steps"]

    raw_flags = value.get("red_flags")
    red_flags: list[str] = []
    if isinstance(raw_flags, list):
        red_flags = [
            flag.strip()
            for flag in raw_flags
            if isinstance(flag, str) and flag.strip()
        ]
    if not 3 <= len(red_flags) <= 5:
        red_flags = fallback["red_flags"]

    improve_in = value.get("improve_in")
    if not isinstance(improve_in, str) or not improve_in.strip():
        improve_in = fallback["improve_in"]

    return {
        "steps": steps,
        "improve_in": improve_in.strip(),
        "red_flags": red_flags,
    }
