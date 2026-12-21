"""LangGraph orchestration for WAVE's screen-grounded desktop agent.

The graph coordinates reasoning only. It never performs desktop I/O. The existing
ScreenTransitionManager owns workflow progression, and ActionExecutor remains the
only component allowed to send input to Windows.
"""
from __future__ import annotations

import logging
import re
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from wave_app.task_interpreter import (
    concise_screen_summary,
    decompose_task,
    visible_target_inventory,
)
from wave_app.task_planner import build_task_plan
from wave_app.worker_agents import (
    resolve_keyboard_action,
    resolve_pointer_action,
    resolve_text_entry_action,
)

logger = logging.getLogger(__name__)

_GROUNDABLE_OPERATIONS = {"click", "double_click", "right_click"}
_MAX_GROUNDING_REPAIRS = 1


class WaveAgentState(TypedDict, total=False):
    config: Any
    instruction: str
    screen_model: dict[str, Any]
    frame_bgr: Any
    completed_steps: list[dict[str, Any]]
    remaining_actions: list[dict[str, Any]]
    fallback_actions: list[dict[str, Any]]
    is_replan: bool
    mode: str
    result: dict[str, Any]
    screen_summary: str
    screen_context: str
    grounding_feedback: str
    grounding_attempts: int
    clickable_screen_model: dict[str, Any]
    text_entry_screen_model: dict[str, Any]
    worker_feedback: str
    worker_report: dict[str, Any]
    trace: list[dict[str, Any]]
    fatal_error: str
    memory_context: str


def _trace(state: WaveAgentState, node: str, status: str, detail: str = "") -> list[dict[str, Any]]:
    entries = list(state.get("trace") or [])
    entries.append({"node": node, "status": status, "detail": str(detail)[:300]})
    return entries[-20:]


def observe_node(state: WaveAgentState) -> dict[str, Any]:
    """Validate that the graph received a real, structured screen observation."""
    model = state.get("screen_model") or {}
    capture = model.get("capture") or {}
    schema = model.get("schema") or {}
    if (
        schema.get("name") != "wave.screen_model"
        or schema.get("version") not in {"1.1", "1.2"}
        or not isinstance(model.get("elements"), list)
    ):
        error = "The agent graph requires a valid Screen Model v1.1 or v1.2 with an elements list."
        return {"fatal_error": error, "trace": _trace(state, "observe", "rejected", error)}
    return {
        "trace": _trace(
            state, "observe", "ok",
            f"window={capture.get('active_window', 'Unknown')}; elements={len(model['elements'])}",
        )
    }


def screen_analyst_node(state: WaveAgentState) -> dict[str, Any]:
    """Specialist worker: turn raw Screen Model evidence into concise UI context."""
    model = state["screen_model"]
    capture = model.get("capture") or {}
    interpretation = model.get("interpretation") or {}
    inventory = visible_target_inventory(model)
    summary = concise_screen_summary(model)
    graph = model.get("screen_graph") or {}
    graph_edges = list(graph.get("edges") or [])
    report = {
        "foreground_window": capture.get("active_window", "Unknown"),
        "screen_kind": interpretation.get("screen_kind", "unknown"),
        "visible_target_count": len(inventory),
        "actionable_target_count": sum(1 for item in inventory if item.get("actionable")),
        "application_windows": [
            {"title": str(item.get("title") or "")[:100], "foreground": bool(item.get("foreground"))}
            for item in (capture.get("application_windows") or [])[:8]
        ],
        "screen_graph": {
            "node_count": len(graph.get("nodes") or []),
            "edge_count": len(graph_edges),
            "edge_types": sorted({str(edge.get("type") or "") for edge in graph_edges}),
            "relationship_examples": [
                {"source": edge.get("source"), "target": edge.get("target"),
                 "type": edge.get("type"), "basis": edge.get("basis"),
                 "status": edge.get("status", "observed")}
                for edge in graph_edges[:8]
            ],
        },
        "target_examples": [
            {"label": item["label"][:100], "role": item["role"], "actionable": item["actionable"]}
            for item in inventory[:18]
        ],
        "uncertainties": [str(item)[:180] for item in (interpretation.get("uncertainties") or [])[:6]],
    }
    import json
    context = json.dumps(report, ensure_ascii=False, separators=(",", ":"))[:2200]
    return {
        "screen_summary": summary,
        "screen_context": context,
        "trace": _trace(
            state, "screen_analyst", "ok",
            f"targets={len(inventory)}; actionable={report['actionable_target_count']}",
        ),
    }


