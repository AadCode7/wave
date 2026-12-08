import io
import json
import unittest
import urllib.error
from email.message import Message
from unittest.mock import patch

from wave_app.groq_http import (
    GROQ_USER_AGENT,
    GroqRateLimitError,
    build_groq_request,
    open_groq_url,
    retry_delay_from_headers,
)


class GroqHttpTests(unittest.TestCase):
    def test_request_has_explicit_application_user_agent(self):
        request = build_groq_request({"model": "test-model"}, "test-key")
        self.assertEqual(request.get_header("User-agent"), GROQ_USER_AGENT)
        self.assertNotIn("Python-urllib", request.get_header("User-agent"))

    def test_request_preserves_authentication_and_json_payload(self):
        payload = {"model": "test-model", "messages": []}
        request = build_groq_request(payload, "test-key")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data.decode("utf-8")), payload)
        self.assertEqual(request.get_method(), "POST")

    def test_retry_after_header_is_used(self):
        headers = Message()
        headers["Retry-After"] = "2"
        self.assertEqual(retry_delay_from_headers(headers, 0), 2.0)

    def test_token_reset_header_is_used_when_retry_after_is_absent(self):
        headers = Message()
        headers["x-ratelimit-remaining-tokens"] = "0"
        headers["x-ratelimit-reset-tokens"] = "2m5.5s"
        self.assertEqual(retry_delay_from_headers(headers, 0), 125.5)

    def test_retries_429_then_returns_success(self):
        headers = Message()
        headers["Retry-After"] = "1"
        rate_limit = urllib.error.HTTPError(
            "https://api.groq.com/openai/v1/chat/completions",
            429,
            "Too Many Requests",
            headers,
            io.BytesIO(b'{"error":"rate limit"}'),
        )

        class SuccessfulResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        success = SuccessfulResponse()
        request = build_groq_request({"model": "test-model"}, "test-key")
        with patch("wave_app.groq_http.urllib.request.urlopen", side_effect=[rate_limit, success]) as opener:
            with patch("wave_app.groq_http.time.sleep") as sleeper:
                result = open_groq_url(request, timeout=5)
        self.assertIs(result, success)
        self.assertEqual(opener.call_count, 2)
        sleeper.assert_called_once_with(1.0)

    def test_long_daily_reset_is_deferred_instead_of_sleeping(self):
        headers = Message()
        headers["Retry-After"] = "3600"
        rate_limit = urllib.error.HTTPError(
            "https://api.groq.com/openai/v1/chat/completions",
            429,
            "Too Many Requests",
            headers,
            io.BytesIO(b'{"error":"daily request limit"}'),
        )
        request = build_groq_request({"model": "test-model"}, "test-key")
        with patch("wave_app.groq_http.urllib.request.urlopen", side_effect=rate_limit):
            with patch("wave_app.groq_http.time.sleep") as sleeper:
                with self.assertRaises(GroqRateLimitError) as caught:
                    open_groq_url(request, timeout=5)
        self.assertEqual(caught.exception.retry_after_seconds, 3600.0)
        sleeper.assert_not_called()


if __name__ == "__main__":
    unittest.main()
