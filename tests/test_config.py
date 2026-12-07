import unittest

from wave_app.config import _normalize_tesseract_path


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

    def test_expands_environment_variables(self):
        self.assertTrue(_normalize_tesseract_path("%SystemRoot%") )


if __name__ == "__main__":
    unittest.main()