def supervisor_node(state: WaveAgentState) -> dict[str, Any]:
    """Ask the existing Groq/local supervisor for one next semantic action."""
    try:
        result = decompose_task(
            state["config"],
            state["instruction"],
            state["screen_model"],
            state.get("frame_bgr"),
            completed_steps=state.get("completed_steps"),
            remaining_actions=state.get("remaining_actions"),
            fallback_actions=state.get("fallback_actions"),
            is_replan=bool(state.get("is_replan")),
            grounding_feedback=state.get("grounding_feedback", ""),
            screen_context=(state.get("screen_context", "") + "\n" + state.get("memory_context", "")).strip(),
        )
    except Exception as exc:
        logger.exception("LangGraph supervisor node failed")
        result = {
            "source": "unavailable",
            "goal_summary": state["instruction"],
            "actions": [],
            "warning": f"Supervisor failed: {exc}",
            "goal_complete": False,
        }
    actions = result.get("actions") or []
    detail = "goal_complete" if result.get("goal_complete") else (
        actions[0].get("operation", "unknown") if actions else result.get("warning", "no action")
    )
    return {
        "result": result,
        "trace": _trace(state, "supervisor", result.get("source", "unknown"), detail),
    }


def click_target_worker_node(state: WaveAgentState) -> dict[str, Any]:
    """Resolve one approved pointer-action type using current screen evidence."""
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    if not actions or result.get("goal_complete") or result.get("deferred"):
        return {
            "worker_feedback": "",
            "worker_report": {"status": "skipped", "reason": "No click action to resolve."},
            "trace": _trace(state, "click_target_worker", "skipped", "No executable click proposal."),
        }

    action = dict(actions[0])
    outcome = resolve_pointer_action(action, state["instruction"], state["screen_model"])
    if outcome.get("status") != "resolved":
        feedback = (
            "The proposed pointer action is not grounded by the Pointer Worker. "
            + str(outcome.get("reason") or "The target is not safely clickable.")
            + " OCR text may be used as a coordinate target when its exact visible label is observed. "
            "Do not claim that OCR proves semantic clickability."
        )
        return {
            "worker_feedback": feedback,
            "worker_report": {
                "status": "blocked",
                "candidate_count": int(outcome.get("candidate_count") or 0),
                "reason": str(outcome.get("reason") or "")[:500],
            },
            "trace": _trace(state, "click_target_worker", "rejected", feedback),
        }

    action = dict(outcome.get("action") or action)
    if outcome.get("target_label"):
        action["target"] = outcome["target_label"]
        action["target_phrase"] = outcome["target_label"]
    result["actions"] = [action]
    report = {
        "status": "resolved",
        "candidate_count": int(outcome.get("candidate_count") or 0),
        "target_element_id": outcome.get("target_element_id", ""),
        "target_label": outcome.get("target_label", ""),
        "target_role": outcome.get("target_role", ""),
        "operation": action.get("operation"),
        "direction": action.get("direction", ""),
        "amount": action.get("amount", 0),
    }
    update = {
        "result": result,
        "worker_feedback": "",
        "worker_report": report,
        "trace": _trace(
            state, "click_target_worker", "resolved",
            (
                f"{report['operation']} {report['target_role']} '{report['target_label']}' "
                f"from {report['candidate_count']} actionable candidates"
                if report.get("target_label") else
                f"scroll {report.get('direction')} by {report.get('amount')} wheel units"
            ),
        ),
    }
    if outcome.get("screen_model") is not None:
        update["clickable_screen_model"] = outcome["screen_model"]
    return update



