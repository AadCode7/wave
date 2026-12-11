"""LangGraph supervisor/worker orchestration for WAVE.

The graph coordinates reasoning only. Workers interpret and validate semantic
intent against the current Screen Model; they never perform desktop I/O.
ScreenTransitionManager owns progression and ActionExecutor remains the only
component allowed to send input to Windows.
"""
from __future__ import annotations

import json
import logging
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from wave_app.task_interpreter import concise_screen_summary, decompose_task, visible_target_inventory
from wave_app.task_planner import build_task_plan
from wave_app.worker_agents import (
    guard_screen, infer_worker_role, read_screen_with_gemini, validate_worker_action,
)

logger = logging.getLogger(__name__)

_GROUNDABLE_OPERATIONS = {"click", "double_click", "type_text"}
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
    worker_role: str
    worker_report: dict[str, Any]
    worker_blocker: str
    trace: list[dict[str, Any]]
    fatal_error: str


def _trace(state: WaveAgentState, node: str, status: str, detail: str = "") -> list[dict[str, Any]]:
    entries = list(state.get("trace") or [])
    entries.append({"node": node, "status": status, "detail": str(detail)[:300]})
    return entries[-24:]


def observe_node(state: WaveAgentState) -> dict[str, Any]:
    model = state.get("screen_model") or {}
    capture = model.get("capture") or {}
    schema = model.get("schema") or {}
    if (
        schema.get("name") != "wave.screen_model"
        or schema.get("version") != "1.1"
        or not isinstance(model.get("elements"), list)
        or not capture.get("captured_at")
    ):
        error = "The agent graph requires a valid Screen Model v1.1 with elements and a capture timestamp."
        return {"fatal_error": error, "trace": _trace(state, "observe", "rejected", error)}
    return {"trace": _trace(state, "observe", "ok",
        f"window={capture.get('active_window', 'Unknown')}; elements={len(model['elements'])}")}


def screen_analyst_node(state: WaveAgentState) -> dict[str, Any]:
    model = state["screen_model"]
    capture = model.get("capture") or {}
    interpretation = model.get("interpretation") or {}
    inventory = visible_target_inventory(model)
    report = {
        "foreground_window": capture.get("active_window", "Unknown"),
        "screen_kind": interpretation.get("screen_kind", "unknown"),
        "visible_target_count": len(inventory),
        "actionable_target_count": sum(1 for item in inventory if item.get("actionable")),
        "application_windows": [
            {"title": str(item.get("title") or "")[:100], "foreground": bool(item.get("foreground"))}
            for item in (capture.get("application_windows") or [])[:8]
        ],
        "target_examples": [
            {"label": item["label"][:100], "role": item["role"], "actionable": item["actionable"],
             "element_type": item.get("element_type", ""), "position": item.get("position", "")}
            for item in inventory[:22]
        ],
        "uncertainties": [str(item)[:180] for item in (interpretation.get("uncertainties") or [])[:6]],
    }
    context = json.dumps(report, ensure_ascii=False, separators=(",", ":"))[:2600]
    return {
        "screen_summary": concise_screen_summary(model),
        "screen_context": context,
        "trace": _trace(state, "screen_analyst", "ok",
            f"targets={len(inventory)}; actionable={report['actionable_target_count']}"),
    }


def supervisor_node(state: WaveAgentState) -> dict[str, Any]:
    try:
        result = decompose_task(
            state["config"], state["instruction"], state["screen_model"], state.get("frame_bgr"),
            completed_steps=state.get("completed_steps"),
            remaining_actions=state.get("remaining_actions"),
            fallback_actions=state.get("fallback_actions"),
            is_replan=bool(state.get("is_replan")),
            grounding_feedback=state.get("grounding_feedback", ""),
            screen_context=state.get("screen_context", ""),
        )
    except Exception as exc:
        logger.exception("LangGraph supervisor node failed")
        result = {"source": "unavailable", "goal_summary": state["instruction"], "actions": [],
                  "warning": f"Supervisor failed: {exc}", "goal_complete": False}
    actions = result.get("actions") or []
    requested_role = str(result.get("worker_role") or "")
    role = infer_worker_role(actions[0] if actions else None, requested_role)
    return {
        "result": result,
        "worker_role": role,
        "trace": _trace(state, "supervisor", result.get("source", "unknown"),
            f"delegate={role}; " + ("goal_complete" if result.get("goal_complete") else
            actions[0].get("operation", "no action") if actions else result.get("warning", "no action"))),
    }


def guard_node(state: WaveAgentState) -> dict[str, Any]:
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    action = actions[0] if actions else None
    blocker = guard_screen(state["screen_model"], action)
    if blocker:
        return {"worker_blocker": blocker,
                "trace": _trace(state, "guard", "blocked", blocker)}
    if state.get("worker_role") == "guard" and not action:
        detail = (result.get("warning") or
                  "Supervisor delegated a screen-state assessment to Guard; no desktop action was proposed.")
        return {"worker_blocker": detail,
                "worker_report": {"role": "guard", "status": "blocked", "reason": detail},
                "trace": _trace(state, "guard", "delegated", detail)}
    return {"worker_blocker": "",
            "trace": _trace(state, "guard", "ok", f"screen and delegated action allowed; worker={state.get('worker_role')}")}


