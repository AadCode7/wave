"""Opt-in Playwright/CDP provider for an already-running Chrome session.

The adapter never launches Chrome, creates a browser profile, or exposes DOM
selectors to the supervisor. It must be connected explicitly by the user after
enabling Chrome's per-instance remote-debugging permission.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit
from typing import Any

from wave_app.screen_graph import ScreenElement, ScreenSnapshot

logger = logging.getLogger(__name__)

_DOM_SNAPSHOT_SCRIPT = r"""
() => {
  const visible = (el, rect) => {
    const style = getComputedStyle(el);
    return style.display !== "none" && style.visibility !== "hidden" &&
      Number(style.opacity || 1) > 0 && rect.width > 0 && rect.height > 0 &&
      rect.bottom > 0 && rect.right > 0 &&
      rect.top < window.innerHeight && rect.left < window.innerWidth;
  };
  const xpathFor = (el) => {
    const parts = [];
    while (el && el.nodeType === Node.ELEMENT_NODE) {
      const tag = el.tagName.toLowerCase();
      let index = 1;
      for (let sibling = el.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
        if (sibling.tagName === el.tagName) index++;
      }
      parts.unshift(tag + "[" + index + "]");
      el = el.parentElement;
    }
    return "/" + parts.join("/");
  };
  const candidates = Array.from(document.querySelectorAll(
    'input:not([type="password"]):not([type="file"]),textarea,select,button,a,[role],[contenteditable="true"],h1,h2,h3,label,p,li,th,td,summary,#answer-text,#answer-documents,#query-result,#graph-context-panel,#upload-status,#upload-strategy-status,#selected-upload-config'
  ));
  const elements = [];
  for (const el of candidates) {
    const rect = el.getBoundingClientRect();
    if (!visible(el, rect)) continue;
    const tag = el.tagName.toLowerCase();
    const aria = (el.getAttribute("aria-label") || "").trim();
    const labels = el.labels ? Array.from(el.labels).map(x => (x.innerText || x.textContent || "").trim()).filter(Boolean).join(" ") : "";
    const placeholder = (el.getAttribute("placeholder") || "").trim();
    const title = (el.getAttribute("title") || "").trim();
    const text = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
    const name = aria || labels || placeholder || title || text;
    const explicitRole = (el.getAttribute("role") || "").toLowerCase();
    let role = explicitRole;
    if (!role) {
      if (tag === "button") role = "button";
      else if (tag === "a") role = "link";
      else if (tag === "input" && ["checkbox", "radio"].includes((el.type || "").toLowerCase())) role = el.type.toLowerCase();
      else if (["input", "textarea", "select"].includes(tag)) role = tag === "select" ? "combobox" : "textbox";
      else if (tag === "summary") role = "button";
      else role = "text";
    }
    const actionable = ["button", "link", "checkbox", "radio", "combobox", "listbox", "option", "menuitem", "tab", "textbox", "searchbox", "switch"].includes(role) ||
      el.isContentEditable;
    if (!name && !actionable) continue;
    const state = {
      visible: true,
      disabled: Boolean(el.disabled || el.getAttribute("aria-disabled") === "true"),
      checked: ("checked" in el) ? Boolean(el.checked) : null,
      expanded: el.getAttribute("aria-expanded"),
      selected: el.getAttribute("aria-selected"),
      selected_label: tag === "select" && el.selectedOptions.length ? (el.selectedOptions[0].label || el.selectedOptions[0].textContent || "").trim() : null,
      same_origin_link: tag === "a" && el.href ? (new URL(el.href, location.href)).origin === location.origin : null,
      required: Boolean(el.required),
      placeholder: placeholder || null,
      input_type: tag === "input" ? (el.type || "text").toLowerCase() : null,
      option_labels: tag === "select" ? Array.from(el.options).filter(o => !o.disabled).map(o => (o.label || o.textContent || "").trim()).filter(Boolean).slice(0, 60) : [],
      implemented_option_labels: tag === "select" ? Array.from(el.options).filter(o => !o.disabled && o.dataset.implemented !== "false").map(o => (o.label || o.textContent || "").trim()).filter(Boolean).slice(0, 60) : []
    };
    elements.push({
      xpath: xpathFor(el),
      id: el.id || null,
      tag,
      role,
      name: name.slice(0, 300),
      x: rect.x,
      y: rect.y,
      width: rect.width,
      height: rect.height,
      actionable,
      clickable: ["button", "link", "checkbox", "radio", "option", "menuitem", "tab"].includes(role),
      state
    });
  }
  return {
    title: document.title,
    url: location.href,
    visibility: document.visibilityState,
    readyState: document.readyState,
    viewport: { width: window.innerWidth, height: window.innerHeight, dpr: window.devicePixelRatio || 1,
      outerWidth: window.outerWidth, outerHeight: window.outerHeight },
    elements
  };
}
"""


class BrowserAdapterError(RuntimeError):
    """Raised when browser attachment, perception or execution is unsafe."""


def _playwright_key(value: str) -> str:
    key_map = {
        "ESC": "Escape",
        "UP": "ArrowUp",
        "DOWN": "ArrowDown",
        "LEFT": "ArrowLeft",
        "RIGHT": "ArrowRight",
        "PAGEUP": "PageUp",
        "PAGEDOWN": "PageDown",
        "SPACE": "Space",
        "BACKSPACE": "Backspace",
        "DELETE": "Delete",
        "ENTER": "Enter",
        "TAB": "Tab",
        "HOME": "Home",
        "END": "End",
    }
    modifier_map = {"CTRL": "Control", "SHIFT": "Shift", "ALT": "Alt"}
    parts = [part.strip().upper() for part in str(value or "").split("+") if part.strip()]
    if not parts:
        raise BrowserAdapterError("A non-empty allowlisted browser key is required.")
    mapped = [
        modifier_map.get(part, key_map.get(part, part.title()))
        for part in parts
    ]
    return "+".join(mapped)


def _safe_url(value: str) -> str:
    """Strip URL credentials, query strings and fragments before displaying/logging."""
    try:
        parts = urlsplit(str(value or ""))
        host = parts.hostname or ""
        if parts.port:
            host += f":{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return ""


def _screen_role(role: str, tag: str) -> str:
    role = str(role or "").casefold()
    tag = str(tag or "").casefold()
    if role in {"textbox", "searchbox", "combobox"}:
        return "input"
    if role in {"button", "link", "checkbox", "radio", "option", "menuitem", "tab", "switch"}:
        return "interactive_control"
    if tag in {"input", "textarea", "select"}:
        return "input"
    return "text"


def _screen_element_type(role: str, tag: str) -> str:
    tag = str(tag or "").casefold()
    if tag in {"input", "textarea"}:
        return "edit"
    if tag == "select" or str(role).casefold() == "combobox":
        return "combobox"
    if tag == "a":
        return "hyperlink"
    if tag in {"button", "summary"}:
        return "button"
    return tag or "text"


def _browser_target_name_matches(item: dict[str, Any], target_label: str) -> bool:
    """Match semantic labels for blank editable DOM controls without guessing."""
    name = str(item.get("name") or "").strip()
    if name:
        return name == target_label
    if target_label.casefold() not in {"editable text area", "unlabelled text area", "unlabelled input field"}:
        return False
    tag = str(item.get("tag") or "").casefold()
    state = item.get("state") or {}
    input_type = str(state.get("input_type") or "text").casefold()
    if tag == "textarea":
        return target_label.casefold() in {"editable text area", "unlabelled text area"}
    if tag == "input":
        return input_type not in {"password", "file", "hidden", "checkbox", "radio", "button", "submit"}
    return False


class ChromeCdpAdapter:
    """Attach to the user's running Chrome and expose semantic DOM observations."""

    def __init__(self, *, playwright_factory=None, timeout_ms: int = 30000) -> None:
        self._playwright_factory = playwright_factory
        self.timeout_ms = max(1000, int(timeout_ms))
        self._playwright = None
        self._browser = None
        self._page = None
        self._locators: dict[str, Any] = {}
        self._last_url = ""
        self._last_dom: list[dict[str, Any]] = []

    @property
    def connected(self) -> bool:
        return self._browser is not None

    @property
    def pharmarag(self) -> "PharmaRAGBrowserSkills":
        """Return the local PharmaRAG skill set bound to this browser session."""
        return PharmaRAGBrowserSkills(self)

    def connect(self) -> dict[str, Any]:
        """Connect to the already-running Chrome channel; never launch a browser."""
        if self.connected:
            return self.list_tabs()
        try:
            if self._playwright_factory is not None:
                self._playwright = self._playwright_factory()
            else:
                from playwright.sync_api import sync_playwright
                self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.connect_over_cdp(
                "chrome", timeout=self.timeout_ms, no_defaults=True, is_local=True
            )
            tabs = self.list_tabs()
            logger.info("Attached to existing Chrome through user-approved CDP (%d tabs)", len(tabs))
            return tabs
        except Exception as exc:
            self.disconnect()
            raise BrowserAdapterError(
                "Could not attach to the existing Chrome session. In Chrome, open "
                "chrome://inspect/#remote-debugging and enable 'Allow remote debugging "
                "for this browser instance', approve WAVE's connection prompt, then retry. "
                f"Underlying error: {exc}"
            ) from exc

    def disconnect(self) -> None:
        """Stop the Playwright client connection without issuing Browser.close."""
        playwright, self._playwright = self._playwright, None
        self._browser = None
        self._page = None
        self._locators = {}
        self._last_dom = []
        self._last_url = ""
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.debug("Playwright client disconnect completed with an error", exc_info=True)

    def _pages(self) -> list[Any]:
        if self._browser is None:
            raise BrowserAdapterError("Chrome is not connected.")
        return [
            page for context in self._browser.contexts
            for page in context.pages
            if not page.is_closed()
        ]

    def _active_page(
        self,
        *,
        expected_url: str | None = None,
        window_title: str | None = None,
    ):
        visible = []
        for page in self._pages():
            try:
                state = page.evaluate("document.visibilityState")
                if state == "visible" and not page.url.startswith("devtools://"):
                    visible.append(page)
            except Exception:
                continue

        if expected_url:
            expected = _safe_url(expected_url)
            matches = [page for page in visible if _safe_url(page.url) == expected]
            if len(matches) == 1:
                self._page = matches[0]
                return self._page
            if len(matches) > 1:
                raise BrowserAdapterError("Multiple visible Chrome tabs match the observed URL.")

        if window_title:
            title = str(window_title).casefold()
            matches = [
                page for page in visible
                if page.title() and page.title().casefold() in title
            ]
            if len(matches) == 1:
                self._page = matches[0]
                return self._page

        if len(visible) != 1:
            raise BrowserAdapterError(
                f"Could not uniquely match the foreground Chrome tab; found {len(visible)} visible candidates. "
                "Keep the intended tab in front and retry."
            )
        self._page = visible[0]
        return self._page

    def list_tabs(self) -> list[dict[str, str]]:
        """Return tab titles and URLs only; never expose cookies or page storage."""
        tabs = []
        for page in self._pages():
            try:
                tabs.append({
                    "title": str(page.title())[:200],
                    "url": _safe_url(str(page.url))[:500],
                    "visibility": str(page.evaluate("document.visibilityState")),
                })
            except Exception:
                continue
        return tabs

    def observe(self, snapshot: ScreenSnapshot) -> int:
        """Append visible DOM elements to a desktop snapshot when Chrome is foreground."""
        foreground = next(
            (
                item for item in (snapshot.application_windows or [])
                if item.get("foreground")
                and str(item.get("process_name") or "").casefold().startswith("chrome")
            ),
            None,
        )
        if "chrome" not in str(snapshot.active_window or "").casefold() and foreground is None:
            return 0
        observed_url = next(
            (
                item.text for item in (snapshot.elements or [])
                if str(item.element_id).startswith("uia_browser_url_") and item.text
            ),
            None,
        )
        page = self._active_page(
            expected_url=observed_url,
            window_title=snapshot.active_window,
        )
        try:
            data = page.evaluate(_DOM_SNAPSHOT_SCRIPT)
        except Exception as exc:
            raise BrowserAdapterError(f"Could not read the current Chrome page: {exc}") from exc
        if data.get("visibility") != "visible":
            raise BrowserAdapterError("The attached Chrome tab is no longer the visible tab.")

        self._locators = {}
        self._last_dom = list(data.get("elements") or [])
        self._last_url = str(data.get("url") or "")
        viewport = data.get("viewport") or {}
        dpr = float(viewport.get("dpr") or 1.0)
        client = (foreground or {}).get("client_bounds") or {}
        origin_x = int(client.get("x") or 0) + round(
            max(0.0, (float(viewport.get("outerWidth") or 0) - float(viewport.get("width") or 0)) * dpr / 2)
        )
        origin_y = int(client.get("y") or 0) + round(
            max(0.0, (float(viewport.get("outerHeight") or 0) - float(viewport.get("height") or 0)) * dpr)
        )

        snapshot.add_element(ScreenElement(
            element_id="dom_browser_url",
            element_type="text",
            text=_safe_url(self._last_url)[:500],
            bounds=(origin_x, origin_y, 1, 1),
            confidence=1.0,
            source="dom",
            clickable=False,
            state={"document_ready_state": str(data.get("readyState") or "")},
        ))

        count = 0
        for index, item in enumerate(self._last_dom, start=1):
            element_id = f"dom_{index:04d}"
            try:
                locator = page.locator(f"xpath={item['xpath']}")
                self._locators[element_id] = locator
                x = origin_x + round(float(item.get("x") or 0) * dpr)
                y = origin_y + round(float(item.get("y") or 0) * dpr)
                width = max(1, round(float(item.get("width") or 1) * dpr))
                height = max(1, round(float(item.get("height") or 1) * dpr))
                snapshot.add_element(ScreenElement(
                    element_id=element_id,
                    element_type=_screen_element_type(item.get("role"), item.get("tag")),
                    text=str(item.get("name") or "")[:300],
                    bounds=(x, y, width, height),
                    confidence=1.0,
                    source="dom",
                    clickable=bool(item.get("clickable")),
                    state=dict(item.get("state") or {}),
                ))
                count += 1
            except Exception:
                logger.debug("Skipping a DOM observation that could not be represented", exc_info=True)
        logger.info("Chrome DOM perception: %d visible elements from %s", count, _safe_url(self._last_url))
        return count

    def execute_approved_step(
        self,
        step: dict[str, Any],
        screen_model: dict[str, Any],
        *,
        approved: bool = False,
        foreground_title: str | None = None,
    ) -> dict[str, Any]:
        """Execute one semantic browser action after fresh local DOM revalidation."""
        if not approved:
            raise BrowserAdapterError("Explicit approval is required for browser execution.")
        app_context = screen_model.get("app_context") or {}
        if str(app_context.get("application") or "").casefold() == "pharmarag":
            page_state = str(app_context.get("page_state") or "unknown").casefold()
            if page_state in {"logged_out", "access_denied", "loading"}:
                raise BrowserAdapterError(
                    f"PharmaRAG is in the '{page_state}' state; browser actions are blocked."
                )
            if page_state == "selects_not_populated" and (
                step.get("operation") == "select_option"
                or (
                    step.get("operation") == "pharmarag_skill"
                    and str(step.get("skill") or "").casefold() == "set_strategies"
                )
            ):
                raise BrowserAdapterError("PharmaRAG strategy options are not populated; rescan before selecting.")
        if self._page is None or not self.connected:
            raise BrowserAdapterError("The Chrome browser adapter is not connected.")

        expected_window = str((screen_model.get("capture") or {}).get("active_window") or "")
        if foreground_title is not None and foreground_title.casefold() != expected_window.casefold():
            raise BrowserAdapterError("The foreground application changed after the screen capture.")
        target_id = str(step.get("target_element_id") or "")
        elements = screen_model.get("elements") or []
        target = next((item for item in elements if str(item.get("id")) == target_id), None)
        if target is None:
            raise BrowserAdapterError("The target element is absent from the supplied Screen Model.")
        dom_evidence = [
            item for item in (target.get("evidence") or [])
            if item.get("source") == "dom" and item.get("id") != "dom_browser_url"
        ]
        if not dom_evidence:
            raise BrowserAdapterError("The target has no direct DOM evidence; use the desktop provider.")
        target_label = str(step.get("target_label") or target.get("text") or "").strip()
        target_role = str(target.get("role") or "")
        if not target.get("actionable"):
            raise BrowserAdapterError("The Screen Model target is not marked actionable.")
        original_url = self._last_url

        fresh_page = self._active_page(expected_url=original_url)
        fresh_data = fresh_page.evaluate(_DOM_SNAPSHOT_SCRIPT)
        fresh_url = _safe_url(str(fresh_data.get("url") or ""))
        if fresh_url != original_url:
            raise BrowserAdapterError("The active Chrome tab or URL changed after the screen capture.")
        candidates = [
            item for item in (fresh_data.get("elements") or [])
            if _browser_target_name_matches(item, target_label)
            and _screen_role(item.get("role"), item.get("tag")) == target_role
        ]
        if len(candidates) != 1:
            raise BrowserAdapterError(
                f"Browser target '{target_label}' resolved to {len(candidates)} current DOM elements; "
                "WAVE requires exactly one visible match."
            )
        item = candidates[0]
        locator = fresh_page.locator(f"xpath={item['xpath']}")
        if not locator.is_visible() or not locator.is_enabled():
            raise BrowserAdapterError("The browser target is hidden or disabled.")
        operation = str(step.get("operation") or "").casefold()
        before_url = fresh_url
        before_time = time.monotonic()
        postcondition = "input_value" if operation == "type_text" else "selected_option" if operation == "select_option" else "url_or_visible_dom_changed"
        before_signature = [
            (entry.get("name"), entry.get("role"), entry.get("state") or {})
            for entry in (fresh_data.get("elements") or [])
        ]

        if operation == "pharmarag_skill":
            skill = str(step.get("skill") or "").casefold()
            arguments = step.get("arguments") or {}
            if skill == "go_to":
                if target_role != "interactive_control" or item.get("tag") not in {"a", "button"}:
                    raise BrowserAdapterError("go_to requires the currently visible PharmaRAG navigation control.")
                skill_result = self.pharmarag.go_to(
                    str(arguments.get("section") or target_label), approved=True
                )
                verified = bool(skill_result.get("verified"))
                postcondition = "same_origin_url_changed"
            elif skill == "set_strategies":
                if target_role != "input" or item.get("tag") != "select" or item.get("id") != "retrieval-strategy":
                    raise BrowserAdapterError("set_strategies requires the visible PharmaRAG retrieval-strategy select.")
                skill_result = self.pharmarag.set_strategies(
                    str(arguments.get("retrieval") or ""),
                    str(arguments.get("reranking") or ""),
                    approved=True,
                )
                verified = bool(skill_result.get("verified"))
                postcondition = "both_strategy_values_verified"
            elif skill == "ask":
                if target_role != "input" or item.get("tag") not in {"input", "textarea"} or item.get("id") != "query-input":
                    raise BrowserAdapterError("ask requires the visible PharmaRAG question input.")
                skill_result = self.pharmarag.ask(
                    str(arguments.get("question") or ""), approved=True
                )
                answer_text = str(skill_result.get("answer") or "").strip()
                answer_lower = answer_text.casefold()
                query_error = any(
                    marker in answer_lower
                    for marker in ("503", "service unavailable", "something went wrong", "request failed")
                )
                verified = bool(answer_text) and not query_error
                if not answer_text:
                    raise BrowserAdapterError("The PharmaRAG ask skill returned no visible answer or error state.")
                postcondition = "query_error_visible" if query_error else "visible_answer_and_request_id_updated"
            else:
                raise BrowserAdapterError(f"Unsupported PharmaRAG skill: {skill}")
            return {
                "executed": True,
                "operation": operation,
                "skill": skill,
                "target_label": target_label,
                "provider": "browser",
                "verified": verified,
                "postcondition": postcondition,
                "postcondition_verified": verified,
                "url_before": _safe_url(before_url),
                "url_after": _safe_url(str(fresh_page.url)),
                "elapsed_ms": round((time.monotonic() - before_time) * 1000, 1),
                "input_text_sent": skill == "ask",
                "input_character_count": len(str(arguments.get("question") or "")) if skill == "ask" else 0,
                "error_category": (
                    "service_unavailable" if "503" in str(skill_result.get("answer") or "").casefold()
                    or "service unavailable" in str(skill_result.get("answer") or "").casefold()
                    else "query_error" if skill == "ask" and not verified else None
                ),
                "batch_execution": False,
            }
        elif operation == "type_text":
            if target_role != "input" or item.get("tag") not in {"input", "textarea"}:
                raise BrowserAdapterError("Browser fill requires a directly observed text input or textarea.")
            value = str(step.get("text_value") or "")
            if not value or len(value) > 2000 or any(ord(ch) < 32 for ch in value):
                raise BrowserAdapterError("Browser fill accepts non-empty, single-line text up to 2,000 characters.")
            input_type = str((item.get("state") or {}).get("input_type") or "text")
            if input_type in {"password", "file", "hidden"}:
                raise BrowserAdapterError("This input type is not available for automated text entry.")
            locator.fill(value, timeout=5000)
            if locator.input_value(timeout=2000) != value:
                raise BrowserAdapterError("The browser input did not retain the requested text.")
            verified = True
        elif operation == "select_option":
            if target_role != "input" or item.get("tag") != "select":
                raise BrowserAdapterError("Native option selection requires a visible HTML select control.")
            option_label = str(step.get("option_label") or step.get("value") or "").strip()
            option_state = item.get("state") or {}
            options = (
                option_state.get("implemented_option_labels")
                if "implemented_option_labels" in option_state
                else option_state.get("option_labels")
            ) or []
            if not option_label or option_label not in options:
                raise BrowserAdapterError("The requested option is not present in the current visible select options.")
            locator.select_option(label=option_label, timeout=5000)
            selected = locator.locator("option:checked").text_content(timeout=2000)
            verified = " ".join(str(selected or "").split()) == option_label
            if not verified:
                raise BrowserAdapterError("The native select value did not match the requested option.")
        elif operation in {"click", "select_control"}:
            if target_role not in {"interactive_control", "input"}:
                raise BrowserAdapterError("Browser clicks require a directly observed actionable control.")
            if (
                operation == "click"
                and "pharmarag.vercel.app" in fresh_url.casefold()
                and item.get("id") == "query-submit"
            ):
                # Query submission reaches this branch only after local policy or explicit authorization.
                # branch. Use the app skill to wait for a changed visible answer.
                skill_result = self.pharmarag.submit_question(approved=True)
                answer_text = str(skill_result.get("answer") or "").strip()
                answer_lower = answer_text.casefold()
                query_error = any(
                    marker in answer_lower
                    for marker in ("503", "service unavailable", "something went wrong", "request failed")
                )
                verified = bool(answer_text) and not query_error
                if not answer_text:
                    raise BrowserAdapterError("The PharmaRAG query returned no visible answer or error state.")
                postcondition = "query_error_visible" if query_error else "visible_answer_updated"
            else:
                locator.click(timeout=5000)
                verified = False
                postcondition = "url_or_visible_dom_changed"
        elif operation == "double_click":
            if target_role != "interactive_control":
                raise BrowserAdapterError("Browser double-click requires an actionable interactive control.")
            locator.dblclick(timeout=5000)
            verified = False
        elif operation == "press_key":
            if target_role not in {"input", "interactive_control"}:
                raise BrowserAdapterError("Browser key navigation requires a grounded input or interactive control.")
            key = str(step.get("key") or "").strip()
            allowed = {"ENTER", "TAB", "ESC", "SPACE", "UP", "DOWN", "HOME", "END", "PAGEUP", "PAGEDOWN", "LEFT", "RIGHT"}
            if key.upper() not in allowed:
                raise BrowserAdapterError("The requested browser key is outside the navigation-key allowlist.")
            locator.press(_playwright_key(key), timeout=5000)
            verified = False
        else:
            raise BrowserAdapterError(f"Unsupported browser operation: {operation}")

        if operation in {"click", "select_control", "double_click", "press_key"}:
            try:
                after_data = fresh_page.evaluate(_DOM_SNAPSHOT_SCRIPT)
                after_signature = [
                    (entry.get("name"), entry.get("role"), entry.get("state") or {})
                    for entry in (after_data.get("elements") or [])
                ]
                verified = (
                    str(after_data.get("url") or "") != before_url
                    or after_signature != before_signature
                )
            except Exception:
                verified = False

        return {
            "executed": True,
            "operation": operation,
            "target_label": target_label,
            "provider": "browser",
            "verified": verified,
            "postcondition": postcondition,
            "postcondition_verified": verified,
            "url_before": before_url,
            "url_after": _safe_url(str(fresh_page.url)),
            "elapsed_ms": round((time.monotonic() - before_time) * 1000, 1),
            "input_text_sent": operation == "type_text",
            "input_character_count": len(str(step.get("text_value") or "")) if operation == "type_text" else 0,
            "batch_execution": False,
        }

