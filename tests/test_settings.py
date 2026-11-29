import tempfile
import unittest
from pathlib import Path

from settings import DEFAULT_PREFERENCES, load_preferences, save_preferences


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


if __name__ == "__main__":
    unittest.main()