def specialist_worker_node(state: WaveAgentState) -> dict[str, Any]:
    role = str(state.get("worker_role") or "guard")
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    if role == "reader" and not actions:
        report = read_screen_with_gemini(
            state.get("config"), state["instruction"], state["screen_model"], state.get("frame_bgr")
        )
        result["reader_report"] = report
        result["actions"] = []
        result["goal_complete"] = bool(report) and not report.startswith("Reader ")
        if not result["goal_complete"]:
            result["warning"] = report
        return {
            "result": result,
            "worker_report": {"role": "reader", "status": "completed" if result["goal_complete"] else "blocked"},
            "trace": _trace(state, "reader", "completed" if result["goal_complete"] else "blocked", report[:240]),
        }
    if not actions:
        if result.get("goal_complete") or result.get("deferred"):
            return {"worker_report": {"role": role, "status": "not_required"},
                    "trace": _trace(state, role, "skipped", "No action was delegated.")}
        blocker = result.get("warning") or "Supervisor did not provide a next action."
        return {"worker_blocker": blocker,
                "trace": _trace(state, role, "blocked", blocker)}
    prepared, blocker = validate_worker_action(role, actions[0], state["screen_model"])
    if blocker or prepared is None:
        message = blocker or f"{role} could not prepare the delegated action."
        return {"worker_blocker": message,
                "worker_report": {"role": role, "status": "blocked", "reason": message},
                "trace": _trace(state, role, "blocked", message)}
    result["actions"] = [prepared]
    result["worker_role"] = role
    report = {
        "role": role,
        "status": "prepared",
        "operation": prepared.get("operation"),
        "target": prepared.get("target_phrase") or prepared.get("target"),
        "target_element_id": prepared.get("worker_target_element_id"),
        "verification": "The action must be re-observed after execution; this worker does not claim success.",
    }
    return {"result": result, "worker_report": report, "worker_blocker": "",
            "trace": _trace(state, role, "prepared",
                f"{prepared.get('operation')} target={report['target']}")}


def ground_node(state: WaveAgentState) -> dict[str, Any]:
    result = dict(state.get("result") or {})
    actions = result.get("actions") or []
    if state.get("worker_blocker"):
        return {"grounding_feedback": state["worker_blocker"],
                "trace": _trace(state, "ground", "rejected", state["worker_blocker"])}
    if not actions or result.get("goal_complete") or result.get("deferred"):
        return {"grounding_feedback": "",
                "trace": _trace(state, "ground", "skipped", "No executable action to ground.")}
    action = actions[0]
    operation = action.get("operation")
    if operation not in _GROUNDABLE_OPERATIONS:
        return {"grounding_feedback": "",
                "trace": _trace(state, "ground", "not_required", str(operation))}
    target = str(action.get("target_phrase") or action.get("target") or "").strip()
    if not target:
        feedback = f"The proposed {operation} action has no target label."
        return {"grounding_feedback": feedback,
                "trace": _trace(state, "ground", "rejected", feedback)}
    instruction = f"{'double click' if operation == 'double_click' else 'type into' if operation == 'type_text' else 'click'} {target}"
    try:
        plan = build_task_plan(instruction, state["screen_model"])
    except Exception as exc:
        plan = {"status": "blocked", "blockers": [str(exc)]}
    if plan.get("status") == "ready_for_approval" and plan.get("steps"):
        return {"grounding_feedback": "",
                "trace": _trace(state, "ground", "ok",
                    f"{operation} target resolved as {plan['steps'][0].get('target_label', target)}")}
    blockers = plan.get("blockers") or ["The target could not be resolved in the current Screen Model."]
    feedback = (f"The proposed target '{target}' for {operation} is not grounded in the current Screen Model. "
        f"Grounding details: {'; '.join(str(item) for item in blockers)[:500]}. "
        "Do not repeat this target unless new screen evidence supports it. Choose a different safe action, "
        "request a fresh observation, or explain what is missing.")
    return {"grounding_feedback": feedback,
            "trace": _trace(state, "ground", "rejected", feedback)}


def recovery_supervisor_node(state: WaveAgentState) -> dict[str, Any]:
    repaired = supervisor_node({
        **state,
        "grounding_attempts": int(state.get("grounding_attempts") or 0) + 1,
        "remaining_actions": state.get("remaining_actions") or ((state.get("result") or {}).get("actions") or []),
    })
    return {
        **repaired,
        "grounding_attempts": int(state.get("grounding_attempts") or 0) + 1,
        "worker_blocker": "",
        "trace": _trace({**state, **repaired}, "recovery", "attempted",
            "Requested a replacement action after specialist or local target-grounding failure."),
    }


