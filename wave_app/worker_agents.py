"""Specialist workers for narrowly scoped, screen-grounded actions.

The first worker handles clicks only. It accepts targets that the current Screen
Model identifies as actionable and that have direct UI Automation or DOM evidence.
OCR text alone is not proof that text is clickable.
"""
from __future__ import annotations

from typing import Any

from wave_app.task_planner import build_task_plan

_CLICKABLE_ROLES = {"interactive_control", "ui_control", "text"}
_DIRECT_SOURCES = {"uia", "dom"}


def build_clickable_screen_model(screen_model: dict[str, Any]) -> dict[str, Any]:
    """Project the current observation onto directly evidenced clickable elements."""
    clickable_elements: list[dict[str, Any]] = []
    for element in screen_model.get("elements") or []:
        if str(element.get("role") or "") not in _CLICKABLE_ROLES:
            continue
        if element.get("actionable") is not True:
            continue
        label = " ".join(str(element.get("text") or "").split())
        if not label:
            continue
        bounds = element.get("bounds") or {}
        if not all(isinstance(bounds.get(key), int) for key in ("x", "y", "width", "height")):
            continue
        if bounds["width"] <= 0 or bounds["height"] <= 0:
            continue

        sources = set(str(source).casefold() for source in (element.get("sources") or []))
        sources.update(
            str(item.get("source") or "").casefold()
            for item in (element.get("evidence") or [])
            if isinstance(item, dict)
        )
        if not sources.intersection(_DIRECT_SOURCES):
            continue
        clickable_elements.append(element)

    projected = dict(screen_model)
    projected["elements"] = clickable_elements
    return projected


def resolve_click_target(
    action: dict[str, Any],
    screen_model: dict[str, Any],
) -> dict[str, Any]:
    """Resolve one supervisor click proposal against clickable evidence only."""
    operation = str(action.get("operation") or "").strip().casefold()
    if operation != "click":
        return {
            "status": "blocked",
            "reason": (
                f"The Click Target Worker supports click actions only; "
                f"received '{operation or 'missing operation'}'."
            ),
            "candidate_count": 0,
        }

    target = " ".join(
        str(action.get("target_phrase") or action.get("target") or "").split()
    )
    if not target:
        return {
            "status": "blocked",
            "reason": "The proposed click has no target label.",
            "candidate_count": 0,
        }

    clickable_model = build_clickable_screen_model(screen_model)
    candidate_count = len(clickable_model["elements"])
    if not candidate_count:
        return {
            "status": "blocked",
            "reason": (
                "The current screen contains no labelled clickable controls with "
                "direct UI Automation or DOM evidence. OCR text alone is not enough "
                "to establish that text is clickable."
            ),
            "candidate_count": 0,
        }

    plan = build_task_plan(f"click {target}", clickable_model)
    if plan.get("status") != "ready_for_approval" or not plan.get("steps"):
        blockers = plan.get("blockers") or [
            "The requested target could not be uniquely resolved."
        ]
        return {
            "status": "blocked",
            "reason": " ".join(str(item) for item in blockers)[:700],
            "candidate_count": candidate_count,
            "plan_status": plan.get("status", "blocked"),
        }

    step = plan["steps"][0]
    return {
        "status": "resolved",
        "reason": "",
        "candidate_count": candidate_count,
        "target_element_id": step["target_element_id"],
        "target_label": step["target_label"],
        "target_role": next(
            (
                str(element.get("role") or "")
                for element in clickable_model["elements"]
                if str(element.get("id")) == str(step["target_element_id"])
            ),
            "",
        ),
        "screen_model": clickable_model,
        "step": step,
    }