def text_entry_worker_node(state: WaveAgentState) -> dict[str, Any]:
    """Resolve exact text and editable target without performing desktop I/O."""
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    if not actions or result.get("goal_complete") or result.get("deferred"):
        return {
            "worker_feedback": "",
            "worker_report": {"status": "skipped", "reason": "No text-entry action to resolve."},
            "trace": _trace(state, "text_entry_worker", "skipped", "No typing proposal."),
        }
    action = dict(actions[0])
    outcome = resolve_text_entry_action(action, state["screen_model"])
    if outcome.get("status") != "resolved":
        feedback = "The proposed text-entry action is not grounded by the Text Entry Worker. " + str(
            outcome.get("reason") or "The editable target could not be resolved."
        )
        return {
            "worker_feedback": feedback,
            "worker_report": {
                "status": "blocked",
                "candidate_count": int(outcome.get("candidate_count") or 0),
                "reason": str(outcome.get("reason") or "")[:500],
            },
            "trace": _trace(state, "text_entry_worker", "rejected", feedback),
        }

    normalized = dict(outcome.get("action") or action)
    result["actions"] = [normalized]
    report = {
        "status": "resolved",
        "candidate_count": int(outcome.get("candidate_count") or 0),
        "target_element_id": outcome.get("target_element_id", ""),
        "target_label": outcome.get("target_label", ""),
        "target_role": "input",
        "operation": normalized.get("operation"),
        "text_character_count": len(str(normalized.get("text_value") or "")),
    }
    return {
        "result": result,
        "worker_feedback": "",
        "worker_report": report,
        "text_entry_screen_model": outcome["screen_model"],
        "trace": _trace(state, "text_entry_worker", "resolved", f"{report['operation']} input '{report['target_label']}'"),
    }



def keyboard_action_worker_node(state: WaveAgentState) -> dict[str, Any]:
    """Validate a keypress against explicit user intent and the local allowlist."""
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    if not actions or result.get("goal_complete") or result.get("deferred"):
        return {
            "worker_feedback": "",
            "worker_report": {"status": "skipped", "reason": "No keyboard action to resolve."},
            "trace": _trace(state, "keyboard_worker", "skipped", "No keypress proposal."),
        }

    outcome = resolve_keyboard_action(dict(actions[0]), state["instruction"])
    if outcome.get("status") != "resolved":
        feedback = "The proposed keyboard action is not grounded by the Keyboard Worker. " + str(
            outcome.get("reason") or "The keypress could not be validated."
        )
        return {
            "worker_feedback": feedback,
            "worker_report": {"status": "blocked", "reason": str(outcome.get("reason") or "")[:500]},
            "trace": _trace(state, "keyboard_worker", "rejected", feedback),
        }

    normalized = dict(outcome["action"])
    result["actions"] = [normalized]
    report = {"status": "resolved", "operation": "press_key", "key": outcome["key"]}
    return {
        "result": result,
        "worker_feedback": "",
        "worker_report": report,
        "trace": _trace(state, "keyboard_worker", "resolved", f"press {outcome['key']}"),
    }



