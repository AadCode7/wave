"""Conservative, application-scoped approval policy for WAVE workflows."""
from __future__ import annotations

from typing import Any


_ALLOWED_PHARMARAG_NAVIGATION = {"query", "knowledge base"}
_ALLOWED_PHARMARAG_STRATEGIES = {
    "retrieval strategy", "retrieval method", "reranking strategy", "reranker",
}
_ALLOWED_PHARMARAG_QUESTION_LABELS = {
    "question", "ask a question", "enter your question",
}


def _implemented_options(state: dict[str, Any]) -> list[str]:
    if "implemented_option_labels" in state:
        return list(state.get("implemented_option_labels") or [])
    return list(state.get("option_labels") or [])


def should_auto_approve_pharmarag_step(
    step: dict[str, Any],
    screen_model: dict[str, Any],
    *,
    enabled: bool = True,
) -> bool:
    """Approve only low-risk, directly observed PharmaRAG navigation/form actions.

    Generic query-submit clicks and all data-mutating operations intentionally
    remain approval-gated. The bounded read-only ask skill has its own visible-
    control checks. The policy is tied to the exact allowlisted host and a
    currently observed actionable element.
    """
    if not enabled:
        return False
    context = screen_model.get("app_context") or {}
    if context.get("application") != "PharmaRAG":
        return False

    elements = screen_model.get("elements") or []
    target_id = str(step.get("target_element_id") or "")
    target = next((item for item in elements if str(item.get("id")) == target_id), None)
    if not target or not target.get("actionable"):
        return False
    sources = {
        str(item.get("source") or "").casefold()
        for item in target.get("evidence") or []
    }
    if not sources.intersection({"uia", "dom"}):
        return False

    observed_host = any(
        "pharmarag.vercel.app" in str(item.get("text") or "").casefold()
        for item in elements
    )
    if not observed_host:
        return False

    operation = str(step.get("operation") or "").casefold()
    label = " ".join(str(step.get("target_label") or target.get("text") or "").casefold().split())
    page = str(context.get("page") or "").casefold()
    role = str(target.get("role") or "").casefold()
    element_type = str(target.get("element_type") or "").casefold()

    if operation == "pharmarag_skill":
        skill = str(step.get("skill") or "").casefold()
        arguments = step.get("arguments") or {}
        if skill == "go_to":
            return (
                label in _ALLOWED_PHARMARAG_NAVIGATION
                and role == "interactive_control"
                and element_type == "hyperlink"
                and (target.get("state") or {}).get("same_origin_link") is True
            )
        if skill == "set_strategies":
            if page != "query" or label != "retrieval strategy" or role != "input" or element_type != "combobox":
                return False
            retrieval_state = target.get("state") or {}
            retrieval_options = _implemented_options(retrieval_state)
            rerank_controls = [
                item for item in elements
                if " ".join(str(item.get("text") or "").casefold().split()) == "reranking strategy"
                and item.get("role") == "input"
                and item.get("element_type") == "combobox"
                and item.get("actionable")
                and "dom" in (item.get("sources") or [])
            ]
            if len(rerank_controls) != 1:
                return False
            rerank_state = rerank_controls[0].get("state") or {}
            rerank_options = _implemented_options(rerank_state)
            return (
                str(arguments.get("retrieval") or "") in retrieval_options
                and str(arguments.get("reranking") or "") in rerank_options
            )
        if skill == "ask":
            # Filling the question field may be auto-approved, but submitting
            # sends a request to the application and must remain user-approved.
            return False
            submit_controls = [
                item for item in elements
                if " ".join(str(item.get("text") or "").casefold().split()) in {"ask", "submit", "run query"}
                and item.get("role") == "interactive_control"
                and item.get("element_type") == "button"
                and item.get("actionable")
                and "dom" in (item.get("sources") or [])
            ]
            return len(submit_controls) == 1
        return False

    if operation in {"type_text", "focus_input"}:
        return (
            page == "query"
            and role == "input"
            and label in _ALLOWED_PHARMARAG_QUESTION_LABELS
        )

    if operation == "select_option":
        option_label = str(step.get("option_label") or "").strip()
        option_state = target.get("state") or {}
        options = _implemented_options(option_state)
        return (
            page == "query"
            and label in _ALLOWED_PHARMARAG_STRATEGIES
            and element_type == "combobox"
            and option_label in options
        )

    if operation == "select_control":
        return (
            page == "query"
            and label in _ALLOWED_PHARMARAG_STRATEGIES
            and element_type in {"combobox", "select"}
        )

    if operation in {"click", "select_control"}:
        return (
            label in _ALLOWED_PHARMARAG_NAVIGATION
            and role == "interactive_control"
            and element_type == "hyperlink"
            and (target.get("state") or {}).get("same_origin_link") is True
        )

    return False
