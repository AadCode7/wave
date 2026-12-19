import unittest

from wave_app.app_coordinate_profiles import profile_for_app, profile_point, window_bounds


class AppCoordinateProfileTests(unittest.TestCase):
    def test_notepad_uses_existing_window_bounds_and_document_point(self):
        window = {"bounds": {"x": 100, "y": 80, "width": 1000, "height": 700}}
        self.assertEqual(profile_point(window, "Untitled - Notepad"), (600, 430))

    def test_chrome_profile_is_inside_existing_window(self):
        window = {"x": 20, "y": 30, "width": 1400, "height": 900}
        self.assertEqual(profile_point(window, "Google Chrome"), (720, 111))

    def test_window_bounds_support_rect_and_direct_fields(self):
        self.assertEqual(
            window_bounds({"rect": {"x": 1, "y": 2, "width": 3, "height": 4}}),
            {"x": 1, "y": 2, "width": 3, "height": 4},
        )
        self.assertEqual(
            window_bounds({"x": 5, "y": 6, "width": 7, "height": 8}),
            {"x": 5, "y": 6, "width": 7, "height": 8},
        )

    def test_unknown_application_uses_generic_profile(self):
        self.assertEqual(profile_for_app("Some Editor")["name"], "generic")


    def test_notepad_uses_client_area_below_window_chrome(self):
        window = {
            "bounds": {"x": 0, "y": 0, "width": 960, "height": 540},
            "client_bounds": {"x": 8, "y": 38, "width": 944, "height": 494},
        }
        self.assertEqual(profile_point(window, "Untitled - Notepad"), (480, 285))



if __name__ == "__main__":
    unittest.main()
