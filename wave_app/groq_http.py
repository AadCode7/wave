"""Shared HTTP request construction for Groq API calls."""
from __future__ import annotations

import json
import urllib.request
from typing import Any

GROQ_CHAT_COMPLETIONS_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GROQ_USER_AGENT = "WAVE-Desktop-Agent/1.0 (+https://github.com/AadCode7/wave)"


def build_groq_request(payload: dict[str, Any], api_key: str) -> urllib.request.Request:
    """Build an authenticated Groq request with an explicit application identity.

    Cloudflare can reject Python urllib's default Python-urllib user agent
    with error 1010 before the request reaches the API.
    """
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
