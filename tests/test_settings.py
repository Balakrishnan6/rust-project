import tempfile
import unittest
from pathlib import Path

from settings import (
    DEFAULT_PREFERENCES,
    load_preferences,
    readable_text_color,
    save_preferences,
)


class SettingsTests(unittest.TestCase):
    def test_preferences_load_default_and_persist_theme(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            self.assertEqual(load_preferences(path), DEFAULT_PREFERENCES)

            expected = {"theme": "light", "accent": "#102030"}
            save_preferences(expected, path)

            self.assertEqual(load_preferences(path), expected)

    def test_rejects_invalid_accent(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            with self.assertRaises(ValueError):
                save_preferences({"theme": "dark", "accent": "blue"}, path)

    def test_accent_text_stays_readable_on_light_and_dark_colors(self):
        self.assertEqual(readable_text_color("#00FFFF"), "#101827")
        self.assertEqual(readable_text_color("#102030"), "#FFFFFF")


if __name__ == "__main__":
    unittest.main()