def ground_node(state: WaveAgentState) -> dict[str, Any]:
    """Preflight the proposed target against the exact current Screen Model."""
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    if state.get("worker_feedback"):
        return {
            "grounding_feedback": state["worker_feedback"],
            "trace": _trace(state, "ground", "rejected", state["worker_feedback"]),
        }

    if not actions or result.get("goal_complete") or result.get("deferred"):
        return {
            "grounding_feedback": "",
            "trace": _trace(state, "ground", "skipped", "No executable action to ground."),
        }

    action = actions[0]
    operation = action.get("operation")
    if operation == "app_profile_type":
        window_title = str(action.get("target_window_title") or action.get("target_phrase") or "").strip()
        if not window_title:
            feedback = "Coordinate typing requires the named application's window title."
            return {
                "grounding_feedback": feedback,
                "trace": _trace(state, "ground", "rejected", feedback),
            }
        return {
            "grounding_feedback": "",
            "trace": _trace(
                state, "ground", "not_required",
                f"app_profile_type bypasses semantic pointer/input grounding; executor will click the configured in-window coordinate for '{window_title}'",
            ),
        }

    if operation == "type_text":
        target = str(action.get("target_phrase") or action.get("target") or "").strip()
        value = str(action.get("text_value", action.get("value", "")) or "")
        instruction = f"type into {target} with {value}"
        screen = state.get("text_entry_screen_model") or state["screen_model"]
        try:
            plan = build_task_plan(instruction, screen)
        except Exception as exc:
            plan = {"status": "blocked", "blockers": [str(exc)]}
        if plan.get("status") == "ready_for_approval" and plan.get("steps"):
            return {
                "grounding_feedback": "",
                "trace": _trace(state, "ground", "ok", f"type_text target resolved as {plan['steps'][0].get('target_label', target)}"),
            }
        blockers = plan.get("blockers") or ["The editable target could not be resolved."]
        feedback = "Text entry is not grounded in the current Screen Model: " + "; ".join(
            str(item) for item in blockers
        )[:500]
        return {
            "grounding_feedback": feedback,
            "trace": _trace(state, "ground", "rejected", feedback),
        }

    if operation not in _GROUNDABLE_OPERATIONS:
        return {
            "grounding_feedback": "",
            "trace": _trace(state, "ground", "not_required", str(operation)),
        }

    target = str(action.get("target_phrase") or action.get("target") or "").strip()
    if not target:
        feedback = f"The proposed {operation} action has no target label."
        return {
            "grounding_feedback": feedback,
            "trace": _trace(state, "ground", "rejected", feedback),
        }

    instruction = f"{operation.replace('_', ' ')} {target}"

    try:
        plan = build_task_plan(
            instruction,
            state.get("clickable_screen_model") or state["screen_model"],
        )
    except Exception as exc:
        plan = {"status": "blocked", "blockers": [str(exc)]}

    if plan.get("status") == "ready_for_approval" and plan.get("steps"):
        return {
            "grounding_feedback": "",
            "trace": _trace(
                state, "ground", "ok",
                f"{operation} target resolved as {plan['steps'][0].get('target_label', target)}",
            ),
        }

    blockers = plan.get("blockers") or ["The target could not be resolved in the current Screen Model."]
    feedback = (
        f"The proposed target '{target}' for {operation} is not grounded in the current "
        f"Screen Model. Grounding details: {'; '.join(str(item) for item in blockers)[:500]}. "
        "Do not repeat this target unless new screen evidence supports it. Choose a different "
        "safe next action, request a fresh observation, or explain what is missing."
    )
    return {
        "grounding_feedback": feedback,
        "trace": _trace(state, "ground", "rejected", feedback),
    }


def recovery_supervisor_node(state: WaveAgentState) -> dict[str, Any]:
    """Give the supervisor one evidence-based opportunity to recover from bad grounding."""
    repaired = supervisor_node({
        **state,
        "grounding_attempts": int(state.get("grounding_attempts") or 0) + 1,
        "remaining_actions": state.get("remaining_actions") or (
            (state.get("result") or {}).get("actions") or []
        ),
    })
    return {
        **repaired,
        "grounding_attempts": int(state.get("grounding_attempts") or 0) + 1,
        "trace": _trace(
            {**state, **repaired}, "recovery", "attempted",
            "Requested a replacement action after local target-grounding failure.",
        ),
    }


def finalize_node(state: WaveAgentState) -> dict[str, Any]:
    """Attach an auditable orchestration trace to the supervisor result."""
    result = dict(state.get("result") or {})
    if state.get("worker_feedback"):
        result.update({
            "actions": [],
            "goal_complete": False,
            "warning": str(state["worker_feedback"])[:900],
        })
    result["agent_graph"] = {
        "framework": "langgraph",
        "trace": list(state.get("trace") or []),
        "grounding_attempts": int(state.get("grounding_attempts") or 0),
        "worker_report": dict(state.get("worker_report") or {}),
        "scope": "pointer_actions_text_entry_keyboard_and_scroll",
        "grounded": (
            not bool(state.get("grounding_feedback"))
            and not bool(state.get("worker_feedback"))
            and not bool(state.get("fatal_error"))
        ),
    }
    if state.get("fatal_error"):
        result.update({
            "source": "unavailable",
            "actions": [],
            "goal_complete": False,
            "warning": state["fatal_error"],
        })
    return {"result": result}