class PharmaRAGBrowserSkills:
    """Small, DOM-backed PharmaRAG workflows using the app's existing visible controls."""

    def __init__(self, adapter: ChromeCdpAdapter) -> None:
        self.adapter = adapter

    def _page(self):
        page = self.adapter._active_page(expected_url=self.adapter._last_url)
        if "pharmarag.vercel.app" not in page.url.casefold():
            raise BrowserAdapterError("The active page is not PharmaRAG.")
        return page

    def go_to(self, section: str, *, approved: bool = False) -> dict[str, Any]:
        """Navigate only through a currently visible in-app link; never bypass RBAC."""
        if not approved:
            raise BrowserAdapterError("PharmaRAG navigation requires local policy authorization or explicit approval.")
        wanted = " ".join(str(section or "").split()).casefold()
        allowed = {"query": "Query", "knowledge base": "Knowledge Base"}
        if wanted not in allowed:
            raise BrowserAdapterError("Supported PharmaRAG sections are Query and Knowledge Base.")
        page = self._page()
        link = page.get_by_role("link", name=allowed[wanted], exact=True)
        if link.count() == 0:
            link = page.get_by_role("button", name=allowed[wanted], exact=True)
        if link.count() != 1 or not link.is_visible() or not link.is_enabled():
            raise BrowserAdapterError(
                "The requested navigation link is not visible. Knowledge Base may be restricted "
                "to manager accounts; WAVE will not bypass that restriction."
            )
        href = link.get_attribute("href") or ""
        from urllib.parse import urljoin
        destination = urlsplit(urljoin(page.url, href))
        current = urlsplit(page.url)
        if (destination.scheme, destination.netloc) != (current.scheme, current.netloc):
            raise BrowserAdapterError("PharmaRAG navigation must remain on the current origin.")
        before = page.url
        link.click(timeout=5000)
        try:
            page.wait_for_function(
                "(before) => location.href !== before",
                arg=before,
                timeout=8000,
            )
        except Exception as exc:
            raise BrowserAdapterError("The PharmaRAG navigation did not produce a URL change.") from exc
        after = urlsplit(page.url)
        if (after.scheme, after.netloc) != (current.scheme, current.netloc):
            raise BrowserAdapterError("PharmaRAG navigation attempted to leave the current origin.")
        return {"section": allowed[wanted], "url": _safe_url(page.url), "verified": page.url != before}

    def set_strategies(
        self, retrieval: str, reranking: str, *, approved: bool = False
    ) -> dict[str, Any]:
        """Set exact visible native-select options and verify both selected labels."""
        if not approved:
            raise BrowserAdapterError("Strategy selection requires local policy authorization or explicit approval.")
        page = self._page()
        selections = (
            ("#retrieval-strategy", str(retrieval or "").strip()),
            ("#reranking-strategy", str(reranking or "").strip()),
        )
        results = {}
        for selector, option_label in selections:
            control = page.locator(selector)
            if control.count() != 1 or not control.is_visible() or not control.is_enabled():
                raise BrowserAdapterError(f"The visible strategy control {selector} is unavailable.")
            labels = control.locator("option").evaluate_all(
                "(options) => options.filter(option => !option.disabled && option.dataset.implemented !== 'false').map(option => (option.label || option.textContent || '').trim())"
            )
            labels = [" ".join(str(label).split()) for label in labels]
            if option_label not in labels:
                raise BrowserAdapterError(
                    f"Strategy '{option_label}' is not an option currently shown by {selector}."
                )
            control.select_option(label=option_label, timeout=5000)
            selected = control.locator("option:checked").text_content(timeout=2000)
            if " ".join(str(selected or "").split()) != option_label:
                raise BrowserAdapterError(f"Could not verify strategy selection '{option_label}'.")
            results[selector] = option_label
        return {"selected": results, "verified": True}

    def prepare_question(self, question: str, *, approved: bool = False) -> dict[str, Any]:
        """Fill the visible query field without submitting the request."""
        if not approved:
            raise BrowserAdapterError("Preparing a question requires local policy authorization or explicit approval.")
        question = str(question or "").strip()
        if not question or len(question) > 2000 or any(ord(ch) < 32 for ch in question):
            raise BrowserAdapterError("The query must be non-empty, single-line and at most 2,000 characters.")
        page = self._page()
        field = page.locator("#query-input")
        if field.count() != 1 or not field.is_visible() or not field.is_enabled():
            raise BrowserAdapterError("The visible PharmaRAG question field is unavailable.")
        field.fill(question, timeout=5000)
        if field.input_value(timeout=2000) != question:
            raise BrowserAdapterError("The question field did not retain the requested text.")
        return {"prepared": True, "character_count": len(question), "submitted": False}

    def submit_question(self, *, approved: bool = False) -> dict[str, Any]:
        """Submit after local policy authorization or explicit approval and verify the visible result."""
        if not approved:
            raise BrowserAdapterError("Submitting a PharmaRAG query requires local policy authorization or explicit approval.")
        page = self._page()
        field = page.locator("#query-input")
        button = page.locator("#query-submit")
        if field.count() != 1 or not field.is_visible() or not field.input_value().strip():
            raise BrowserAdapterError("There is no prepared question to submit.")
        if button.count() != 1 or not button.is_visible() or not button.is_enabled():
            raise BrowserAdapterError("The visible PharmaRAG submit button is unavailable.")
        button_label = button.get_attribute("aria-label") or button.inner_text()
        button_label = " ".join(str(button_label or "").split()).casefold()
        if button_label not in {"ask", "submit", "run query"}:
            raise BrowserAdapterError("The PharmaRAG query-submit control has an unexpected accessible label.")
        trace_link = page.locator("#view-trace-link")
        if trace_link.count() != 1:
            raise BrowserAdapterError("The PharmaRAG query trace link is unavailable for result verification.")
        previous_trace_href = trace_link.get_attribute("href") or ""
        button.click(timeout=5000)
        try:
            page.wait_for_function(
                """(previousHref) => {
                    const result = document.querySelector("#query-result");
                    const answer = document.querySelector("#answer-text");
                    const trace = document.querySelector("#view-trace-link");
                    if (!result || result.hidden || !answer || !answer.innerText.trim()) return false;
                    const answerText = answer.innerText.trim().toLowerCase();
                    const errorVisible = answerText.includes("503") ||
                      answerText.includes("service unavailable") ||
                      answerText.includes("something went wrong") ||
                      answerText.includes("request failed");
                    return errorVisible || (
                      !!trace && !!trace.getAttribute("href") &&
                      trace.getAttribute("href") !== previousHref
                    );
                }""",
                arg=previous_trace_href,
                timeout=30000,
            )
        except Exception as exc:
            raise BrowserAdapterError(
                "The query was submitted, but WAVE could not verify a changed visible answer."
            ) from exc
        return self.adapter.read_pharmarag_answer()


    def read_answer(self) -> dict[str, Any]:
        """Read the visible answer and source region without changing the page."""
        return self.adapter.read_pharmarag_answer()

    def ask(self, question: str, *, approved: bool = False) -> dict[str, Any]:
        """Prepare and submit one query after local policy authorization or explicit approval."""
        if not approved:
            raise BrowserAdapterError("The PharmaRAG ask skill requires local policy authorization or explicit approval.")
        self.prepare_question(question, approved=True)
        return self.submit_question(approved=True)

    def read_pharmarag_answer(self) -> dict[str, Any]:
        """Read only the visible answer and source region from the PharmaRAG page."""
        page = self._active_page(expected_url=self._last_url)
        if "pharmarag.vercel.app" not in page.url.casefold():
            raise BrowserAdapterError("The active page is not PharmaRAG.")
        answer = page.locator("#answer-text")
        sources = page.locator("#answer-documents")
        if answer.count() == 0 or not answer.is_visible():
            raise BrowserAdapterError("No visible PharmaRAG answer is available yet.")
        return {
            "answer": (answer.inner_text(timeout=3000) or "").strip(),
            "sources": (sources.inner_text(timeout=3000) or "").strip() if sources.count() and sources.is_visible() else "",
            "url": _safe_url(page.url),
        }
