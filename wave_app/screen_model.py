"""Build a concise, evidence-preserving semantic model from screen observations."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

SCHEMA_NAME = "wave.screen_model"
SCHEMA_VERSION = "1.2"

_ACTION_TYPES = {
    "button", "hyperlink", "tabitem", "menuitem", "checkbox",
    "radiobutton", "togglebutton", "splitbutton", "listitem",
    "treeitem", "slider", "spinner", "scrollbar",
}
_INPUT_TYPES = {"edit", "combobox"}
_TEXT_TYPES = {"text", "textblock", "label", "static", "document"}
_CONTAINER_TYPES = {"window", "pane", "group", "tab", "toolbar", "menu", "list", "tree", "table"}


def _normalise_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").casefold()).strip()


def _is_notepad_window(window: dict[str, Any]) -> bool:
    """Recognize Notepad even when Windows omits its executable name.

    Prefer executable identity. Packaged builds may expose the foreground
    window through ApplicationFrameHost, or provide no process image name.
    In those cases require the distinctive Notepad title suffix.
    """
    process_name = str(window.get("process_name") or "").casefold().strip()
    if process_name in {"notepad.exe", "notepadapp.exe"}:
        return True
    if process_name not in {"", "applicationframehost.exe"}:
        return False
    title = " ".join(str(window.get("title") or "").split())
    return bool(re.search(r"(?:^|[-–—]\s*)notepad(?:$|\s|\()", title, re.IGNORECASE))


def _bounds(element) -> dict[str, int]:
    x, y, width, height = element.bounds
    return {"x": int(x), "y": int(y), "width": int(width), "height": int(height)}


def _contains(bounds: dict[str, int], x: float, y: float, padding: int = 0) -> bool:
    return (
        bounds["x"] - padding <= x <= bounds["x"] + bounds["width"] + padding
        and bounds["y"] - padding <= y <= bounds["y"] + bounds["height"] + padding
    )


def _role(element) -> str:
    kind = (element.element_type or "").casefold().replace(" ", "")
    if element.clickable or kind in _ACTION_TYPES:
        return "interactive_control"
    if kind in _INPUT_TYPES:
        return "input"
    if kind in _TEXT_TYPES:
        return "text"
    if kind in _CONTAINER_TYPES:
        return "container"
    return "ui_control" if element.source == "uia" else "text"


def _element_evidence(item) -> dict[str, Any]:
    return {
        "id": item.element_id,
        "source": item.source,
        "text": item.text,
        "confidence": round(max(0.0, min(1.0, float(item.confidence))), 3),
        "window_title": str(getattr(item, "window_title", "") or ""),
        "process_name": str(getattr(item, "process_name", "") or ""),
    }


def _screen_interpretation(capture: dict[str, Any], summary: dict[str, Any],
                           elements: list[dict[str, Any]], warnings: list[str]) -> dict[str, Any]:
    if any(str(item.get("element_type") or "").casefold() == "document_canvas" for item in elements):
        screen_kind = "document_editor"
        description = f"{capture['active_window']} contains a semantic document-canvas region"
    elif summary["input_count"]:
        screen_kind = "form"
        description = (
            f"{capture['active_window']} appears to contain a form with "
            f"{summary['input_count']} input field(s)"
        )
    elif summary["interactive_count"]:
        screen_kind = "interactive_application"
        description = (
            f"{capture['active_window']} contains "
            f"{summary['actionable_count']} actionable control(s)"
        )
    elif summary["text_count"]:
        screen_kind = "text_content"
        description = f"{capture['active_window']} mainly contains visible text"
    else:
        screen_kind = "unknown"
        description = f"Visible content in {capture['active_window']} could not be classified"

    primary = []
    elements_by_id = {element["id"]: element for element in elements}
    for element in elements:
        if not element["actionable"]:
            continue
        display_label = element["text"].strip()
        label_is_inferred = False
        if not display_label:
            for relation in element["relationships"]:
                target = elements_by_id.get(relation["target_id"])
                if target and target["text"].strip():
                    display_label = target["text"].strip()
                    label_is_inferred = True
                    break
        if not display_label and element["role"] == "input" and str(element.get("element_type") or "").casefold() == "edit":
            display_label = "Editable text area"
        if not display_label:
            display_label = "(unlabelled)"
        if label_is_inferred:
            display_label += " (inferred)"
        primary.append({
            "id": element["id"],
            "role": element["role"],
            "label": display_label[:100],
            "label_is_inferred": label_is_inferred,
            "bounds": element["bounds"],
            "confidence": element["confidence"],
        })
        if len(primary) >= 12:
            break

    visible_text = []
    seen_text = set()
    for element in elements:
        if element["role"] != "text" or not element["text"].strip():
            continue
        key = _normalise_text(element["text"])
        if not key or key in seen_text:
            continue
        seen_text.add(key)
        visible_text.append(element["text"][:100])
        if len(visible_text) >= 10:
            break

    uncertainties = list(warnings[:5])
    inferred_count = summary["inferred_relationship_count"]
    if inferred_count:
        uncertainties.append(
            f"{inferred_count} label relationship(s) are spatial guesses, not verified associations"
        )
    if not summary["sources"].get("uia"):
        uncertainties.append("UI Automation supplied no controls; interpretation relies on OCR")
    if not summary["sources"].get("ocr"):
        uncertainties.append("OCR supplied no text regions")

    return {
        "screen_kind": screen_kind,
        "description": description,
        "primary_elements": primary,
        "visible_text": visible_text,
        "uncertainties": uncertainties,
    }


def build_screen_model(snapshot) -> dict[str, Any]:
    """Normalize observations without deleting or overstating the original evidence."""
    raw_elements = list(snapshot.elements)
    canonical: list[dict[str, Any]] = []
    uia_by_text: dict[str, list[dict[str, Any]]] = {}

    # Process UIA first so an OCR match can enrich, rather than replace, a control.
    ordered = sorted(
        enumerate(raw_elements),
        key=lambda pair: (0 if pair[1].source == "uia" else 1 if pair[1].source == "ocr" else 2, pair[0]),
    )

    width = max(1, int(snapshot.screen_width))
    height = max(1, int(snapshot.screen_height))

    for _, item in ordered:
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
            duplicate["evidence"].append(_element_evidence(item))
            duplicate["sources"] = sorted(set(duplicate["sources"] + [item.source]))
            duplicate["confidence"] = max(
                duplicate["confidence"], _element_evidence(item)["confidence"]
            )
            continue

        role = _role(item)
        confidence = _element_evidence(item)["confidence"]
        obj = {
            "id": f"screen_{len(canonical):04d}",
            "role": role,
            "element_type": item.element_type,
            "text": item.text,
            "window_title": str(getattr(item, "window_title", "") or ""),
            "process_name": str(getattr(item, "process_name", "") or ""),
            "parent": str(getattr(item, "parent", "") or ""),
            "bounds": box,
            "center": {"x": round(center_x, 1), "y": round(center_y, 1)},
            "normalized_bounds": {
                "x": round(box["x"] / width, 5),
                "y": round(box["y"] / height, 5),
                "width": round(box["width"] / width, 5),
                "height": round(box["height"] / height, 5),
            },
            "confidence": confidence,
            "clickable": bool(item.clickable),
            "actionable": role in {"interactive_control", "input"},
            "sources": [item.source],
            "evidence": [_element_evidence(item)],
            "relationships": [],
        }
        canonical.append(obj)
        if item.source == "uia" and norm_text:
            uia_by_text.setdefault(norm_text, []).append(obj)

    # Associate nearby OCR text with an input only when geometry is reasonably close.
    inputs = [obj for obj in canonical if obj["role"] == "input"]
    labels = [obj for obj in canonical if obj["role"] == "text" and obj["text"].strip()]
    for control in inputs:
        cb = control["bounds"]
        candidates = []
        for label in labels:
            lb = label["bounds"]
            vertical_overlap = min(
                cb["y"] + cb["height"], lb["y"] + lb["height"]
            ) - max(cb["y"], lb["y"])
            horizontal_gap = cb["x"] - (lb["x"] + lb["width"])
            above_gap = cb["y"] - (lb["y"] + lb["height"])
            if 0 <= horizontal_gap <= 120 and vertical_overlap > 0:
                distance = horizontal_gap + abs(
                    (lb["y"] + lb["height"] / 2) - (cb["y"] + cb["height"] / 2)
                )
                candidates.append((distance, label, "left_of"))
            elif 0 <= above_gap <= 55 and lb["x"] < cb["x"] + cb["width"] and lb["x"] + lb["width"] > cb["x"]:
                distance = above_gap + abs(
                    (lb["x"] + lb["width"] / 2) - (cb["x"] + cb["width"] / 2)
                )
                candidates.append((distance, label, "above"))

        if candidates:
            distance, label, position = min(candidates, key=lambda value: value[0])
            confidence = round(max(0.0, 1.0 - distance / 180.0), 2)
            if confidence >= 0.55:
                control["relationships"].append({
                    "type": "candidate_label",
                    "target_id": label["id"],
                    "confidence": confidence,
                    "basis": "spatial_heuristic",
                    "position": position,
                    "status": "inferred",
                })

    # OCR may read the application caption (for example "Untitled") as if
    # it were document content. Keep that observation for diagnostics, but do
    # not expose text in the foreground title-bar strip as a task target.
    foreground_window = next(
        (
            item for item in (getattr(snapshot, "application_windows", []) or [])
            if item.get("foreground")
        ),
        None,
    )
    window_box = (foreground_window or {}).get("bounds") or {}
    if all(type(window_box.get(key)) is int for key in ("x", "y", "width", "height")):
        title_bar_bottom = window_box["y"] + min(48, max(28, window_box["height"] // 12))
        for element in canonical:
            if element.get("sources") != ["ocr"]:
                continue
            box = element["bounds"]
            center_x = box["x"] + box["width"] / 2
            center_y = box["y"] + box["height"] / 2
            if (
                window_box["x"] <= center_x <= window_box["x"] + window_box["width"]
                and window_box["y"] <= center_y <= title_bar_bottom
            ):
                element["role"] = "chrome_text"
                element["actionable"] = False

    # A verified Notepad process has a known document-canvas region even when
    # its accessibility provider exposes no Edit/Document control. This is an
    # application profile, not a generic guess that every window is editable.
    foreground_windows = [
        item for item in (getattr(snapshot, "application_windows", []) or [])
        if item.get("foreground") and _is_notepad_window(item)
    ]
    if foreground_windows and not any(
        item.get("role") == "input"
        and str(item.get("element_type") or "").casefold() in {"edit", "document"}
        and any(evidence.get("source") == "uia" for evidence in item.get("evidence", []))
        for item in canonical
    ):
        client = foreground_windows[0].get("client_bounds") or {}
        if all(type(client.get(key)) is int for key in ("x", "y", "width", "height")):
            # Keep the target away from the top command/tab chrome and window edges.
            inset_top = min(88, max(32, client["height"] // 5))
            canvas = {
                "x": client["x"] + 6,
                "y": client["y"] + inset_top,
                "width": max(0, client["width"] - 12),
                "height": max(0, client["height"] - inset_top - 6),
            }
            if canvas["width"] >= 120 and canvas["height"] >= 80:
                center_x = canvas["x"] + canvas["width"] / 2
                center_y = canvas["y"] + canvas["height"] / 2
                canonical.append({
                    "id": f"screen_{len(canonical):04d}",
                    "role": "input",
                    "element_type": "document_canvas",
                    "text": "Notepad document canvas",
                    "bounds": canvas,
                    "center": {"x": round(center_x, 1), "y": round(center_y, 1)},
                    "normalized_bounds": {
                        "x": round(canvas["x"] / width, 5),
                        "y": round(canvas["y"] / height, 5),
                        "width": round(canvas["width"] / width, 5),
                        "height": round(canvas["height"] / height, 5),
                    },
                    "confidence": 0.92,
                    "clickable": False,
                    "actionable": True,
                    "sources": ["app_profile"],
                    "evidence": [{
                        "id": "profile_notepad_document_canvas",
                        "source": "app_profile",
                        "text": "Notepad document canvas",
                        "confidence": 0.92,
                    }],
                    "relationships": [],
                })

    by_role = Counter(obj["role"] for obj in canonical)
    by_source = Counter(source for obj in canonical for source in obj["sources"])
    summary = {
        "raw_observation_count": len(raw_elements),
        "canonical_element_count": len(canonical),
        "interactive_count": sum(1 for obj in canonical if obj["role"] == "interactive_control"),
        "actionable_count": sum(1 for obj in canonical if obj["actionable"]),
        "text_count": sum(1 for obj in canonical if obj["role"] == "text"),
        "input_count": sum(1 for obj in canonical if obj["role"] == "input"),
        "container_count": sum(1 for obj in canonical if obj["role"] == "container"),
        "roles": dict(sorted(by_role.items())),
        "sources": dict(sorted(by_source.items())),
        "inferred_relationship_count": sum(len(obj["relationships"]) for obj in canonical),
    }
    capture = {
        "captured_at": snapshot.captured_at,
        "screen": {"width": snapshot.screen_width, "height": snapshot.screen_height},
        "active_window": snapshot.active_window,
        "application_windows": list(getattr(snapshot, "application_windows", []) or []),
        "changed_percent": round(float(snapshot.changed_percent), 2),
    }
    warnings = list(snapshot.notes)
    interpretation = _screen_interpretation(capture, summary, canonical, warnings)
    # Graph window nodes, observed controls and evidence-labelled relationships.
    graph_nodes = []
    graph_edges = []
    window_ids = {}
    for index, window in enumerate(capture["application_windows"]):
        title = " ".join(str(window.get("title") or "").split())
        if not title:
            continue
        node_id = f"window_{index:03d}"
        window_ids[title.casefold()] = node_id
        graph_nodes.append({"id": node_id, "type": "window", "label": title,
            "process_name": str(window.get("process_name") or ""),
            "foreground": bool(window.get("foreground")), "bounds": window.get("bounds") or {}})
    containers = [item for item in canonical if item.get("role") == "container"]
    foreground_window = next((item for item in capture["application_windows"] if item.get("foreground")), {})
    foreground_bounds = foreground_window.get("bounds") or {}
    for item in canonical:
        graph_nodes.append({"id": item["id"], "type": item["role"],
            "label": str(item.get("text") or "")[:160],
            "element_type": str(item.get("element_type") or ""),
            "bounds": item["bounds"], "sources": list(item.get("sources") or []),
            "actionable": bool(item.get("actionable"))})
        parent_title = str(item.get("parent") or item.get("window_title") or "").casefold()
        parent_node = window_ids.get(parent_title)
        if parent_node:
            graph_edges.append({"source": parent_node, "target": item["id"],
                "type": "observed_in_window", "confidence": 1.0,
                "basis": "uia_window_provenance"})
        elif item.get("sources") == ["ocr"] and all(type(foreground_bounds.get(key)) is int for key in ("x", "y", "width", "height")):
            box_for_window = item["bounds"]
            cx = box_for_window["x"] + box_for_window["width"] / 2
            cy = box_for_window["y"] + box_for_window["height"] / 2
            if (foreground_bounds["x"] <= cx <= foreground_bounds["x"] + foreground_bounds["width"]
                    and foreground_bounds["y"] <= cy <= foreground_bounds["y"] + foreground_bounds["height"]):
                foreground_node = window_ids.get(str(foreground_window.get("title") or "").casefold())
                if foreground_node:
                    graph_edges.append({"source": foreground_node, "target": item["id"],
                        "type": "screen_observation_in_window", "confidence": 0.7,
                        "basis": "foreground_window_geometry", "status": "inferred"})
        box = item["bounds"]
        area = max(1, box["width"] * box["height"])
        possible = []
        for container in containers:
            if container["id"] == item["id"]:
                continue
            cb = container["bounds"]
            inside = (cb["x"] <= box["x"] and cb["y"] <= box["y"]
                and cb["x"] + cb["width"] >= box["x"] + box["width"]
                and cb["y"] + cb["height"] >= box["y"] + box["height"])
            if inside and cb["width"] * cb["height"] > area:
                possible.append((cb["width"] * cb["height"], container))
        if possible:
            _, container = min(possible, key=lambda pair: pair[0])
            graph_edges.append({"source": container["id"], "target": item["id"],
                "type": "spatially_contained", "confidence": 0.65,
                "basis": "geometry_heuristic", "status": "inferred"})
        for relation in item.get("relationships") or []:
            graph_edges.append({"source": item["id"], "target": relation["target_id"],
                "type": relation["type"], "confidence": relation["confidence"],
                "basis": relation.get("basis", "spatial_heuristic"),
                "status": relation.get("status", "inferred")})
    screen_graph = {"schema_version": "1.0", "nodes": graph_nodes, "edges": graph_edges}

    return {
        "schema": {"name": SCHEMA_NAME, "version": SCHEMA_VERSION},
        "capture": capture,
        "summary": summary,
        "interpretation": interpretation,
        "elements": canonical,
        "screen_graph": screen_graph,
        "warnings": warnings,
        "interpretation_policy": {
            "observations_are_evidence": True,
            "relationships_are_inferences": True,
            "automatic_actions_permitted": False,
        },
    }


def concise_model_summary(model: dict[str, Any], max_primary: int = 8) -> str:
    """Return a compact screen briefing for a person or downstream model."""
    capture = model["capture"]
    summary = model["summary"]
    interpretation = model["interpretation"]
    lines = [
        interpretation["description"] + ".",
        f"Window: {capture['active_window']} | Screen: {capture['screen']['width']}x{capture['screen']['height']}",
        "Open application windows: " + ", ".join(
            f"{item.get('title', 'Untitled')}" + (" (foreground)" if item.get("foreground") else " (background)")
            for item in (capture.get("application_windows") or [])[:12]
        ),
        (
            f"Detected: {summary['canonical_element_count']} elements "
            f"({summary['interactive_count']} actionable, {summary['input_count']} inputs, "
            f"{summary['text_count']} text regions)"
        ),
    ]

    primary = interpretation["primary_elements"][:max_primary]
    if primary:
        lines.append("Actionable elements:")
        for item in primary:
            box = item["bounds"]
            label = item["label"] or "(unlabelled)"
            lines.append(
                f"- {item['id']} {item['role']}: {label} "
                f"at ({box['x']},{box['y']},{box['width']},{box['height']})"
            )

    if interpretation["visible_text"]:
        lines.append("Other visible text: " + " | ".join(interpretation["visible_text"][:6]))

    inferred = []
    for element in model["elements"]:
        for relation in element["relationships"]:
            inferred.append(
                f"{element['id']} may be labelled by {relation['target_id']} "
                f"(confidence {relation['confidence']:.2f})"
            )
    if inferred:
        lines.append("Unverified spatial associations: " + "; ".join(inferred[:4]))

    if interpretation["uncertainties"]:
        lines.append("Caveats: " + "; ".join(interpretation["uncertainties"][:3]))
    return "\n".join(lines)