def finalize_node(state: WaveAgentState) -> dict[str, Any]:
    result = dict(state.get("result") or {})
    if state.get("worker_blocker"):
        result.update({"actions": [], "goal_complete": False,
                       "warning": state["worker_blocker"], "worker_status": "blocked"})
    if state.get("worker_report"):
        result["worker_report"] = dict(state["worker_report"])
    result["worker_role"] = state.get("worker_role", result.get("worker_role", ""))
    result["agent_graph"] = {
        "framework": "langgraph_supervisor_workers",
        "trace": list(state.get("trace") or []),
        "grounding_attempts": int(state.get("grounding_attempts") or 0),
        "grounded": not bool(state.get("grounding_feedback")) and not bool(state.get("fatal_error"))
            and not bool(state.get("worker_blocker")),
    }
    if state.get("fatal_error"):
        result.update({"source": "unavailable", "actions": [], "goal_complete": False,
                       "warning": state["fatal_error"]})
    return {"result": result}


def _after_observe(state: WaveAgentState) -> str:
    return "finalize" if state.get("fatal_error") else "screen_analyst"


def _after_supervisor(state: WaveAgentState) -> str:
    result = state.get("result") or {}
    return "finalize" if result.get("goal_complete") or result.get("deferred") else "guard"


def _worker_node(role: str):
    """Create a named LangGraph worker node with a role-specific dispatch boundary."""
    def run(state: WaveAgentState) -> dict[str, Any]:
        if str(state.get("worker_role") or "") != role:
            message = f"Worker routing mismatch: {role} received {state.get('worker_role')}."
            return {"worker_blocker": message,
                    "trace": _trace(state, role, "rejected", message)}
        return specialist_worker_node(state)
    return run


def _after_guard(state: WaveAgentState) -> str:
    if state.get("worker_blocker"):
        return "finalize"
    role = str(state.get("worker_role") or "guard")
    return role if role in {"navigator", "text_entry", "option_selector", "submitter", "reader"} else "guard_worker"


def _after_ground(state: WaveAgentState) -> str:
    result = state.get("result") or {}
    if state.get("grounding_feedback") and result.get("source") == "gemini_vision" and not result.get("deferred"):
        if int(state.get("grounding_attempts") or 0) < _MAX_GROUNDING_REPAIRS:
            return "recovery_supervisor"
    return "finalize"


def _build_graph():
    graph = StateGraph(WaveAgentState)
    for name, node in (
        ("observe", observe_node), ("screen_analyst", screen_analyst_node),
        ("supervisor", supervisor_node), ("guard", guard_node),
        ("navigator", _worker_node("navigator")),
        ("text_entry", _worker_node("text_entry")),
        ("option_selector", _worker_node("option_selector")),
        ("submitter", _worker_node("submitter")),
        ("reader", _worker_node("reader")),
        ("guard_worker", _worker_node("guard")),
        ("ground", ground_node), ("recovery_supervisor", recovery_supervisor_node),
        ("finalize", finalize_node),
    ):
        graph.add_node(name, node)
    graph.set_entry_point("observe")
    graph.add_conditional_edges("observe", _after_observe, {"screen_analyst": "screen_analyst", "finalize": "finalize"})
    graph.add_edge("screen_analyst", "supervisor")
    graph.add_conditional_edges("supervisor", _after_supervisor, {"guard": "guard", "finalize": "finalize"})
    graph.add_conditional_edges("guard", _after_guard, {
        "navigator": "navigator", "text_entry": "text_entry",
        "option_selector": "option_selector", "submitter": "submitter",
        "reader": "reader", "guard_worker": "guard_worker", "finalize": "finalize",
    })
    for worker_name in ("navigator", "text_entry", "option_selector", "submitter", "reader", "guard_worker"):
        graph.add_edge(worker_name, "ground")
    graph.add_conditional_edges("ground", _after_ground, {"recovery_supervisor": "recovery_supervisor", "finalize": "finalize"})
    graph.add_edge("recovery_supervisor", "guard")
    graph.add_edge("finalize", END)
    return graph.compile()


_AGENT_GRAPH = _build_graph()


def run_agent_graph(
    config: Any, instruction: str, screen_model: dict[str, Any], frame_bgr: Any = None, *,
    completed_steps: list[dict[str, Any]] | None = None,
    remaining_actions: list[dict[str, Any]] | None = None,
    fallback_actions: list[dict[str, Any]] | None = None,
    is_replan: bool = False, mode: str = "initial",
) -> dict[str, Any]:
    """Run one observe-supervise-guard-worker-ground-recover invocation."""
    state: WaveAgentState = {
        "config": config, "instruction": instruction, "screen_model": screen_model,
        "frame_bgr": frame_bgr, "completed_steps": completed_steps or [],
        "remaining_actions": remaining_actions or [], "fallback_actions": fallback_actions or [],
        "is_replan": is_replan, "mode": mode, "grounding_attempts": 0, "trace": [],
    }
    final_state = _AGENT_GRAPH.invoke(state)
    return dict(final_state.get("result") or {
        "source": "unavailable", "goal_summary": instruction, "actions": [],
        "warning": "LangGraph completed without a supervisor result.", "goal_complete": False,
    })
