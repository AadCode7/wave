import os
import unittest
from unittest.mock import patch


from wave_app.config import AppConfig, _normalize_tesseract_path


class TesseractPathTests(unittest.TestCase):
    def test_repairs_tab_escape_from_double_quoted_dotenv_value(self):
        self.assertEqual(
            _normalize_tesseract_path("C:\\Program Files\\Tesseract-OCR\tesseract.exe"),
            "C:\\Program Files\\Tesseract-OCR\\tesseract.exe",
        )

    def test_preserves_normal_windows_path(self):
        self.assertEqual(
            _normalize_tesseract_path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        )

    def test_gemini_configuration_is_loaded_and_preferred(self):
        with patch.dict(os.environ, {
            "WAVE_ENABLE_GEMINI": "true",
            "GEMINI_API_KEY": "test-gemini-key",
            "GEMINI_MODEL": "gemini-3.8-flash",
            "GEMINI_TIMEOUT_SECONDS": "45",
            "WAVE_ENABLE_GROQ": "true",
            "GROQ_API_KEY": "legacy-key",
            "GROQ_MODEL": "legacy-model",
        }, clear=True):
            config = AppConfig.from_environment()
        self.assertTrue(config.gemini_ready)
        self.assertEqual(config.gemini_model, "gemini-3.8-flash")
        self.assertEqual(config.gemini_timeout_seconds, 45)
        self.assertEqual(config.safe_summary()["model_provider"], "gemini")

    def test_gemini_is_not_ready_without_api_key(self):
        config = AppConfig(enable_gemini=True, gemini_model="gemini-3.8-flash")
        self.assertFalse(config.gemini_ready)

    def test_expands_environment_variables(self):
        self.assertTrue(_normalize_tesseract_path("%SystemRoot%") )

    def test_event_driven_and_pharmarag_policy_defaults(self):
        config = AppConfig.from_environment()
        self.assertEqual(config.max_uia_items, 1500)
        self.assertTrue(config.auto_approve_pharmarag_low_risk)
        self.assertEqual(config.safe_summary()["capture_mode"], "event_driven")


if __name__ == "__main__":
    unittest.main()
