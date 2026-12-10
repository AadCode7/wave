import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from wave_app.gemini_http import (
    GeminiRateLimitError,
    GeminiServiceUnavailableError,
    build_gemini_request,
    open_gemini_url,
)


class GeminiHttpTests(unittest.TestCase):
    def test_builds_authenticated_generate_content_request_without_key_in_url(self):
        request = build_gemini_request(
            {"contents": [{"parts": [{"text": "hello"}]}]},
            "secret-key",
            "gemini-3.8-flash",
        )
        self.assertIn("/v1/models/gemini-3.8-flash:generateContent", request.full_url)
        self.assertEqual(request.get_header("X-goog-api-key"), "secret-key")
        self.assertNotIn("secret-key", request.full_url)
        self.assertEqual(json.loads(request.data.decode("utf-8"))["contents"][0]["parts"][0]["text"], "hello")

    def test_retries_short_429_once(self):
        response = MagicMock()
        rate_limit = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com",
            429,
            "Too Many Requests",
            {"Retry-After": "0.01"},
            None,
        )
        request = build_gemini_request({}, "secret-key", "gemini-3.8-flash")
        with (
            patch("wave_app.gemini_http.urllib.request.urlopen", side_effect=[rate_limit, response]) as urlopen,
            patch("wave_app.gemini_http.time.sleep"),
        ):
            result = open_gemini_url(request, timeout=5, max_retries=1)
        self.assertIs(result, response)
        self.assertEqual(urlopen.call_count, 2)

    def test_retries_transient_503_then_succeeds(self):
        response = MagicMock()
        unavailable = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com",
            503,
            "Service Unavailable",
            {"Retry-After": "0.01"},
            None,
        )
        request = build_gemini_request({}, "secret-key", "gemini-3.8-flash")
        with (
            patch("wave_app.gemini_http.urllib.request.urlopen", side_effect=[unavailable, response]) as urlopen,
            patch("wave_app.gemini_http.time.sleep"),
        ):
            result = open_gemini_url(request, timeout=5, max_retries=1)
        self.assertIs(result, response)
        self.assertEqual(urlopen.call_count, 2)

    def test_persistent_503_is_deferred_after_bounded_retries(self):
        def unavailable():
            return urllib.error.HTTPError(
                "https://generativelanguage.googleapis.com",
                503,
                "Service Unavailable",
                {"Retry-After": "0.01"},
                None,
            )

        request = build_gemini_request({}, "secret-key", "gemini-3.8-flash")
        with (
            patch("wave_app.gemini_http.urllib.request.urlopen", side_effect=[unavailable(), unavailable(), unavailable()]) as urlopen,
            patch("wave_app.gemini_http.time.sleep") as sleep,
        ):
            with self.assertRaises(GeminiServiceUnavailableError) as context:
                open_gemini_url(request, timeout=5, max_retries=2)
        self.assertEqual(context.exception.status_code, 503)
        self.assertEqual(context.exception.attempts, 3)
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_long_503_retry_after_is_deferred_without_sleeping(self):
        unavailable = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com",
            503,
            "Service Unavailable",
            {"Retry-After": "3600"},
            None,
        )
        request = build_gemini_request({}, "secret-key", "gemini-3.8-flash")
        with (
            patch("wave_app.gemini_http.urllib.request.urlopen", side_effect=unavailable),
            patch("wave_app.gemini_http.time.sleep") as sleep,
        ):
            with self.assertRaises(GeminiServiceUnavailableError) as context:
                open_gemini_url(request, timeout=5, max_retries=2)
        self.assertEqual(context.exception.retry_after_seconds, 3600.0)
        self.assertEqual(context.exception.attempts, 1)
        sleep.assert_not_called()

    def test_long_429_is_deferred_without_sleeping_for_daily_quota(self):
        rate_limit = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com",
            429,
            "Too Many Requests",
            {"Retry-After": "3600"},
            None,
        )
        request = build_gemini_request({}, "secret-key", "gemini-3.8-flash")
        with patch("wave_app.gemini_http.urllib.request.urlopen", side_effect=rate_limit):
            with self.assertRaises(GeminiRateLimitError) as context:
                open_gemini_url(request, timeout=5, max_retries=0)
        self.assertEqual(context.exception.retry_after_seconds, 3600.0)
        self.assertEqual(context.exception.attempts, 1)


if __name__ == "__main__":
    unittest.main()
