"""Deterministic conversion of raw screen observations into a stable semantic model.

The raw ScreenSnapshot remains the source of truth. This module adds normalized
objects and cautious spatial relationships without calling an external model.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

SCHEMA_NAME = "wave.screen_model"
SCHEMA_VERSION = "1.0"


def _normalise_text(value: str) -> str:
    return re.sub(r"\\s+", " ", (value or "").casefold()).strip()


def _bounds(element) -> dict[str, int]:
    x, y, width, height = element.bounds
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


def _contains(bounds: dict[str, int], x: float, y: float, padding: int = 0) -> bool:
    return (
        bounds["x"] - padding <= x <= bounds["x"] + bounds["width"] + padding
        and bounds["y"] - padding <= y <= bounds["y"] + bounds["height"] + padding
    )


def _role(element) -> str:
    kind = (element.element_type or "").casefold()
    if element.clickable:
        return "interactive_control"
    if kind in {"edit", "document", "combobox", "list", "listitem", "treeitem"}:
        return "input" if kind in {"edit", "combobox"} else "control"
    if kind in {"button", "hyperlink", "tabitem", "menuitem"}:
        return "interactive_control"
    if kind in {"text", "textblock", "label", "static"}:
        return "text"
    return "ui_control" if element.source == "uia" else "text"


def build_screen_model(snapshot) -> dict[str, Any]:
    """Build a versioned, JSON-serializable model while preserving raw evidence."""
    raw_elements = list(snapshot.elements)
    canonical: list[dict[str, Any]] = []
    uia_by_text: dict[str, list[dict[str, Any]]] = {}

    # UIA usually provides richer control bounds; retain OCR as supporting
    # evidence when the same text is located inside that control.
    for item in raw_elements:
        box = _bounds(item)
        norm_text = _normalise_text(item.text)
        center_x = box["x"] + box["width"] / 2
        center_y = box["y"] + box["height"] / 2
        duplicate = None
        if item.source == "ocr" and norm_text:
            for candidate in uia_by_text.get(norm_text, []):
                if _contains(candidate["bounds"], center_x, center_y, padding=3):
                    duplicate = candidate
                    break

        if duplicate is not None:
            duplicate["evidence"].append({
                "id": item.element_id,
                "source": item.source,
                "text": item.text,
                "confidence": round(float(item.confidence), 3),
            })
            duplicate["sources"] = sorted(set(duplicate["sources"] + [item.source]))
            duplicate["confidence"] = max(duplicate["confidence"], round(float(item.confidence), 3))
            continue

        width = max(1, snapshot.screen_width)
        height = max(1, snapshot.screen_height)
        obj = {
            "id": f"screen_{len(canonical):04d}",
            "role": _role(item),
            "element_type": item.element_type,
            "text": item.text,
            "bounds": box,
            "center": {"x": round(center_x, 1), "y": round(center_y, 1)},
            "normalized_bounds": {
                "x": round(box["x"] / width, 5),
                "y": round(box["y"] / height, 5),
                "width": round(box["width"] / width, 5),
                "height": round(box["height"] / height, 5),
            },
            "confidence": round(float(item.confidence), 3),
            "clickable": bool(item.clickable),
            "sources": [item.source],
            "evidence": [{
                "id": item.element_id,
                "source": item.source,
                "text": item.text,
                "confidence": round(float(item.confidence), 3),
            }],
            "relationships": [],
        }
        canonical.append(obj)
        if item.source == "uia" and norm_text:
            uia_by_text.setdefault(norm_text, []).append(obj)

    # A nearby OCR text region can be a label for an input. This is only a
    # geometric candidate; it is explicitly marked as inferred, not observed.
    inputs = [obj for obj in canonical if obj["role"] == "input"]
    labels = [obj for obj in canonical if obj["role"] == "text" and obj["text"].strip()]
    for control in inputs:
        cb = control["bounds"]
        candidates = []
        for label in labels:
            lb = label["bounds"]
            vertical_overlap = min(cb["y"] + cb["height"], lb["y"] + lb["height"]) - max(cb["y"], lb["y"])
            horizontal_gap = cb["x"] - (lb["x"] + lb["width"])
            above_gap = cb["y"] - (lb["y"] + lb["height"])
            if horizontal_gap >= -12 and horizontal_gap <= 180 and vertical_overlap > 0:
                distance = max(0, horizontal_gap) + abs((lb["y"] + lb["height"] / 2) - (cb["y"] + cb["height"] / 2))
                candidates.append((distance, label, "left_of"))
            elif above_gap >= -8 and above_gap <= 70 and lb["x"] < cb["x"] + cb["width"] and lb["x"] + lb["width"] > cb["x"]:
                distance = max(0, above_gap) + abs((lb["x"] + lb["width"] / 2) - (cb["x"] + cb["width"] / 2))
                candidates.append((distance, label, "above"))
        if candidates:
            distance, label, position = min(candidates, key=lambda value: value[0])
            confidence = max(0.35, round(1.0 - distance / 300.0, 2))
            control["relationships"].append({
                "type": "candidate_label",
                "target_id": label["id"],
                "confidence": confidence,
                "basis": "spatial_heuristic",
                "position": position,
                "status": "inferred",
            })

    by_role = Counter(obj["role"] for obj in canonical)
    by_source = Counter(source for obj in canonical for source in obj["sources"])
    summary = {
        "raw_observation_count": len(raw_elements),
        "canonical_element_count": len(canonical),
        "interactive_count": sum(1 for obj in canonical if obj["clickable"]),
        "text_count": sum(1 for obj in canonical if obj["role"] == "text"),
        "input_count": sum(1 for obj in canonical if obj["role"] == "input"),
        "roles": dict(sorted(by_role.items())),
        "sources": dict(sorted(by_source.items())),
        "inferred_relationship_count": sum(len(obj["relationships"]) for obj in canonical),
    }

    return {
        "schema": {"name": SCHEMA_NAME, "version": SCHEMA_VERSION},
        "capture": {
            "captured_at": snapshot.captured_at,
            "screen": {"width": snapshot.screen_width, "height": snapshot.screen_height},
            "active_window": snapshot.active_window,
            "changed_percent": round(float(snapshot.changed_percent), 2),
        },
        "summary": summary,
        "elements": canonical,
        "warnings": list(snapshot.notes),
        "interpretation_policy": {
            "observations_are_evidence": True,
            "relationships_are_inferences": True,
            "automatic_actions_permitted": False,
        },
    }


def concise_model_summary(model: dict[str, Any], limit: int = 60) -> str:
    """Human/LLM-friendly compact view; the full model remains available."""
    capture = model["capture"]
    summary = model["summary"]
    lines = [
        f"Active window: {capture['active_window']}",
        f"Screen: {capture['screen']['width']}x{capture['screen']['height']}",
        f"Elements: {summary['canonical_element_count']} canonical from {summary['raw_observation_count']} raw observations",
        f"Interactive: {summary['interactive_count']}; text: {summary['text_count']}; inputs: {summary['input_count']}",
    ]
    for element in model["elements"][:limit]:
        box = element["bounds"]
        lines.append(
            f"[{element['id']}] {element['role']} ({element['element_type']}): "
            f"{element['text'][:120]!r} at ({box['x']},{box['y']},{box['width']},{box['height']}); "
            f"sources={','.join(element['sources'])}; confidence={element['confidence']:.2f}"
        )
        for relation in element["relationships"]:
            lines.append(
                f"  inferred {relation['type']} -> {relation['target_id']} "
                f"(confidence={relation['confidence']:.2f}, basis={relation['basis']})"
            )
    if len(model["elements"]) > limit:
        lines.append(f"... {len(model['elements']) - limit} more elements omitted")
    if model["warnings"]:
        lines.append("Warnings: " + "; ".join(model["warnings"][:5]))
    return "\n".join(lines)