def _after_supervisor(state: WaveAgentState) -> str:
    result = state.get("result") or {}
    if not result.get("actions") or result.get("goal_complete") or result.get("deferred"):
        return "finalize"
    operation = str((result.get("actions") or [{}])[0].get("operation") or "")
    instruction = str(state.get("instruction") or "")
    # Coordinate-profile typing is a direct approved executor action. It must
    # bypass Pointer Worker and Text Entry Worker grounding, which require a
    # semantic visible control and reject app-profile coordinates by design.
    if operation == "app_profile_type":
        return "ground"
    if operation == "type_text":
        return "text_entry_worker"
    if operation == "press_key" or re.search(
        r"\b(?:press|hit|tap)\s+(?:the\s+)?[A-Za-z]+(?:\s*\+\s*[A-Za-z]+)*\b",
        instruction,
        re.IGNORECASE,
    ):
        return "keyboard_worker"
    return "click_target_worker"


def _after_observe(state: WaveAgentState) -> str:
    return "finalize" if state.get("fatal_error") else "screen_analyst"


def _after_ground(state: WaveAgentState) -> str:
    result = state.get("result") or {}
    if (
        state.get("grounding_feedback")
        and result.get("source") == "gemini_vision"
        and not result.get("deferred")
    ):
        if int(state.get("grounding_attempts") or 0) < _MAX_GROUNDING_REPAIRS:
            return "recovery_supervisor"
    return "finalize"


def _build_graph():
    graph = StateGraph(WaveAgentState)
    graph.add_node("observe", observe_node)
    graph.add_node("screen_analyst", screen_analyst_node)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("click_target_worker", click_target_worker_node)
    graph.add_node("text_entry_worker", text_entry_worker_node)
    graph.add_node("keyboard_worker", keyboard_action_worker_node)
    graph.add_node("ground", ground_node)
    graph.add_node("recovery_supervisor", recovery_supervisor_node)
    graph.add_node("finalize", finalize_node)

    graph.set_entry_point("observe")
    graph.add_conditional_edges("observe", _after_observe, {
        "screen_analyst": "screen_analyst",
        "finalize": "finalize",
    })
    graph.add_edge("screen_analyst", "supervisor")
    graph.add_conditional_edges("supervisor", _after_supervisor, {
        "click_target_worker": "click_target_worker",
        "text_entry_worker": "text_entry_worker",
        "ground": "ground",
        "keyboard_worker": "keyboard_worker",
        "finalize": "finalize",
    })
    graph.add_edge("click_target_worker", "ground")
    graph.add_edge("text_entry_worker", "ground")
    graph.add_edge("keyboard_worker", "ground")
    graph.add_conditional_edges("ground", _after_ground, {
        "recovery_supervisor": "recovery_supervisor",
        "finalize": "finalize",
    })
    graph.add_edge("recovery_supervisor", "click_target_worker")
    graph.add_edge("finalize", END)
    return graph.compile()


_AGENT_GRAPH = _build_graph()


def run_agent_graph(
    config: Any,
    instruction: str,
    screen_model: dict[str, Any],
    frame_bgr: Any = None,
    *,
    completed_steps: list[dict[str, Any]] | None = None,
    remaining_actions: list[dict[str, Any]] | None = None,
    fallback_actions: list[dict[str, Any]] | None = None,
    is_replan: bool = False,
    mode: str = "initial",
    memory_context: str = "",
) -> dict[str, Any]:
    """Run one complete observe-supervise-ground-recover graph invocation."""
    state: WaveAgentState = {
        "config": config,
        "instruction": instruction,
        "screen_model": screen_model,
        "frame_bgr": frame_bgr,
        "completed_steps": completed_steps or [],
        "remaining_actions": remaining_actions or [],
        "fallback_actions": fallback_actions or [],
        "is_replan": is_replan,
        "mode": mode,
        "memory_context": str(memory_context or "")[:1800],
        "grounding_attempts": 0,
        "trace": [],
    }
    final_state = _AGENT_GRAPH.invoke(state)
    return dict(final_state.get("result") or {
        "source": "unavailable",
        "goal_summary": instruction,
        "actions": [],
        "warning": "LangGraph completed without a supervisor result.",
        "goal_complete": False,
    })
