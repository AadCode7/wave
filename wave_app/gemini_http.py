"""Gemini Developer API HTTP transport with bounded rate-limit handling."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

GEMINI_GENERATE_CONTENT_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1/models/{model}:generateContent"
)
USER_AGENT = "WAVE-Desktop-Agent/1.0 (+https://github.com/AadCode7/wave)"
MAX_AUTOMATIC_RETRY_WAIT_SECONDS = 20.0
DEFAULT_MAX_RETRIES = 2


class GeminiRateLimitError(RuntimeError):
    """A Gemini 429 response that cannot be retried within the bounded wait."""

    def __init__(self, message: str, *, retry_after_seconds: float, attempts: int, response_body: str = ""):
        super().__init__(message)
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))
        self.attempts = int(attempts)
        self.response_body = response_body


class GeminiServiceUnavailableError(RuntimeError):
    """A transient Gemini 5xx outage that exhausted the bounded retry policy."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        retry_after_seconds: float,
        attempts: int,
        response_body: str = "",
    ):
        super().__init__(message)
        self.status_code = int(status_code)
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))
        self.attempts = int(attempts)
        self.response_body = response_body


def build_gemini_request(
    payload: dict[str, Any], api_key: str, model: str
) -> urllib.request.Request:
    """Build a Gemini generateContent request without putting the API key in the URL."""
    model_name = str(model or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", model_name):
        raise ValueError("Gemini model name contains unsupported characters.")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured.")
    url = GEMINI_GENERATE_CONTENT_ENDPOINT.format(model=model_name)
    return urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )


def _retry_delay(headers: Any, body: str, attempt: int) -> float:
    value = headers.get("Retry-After") if headers else None
    if value:
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass

    # Google may report retryDelay in a structured error detail.
    match = re.search(r'"retryDelay"\s*:\s*"(?P<seconds>[0-9.]+)s"', body or "")
    if match:
        return max(0.0, float(match.group("seconds")))
    return min(2.0 ** (attempt + 1), 8.0)


def open_gemini_url(
    request: urllib.request.Request,
    *,
    timeout: int,
    max_retries: int = DEFAULT_MAX_RETRIES,
):
    """Retry 429 and transient 5xx responses only within a short bounded wait."""
    retries = max(0, int(max_retries))
    for attempt in range(retries + 1):
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                body = exc.read().decode("utf-8", errors="replace")[:1000]
                delay = _retry_delay(exc.headers, body, attempt)
                attempts = attempt + 1
                if attempt >= retries or delay > MAX_AUTOMATIC_RETRY_WAIT_SECONDS:
                    raise GeminiRateLimitError(
                        (
                            f"Gemini rate limit reached (HTTP 429) after {attempts} attempt(s). "
                            f"Retry in approximately {delay:.1f} seconds. This may be a "
                            "requests-per-minute, tokens-per-minute, or daily quota limit. "
                            f"Provider detail: {body[:350]}"
                        ),
                        retry_after_seconds=delay,
                        attempts=attempts,
                        response_body=body,
                    ) from exc
                wait = max(0.25, delay)
                logger.warning(
                    "Gemini returned HTTP 429; retrying in %.2f seconds (attempt %d/%d)",
                    wait,
                    attempts,
                    retries + 1,
                )
                time.sleep(wait)
                continue

            if exc.code not in {502, 503, 504}:
                raise
            body = exc.read().decode("utf-8", errors="replace")[:1000]
            delay = _retry_delay(exc.headers, body, attempt)
            attempts = attempt + 1
            if attempt >= retries or delay > MAX_AUTOMATIC_RETRY_WAIT_SECONDS:
                raise GeminiServiceUnavailableError(
                    (
                        f"Gemini service unavailable (HTTP {exc.code}) after {attempts} attempt(s). "
                        f"Retry in approximately {delay:.1f} seconds. "
                        f"Provider detail: {body[:350]}"
                    ),
                    status_code=exc.code,
                    retry_after_seconds=delay,
                    attempts=attempts,
                    response_body=body,
                ) from exc
            wait = max(0.25, delay)
            logger.warning(
                "Gemini returned HTTP %d; retrying in %.2f seconds (attempt %d/%d)",
                exc.code,
                wait,
                attempts,
                retries + 1,
            )
            time.sleep(wait)
    raise RuntimeError("Gemini retry loop ended unexpectedly.")
