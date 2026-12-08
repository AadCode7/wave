import json
import unittest

from wave_app.groq_http import GROQ_USER_AGENT, build_groq_request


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


if __name__ == "__main__":
    unittest.main()
