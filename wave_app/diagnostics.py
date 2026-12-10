"""Helpers for safe, non-resumable diagnostic snapshots."""
from __future__ import annotations

from typing import Any


def _contains_pharmarag_ask(value: Any) -> bool:
    if isinstance(value, list):
        return any(_contains_pharmarag_ask(item) for item in value)
    if isinstance(value, dict):
        if _contains_pharmarag_ask(value):
            for key in ("original_instruction", "goal", "goal_summary", "user_goal", "instruction"):
                if isinstance(result.get(key), str):
                    result[key] = "[redacted PharmaRAG query content]"
        if (
            str(value.get("operation") or "").casefold() == "pharmarag_skill"
            and str(value.get("skill") or "").casefold() == "ask"
        ):
            return True
        return any(_contains_pharmarag_ask(item) for item in value.values())
    return False


def redact_typed_values(value: Any) -> Any:
    """Return a deep copy with text-entry payloads removed from diagnostic data.

    Workflow execution retains the original value in memory until the approved
    action runs. Diagnostic JSON is for inspection only and must not retain
    typed values, which may contain personal or confidential information.
    """
    if isinstance(value, list):
        return [redact_typed_values(item) for item in value]
    if isinstance(value, dict):
        result = {
            key: redact_typed_values(item)
            for key, item in value.items()
        }
        if str(value.get("operation") or "").casefold() == "type_text":
            had_value = "text_value" in value or "value" in value
            result.pop("text_value", None)
            result.pop("value", None)
            if had_value:
                result["text_value_redacted"] = True
        if (
            str(value.get("operation") or "").casefold() == "pharmarag_skill"
            and str(value.get("skill") or "").casefold() == "ask"
        ):
            arguments = result.get("arguments")
            if isinstance(arguments, dict) and "question" in arguments:
                arguments.pop("question", None)
                arguments["question_redacted"] = True
        return result
    return value
