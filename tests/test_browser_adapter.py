import unittest
from unittest.mock import Mock

from wave_app.browser_adapter import _screen_element_type, _screen_role


class BrowserRoleMappingTests(unittest.TestCase):
    def test_native_select_maps_to_input_role_and_combobox_type(self):
        self.assertEqual(_screen_role("combobox", "select"), "input")
        self.assertEqual(_screen_element_type("combobox", "select"), "combobox")

    def test_page_document_maps_to_text_not_input(self):
        self.assertEqual(_screen_role("document", "document"), "text")

    def test_button_and_link_roles_map_to_interactive_controls(self):
        self.assertEqual(_screen_role("button", "button"), "interactive_control")
        self.assertEqual(_screen_role("link", "a"), "interactive_control")

    def test_textbox_maps_to_input(self):
        self.assertEqual(_screen_role("textbox", "input"), "input")


    def test_blank_textarea_matches_semantic_text_entry_label(self):
        from wave_app.browser_adapter import _browser_target_name_matches
        self.assertTrue(_browser_target_name_matches(
            {"name": "", "tag": "textarea", "state": {}}, "Editable text area"
        ))
        self.assertFalse(_browser_target_name_matches(
            {"name": "", "tag": "input", "state": {"input_type": "password"}},
            "Editable text area",
        ))

    def test_browser_key_names_match_playwright_select_navigation(self):
        from wave_app.browser_adapter import _playwright_key
        self.assertEqual(_playwright_key("UP"), "ArrowUp")
        self.assertEqual(_playwright_key("DOWN"), "ArrowDown")
        self.assertEqual(_playwright_key("HOME"), "Home")
        self.assertEqual(_playwright_key("END"), "End")
        self.assertEqual(_playwright_key("CTRL+SHIFT+N"), "Control+Shift+N")
        self.assertEqual(_playwright_key("ALT+LEFT"), "Alt+ArrowLeft")

    def test_safe_url_removes_credentials_query_and_fragment(self):
        from wave_app.browser_adapter import _safe_url
        self.assertEqual(
            _safe_url("https://user:pass@example.com/path?token=secret#fragment"),
            "https://example.com/path",
        )


class ActiveChromeTabSelectionTests(unittest.TestCase):
    def test_observed_url_disambiguates_multiple_visible_chrome_windows(self):
        from wave_app.browser_adapter import ChromeCdpAdapter

        first = Mock()
        first.is_closed.return_value = False
        first.evaluate.return_value = "visible"
        first.url = "https://example.com/"
        first.title.return_value = "Example"
        second = Mock()
        second.is_closed.return_value = False
        second.evaluate.return_value = "visible"
        second.url = "https://pharmarag.vercel.app/query?session=secret"
        second.title.return_value = "PharmaRAG"
        context = Mock()
        context.pages = [first, second]
        browser = Mock()
        browser.contexts = [context]
        adapter = ChromeCdpAdapter()
        adapter._browser = browser

        selected = adapter._active_page(
            expected_url="https://pharmarag.vercel.app/query"
        )
        self.assertIs(selected, second)


class BrowserConnectionLifecycleTests(unittest.TestCase):
    def test_connect_uses_existing_chrome_channel_and_disconnects_client(self):
        from wave_app.browser_adapter import ChromeCdpAdapter

        page = Mock()
        page.is_closed.return_value = False
        page.title.return_value = "PharmaRAG"
        page.url = "https://pharmarag.vercel.app/"
        page.evaluate.return_value = "visible"
        context = Mock()
        context.pages = [page]
        browser = Mock()
        browser.contexts = [context]
        chromium = Mock()
        chromium.connect_over_cdp.return_value = browser
        playwright = Mock()
        playwright.chromium = chromium
        adapter = ChromeCdpAdapter(playwright_factory=lambda: playwright)
        tabs = adapter.connect()
        chromium.connect_over_cdp.assert_called_once_with("chrome", timeout=30000, no_defaults=True, is_local=True)
        self.assertEqual(tabs[0]["url"], "https://pharmarag.vercel.app/")
        adapter.disconnect()
        playwright.stop.assert_called_once()
        browser.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
