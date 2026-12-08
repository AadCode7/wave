"""Shared HTTP request construction and bounded rate-limit handling for Groq."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

logger = logging.getLogger(__name__)

GROQ_CHAT_COMPLETIONS_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GROQ_USER_AGENT = "WAVE-Desktop-Agent/1.0 (+https://github.com/AadCode7/wave)"
DEFAULT_MAX_RETRIES = 2
MAX_AUTOMATIC_RETRY_WAIT_SECONDS = 30.0

_DURATION_PART = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>ms|s|sec|m|min|h)", re.IGNORECASE)


class GroqRateLimitError(RuntimeError):
    """A 429 response that could not be retried safely within the local wait limit."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float,
        attempts: int,
        response_body: str = "",
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))
        self.attempts = int(attempts)
        self.response_body = response_body


def build_groq_request(payload: dict[str, Any], api_key: str) -> urllib.request.Request:
    """Build an authenticated Groq request with an explicit application identity."""
    return urllib.request.Request(
        GROQ_CHAT_COMPLETIONS_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": GROQ_USER_AGENT,
        },
        method="POST",
    )


def _parse_duration_seconds(value: str | None) -> float | None:
    """Parse Groq reset strings such as '7.66s' or '2m59.56s'."""
    if not value:
        return None
    raw = str(value).strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass

    matches = list(_DURATION_PART.finditer(raw))
    if not matches:
        return None
    consumed = "".join(match.group(0) for match in matches).replace(" ", "")
    if consumed.casefold() != raw.replace(" ", "").casefold():
        return None

    multipliers = {
        "ms": 0.001,
        "s": 1.0,
        "sec": 1.0,
        "m": 60.0,
        "min": 60.0,
        "h": 3600.0,
    }
    total = 0.0
    for match in matches:
        total += float(match.group("value")) * multipliers[match.group("unit").casefold()]
    return max(0.0, total)


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    seconds = _parse_duration_seconds(value)
    if seconds is not None:
        return seconds
    try:
        retry_at = parsedate_to_datetime(value)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def retry_delay_from_headers(headers: Any, attempt: int) -> float:
    """Choose a delay from Groq's 429 and rate-limit reset headers."""
    retry_after = _parse_retry_after(headers.get("Retry-After"))
    if retry_after is not None:
        return retry_after

    remaining_tokens = str(headers.get("x-ratelimit-remaining-tokens", "")).strip()
    remaining_requests = str(headers.get("x-ratelimit-remaining-requests", "")).strip()
    if remaining_tokens == "0":
        reset = _parse_duration_seconds(headers.get("x-ratelimit-reset-tokens"))
        if reset is not None:
            return reset
    if remaining_requests == "0":
        reset = _parse_duration_seconds(headers.get("x-ratelimit-reset-requests"))
        if reset is not None:
            return reset

    # If Groq omits reset metadata, use a small bounded exponential backoff.
    return min(2.0 ** (attempt + 1), 8.0)


def open_groq_url(
    request: urllib.request.Request,
    *,
    timeout: int,
    max_retries: int = DEFAULT_MAX_RETRIES,
):
    """Open a Groq request, retrying 429s only when the server's wait is bounded.

    Long daily-limit resets are surfaced to the workflow instead of blocking the
    desktop worker for minutes or hours. The caller can then defer the next attempt.
    """
    retries = max(0, int(max_retries))
    for attempt in range(retries + 1):
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code != 429:
                raise

            body = exc.read().decode("utf-8", errors="replace")[:500]
            delay = retry_delay_from_headers(exc.headers, attempt)
            attempts = attempt + 1
            if attempt >= retries or delay > MAX_AUTOMATIC_RETRY_WAIT_SECONDS:
                detail = f" Provider response: {body}" if body else ""
                raise GroqRateLimitError(
                    (
                        f"Groq rate limit reached (HTTP 429) after {attempts} request "
                        f"attempt(s). Retry in approximately {delay:.1f} seconds. "
                        "The limit may be requests-per-minute, tokens-per-minute, "
                        "or a daily quota; WAVE has not advanced the workflow."
                        f"{detail}"
                    ),
                    retry_after_seconds=delay,
                    attempts=attempts,
                    response_body=body,
                ) from exc

            wait_seconds = max(0.25, delay)
            logger.warning(
                "Groq returned HTTP 429; retrying request in %.2f seconds (attempt %d/%d)",
                wait_seconds,
                attempts,
                retries + 1,
            )
            time.sleep(wait_seconds)

    raise RuntimeError("Groq request retry loop ended unexpectedly.")
