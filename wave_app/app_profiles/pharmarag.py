"""PharmaRAG desktop application profile.

This profile adds application-specific context to WAVE's existing desktop perception.
It does not connect to PharmaRAG backend APIs, inspect hidden page state, or bypass the browser.
All actions require visible evidence and local authorization; consequential actions require explicit approval.
"""
from __future__ import annotations

import re
from typing import Any


_APP_TERMS = (
    "pharmarag",
    "pharma rag",
    "pharmarag.vercel.app",
)

# These identifiers were verified in the PharmaRAG frontend source. They are
# documentation/schema references only: desktop mode cannot query HTML IDs.
_QUERY_CONTROLS = {
    "question": {"html_id": "query-input", "labels": ("Ask a question", "Enter your question", "Question")},
    "retrieval_strategy": {"html_id": "retrieval-strategy", "labels": ("Retrieval strategy", "Retrieval method")},
    "reranking_strategy": {"html_id": "reranking-strategy", "labels": ("Reranking strategy", "Reranker")},
    "submit": {"html_id": "query-submit", "labels": ("Submit", "Ask", "Run query")},
    "answer": {"html_id": "answer-text", "labels": ("Answer",)},
    "sources": {"html_id": "answer-documents", "labels": ("Sources", "Source documents", "Documents")},
}
_UPLOAD_CONTROLS = {
    "title": {"html_id": "upload-title", "labels": ("Document title", "Title")},
    "website_url": {"html_id": "website-url", "labels": ("Website URL", "URL")},
    "file": {"html_id": "upload-file", "labels": ("Choose file", "Upload file", "Browse")},
    "text": {"html_id": "upload-text", "labels": ("Paste text", "Document text", "Text content")},
    "chunking": {"html_id": "chunking-strategy", "labels": ("Chunking strategy",)},
    "embedding": {"html_id": "embedding-strategy", "labels": ("Embedding strategy",)},
    "graph_index": {"html_id": "graph-index-enabled", "labels": ("Graph index", "Enable graph indexing")},
    "departments": {"html_id": "dept-checkboxes", "labels": ("Department", "Departments")},
    "publish": {"html_id": "upload-submit", "labels": ("Publish", "Upload", "Ingest document")},
}


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").casefold()).strip()


def detect_pharmarag(active_window: str, elements: list[dict[str, Any]]) -> bool:
    """Recognize PharmaRAG only from directly observed title or screen text."""
    observed = [_normalise(active_window)]
    observed.extend(_normalise(item.get("text", "")) for item in elements)
    return any(term in value for term in _APP_TERMS for value in observed if value)


def _page_kind(text: str) -> str:
    value = _normalise(text)
    if any(term in value for term in ("login", "sign in", "log in")):
        return "authentication"
    # A persistent Knowledge Base navigation link can be visible on the query
    # page. Prefer the actual admin route or upload-form controls over that link.
    if any(term in value for term in (
        "/admin", "upload document", "chunking strategy", "embedding strategy",
        "document title", "paste text",
    )):
        return "knowledge_base"
    if any(term in value for term in (
        "retrieval strategy", "reranking strategy", "ask a question",
        "enter your question", "query-input",
    )):
        return "query"
    return "unknown"


def _page_state(page: str, elements: list[dict[str, Any]]) -> str:
    text = " | ".join(_normalise(item.get("text", "")) for item in elements)
    if any(term in text for term in ("access denied", "manager access required", "unauthorized", "forbidden")):
        return "access_denied"
    if page == "authentication":
        return "logged_out"
    if any(
        (item.get("state") or {}).get("document_ready_state") in {"loading", "interactive"}
        for item in elements
    ):
        return "loading"
    for item in elements:
        label = _normalise(item.get("text", ""))
        state = item.get("state") or {}
        if (
            item.get("element_type") == "combobox"
            and any(term in label for term in ("retrieval strategy", "reranking strategy"))
            and "dom" in (item.get("sources") or [])
            and not state.get("option_labels")
        ):
            return "selects_not_populated"
    return "ready"


def build_pharmarag_context(active_window: str, elements: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return bounded guidance when the active screen is recognizably PharmaRAG."""
    if not detect_pharmarag(active_window, elements):
        return None

    observed_text = " | ".join(
        str(item.get("text") or "").strip()
        for item in elements
        if str(item.get("text") or "").strip()
    )
    page = _page_kind(active_window + " " + observed_text)
    page_state = _page_state(page, elements)
    return {
        "application": "PharmaRAG",
        "recognition_basis": "active window title or visible screen text",
        "page": page,
        "page_state": page_state,
        "controls_reference": {
            "query": _QUERY_CONTROLS,
            "knowledge_base": _UPLOAD_CONTROLS,
        },
        "workflows": {
            "ask_question": [
                "On the query page, identify the question input and submit control from current visible DOM/UIA/OCR evidence.",
                "Enter only the question supplied by the user.",
                "If requested, choose a retrieval and reranking strategy only from currently visible implemented options.",
                "A read-only ask skill may submit under the narrow local allowlist only when both question and submit controls are grounded; generic submit clicks require explicit approval.",
                "After submission, wait for a fresh capture and inspect the visible answer and source documents.",
            ],
            "upload_document": [
                "Use the knowledge-base page and inspect its currently visible fields.",
                "A website URL is submitted on its own; do not combine it with a file or pasted text.",
                "For a file or pasted text, inspect title and department requirements before publishing.",
                "Chunking and embedding options must be visibly available and implemented; do not invent option names.",
                "Publishing changes the knowledge base and requires explicit user approval immediately before submission.",
                "After submission, inspect the visible status/result and do not claim success without confirmation.",
            ],
            "review_sources": [
                "Run or inspect a query first, then examine the visible answer and source-document section.",
                "Do not infer source contents from document titles alone.",
            ],
        },
        "constraints": [
            "When the user explicitly connects Chrome through CDP, WAVE may inspect visible DOM/accessibility state and use local browser locators; it never calls PharmaRAG backend APIs or reads hidden controls.",
            "HTML IDs in controls_reference are documentation only for the supervisor; they are not desktop selectors and are never passed to the model. Browser selectors remain private inside the local adapter.",
            "Ground every click and text entry in the current Screen Model.",
            "Do not bypass Supabase authentication or role-based permissions.",
            "The admin/knowledge-base page is manager-restricted; if access is denied, stop and explain.",
            "Do not publish, delete, re-embed, or otherwise mutate data without explicit approval.",
        ],
    }
