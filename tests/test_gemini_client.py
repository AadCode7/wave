import json
import unittest
from unittest.mock import MagicMock, patch

from wave_app.config import AppConfig
from wave_app.gemini_client import GeminiInterpreter
from wave_app.screen_graph import ScreenSnapshot


class GeminiInterpreterTests(unittest.TestCase):
    def test_screen_question_uses_gemini_and_returns_candidate_text(self):
        config = AppConfig(
            enable_gemini=True,
            gemini_api_key="test-key",
            gemini_model="gemini-3.8-flash",
        )
        snapshot = ScreenSnapshot.create(1000, 800)
        response_payload = {
            "candidates": [{
                "content": {"parts": [{"text": "The screen shows a blank Notepad document."}]}
            }]
        }
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(response_payload).encode("utf-8")
        response.__exit__.return_value = False
        with (
            patch("wave_app.gemini_client.build_gemini_request", return_value=object()) as build_request,
            patch("wave_app.gemini_client.open_gemini_url", return_value=response),
        ):
            answer = GeminiInterpreter(config).interpret("What is on screen?", snapshot)
        self.assertEqual(answer, "The screen shows a blank Notepad document.")
        payload = build_request.call_args.args[0]
        self.assertEqual(len(payload["contents"][0]["parts"]), 1)
        self.assertIn("text", payload["contents"][0]["parts"][0])
        self.assertNotIn("inlineData", json.dumps(payload))

    def test_screen_question_explains_missing_gemini_configuration(self):
        answer = GeminiInterpreter(AppConfig()).interpret(
            "What is on screen?", ScreenSnapshot.create(1000, 800), object()
        )
        self.assertIn("GEMINI_API_KEY", answer)


if __name__ == "__main__":
    unittest.main()
