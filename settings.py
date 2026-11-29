import json
import os
import re
import tempfile
from pathlib import Path


DEFAULT_PREFERENCES = {"theme": "dark", "accent": "#3478F6"}
ACCENT_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


def color_luminance(color):
    if not isinstance(color, str) or not ACCENT_PATTERN.fullmatch(color):
        raise ValueError("Color must be a six-digit hex value")
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first, second):
    first_luminance = color_luminance(first)
    second_luminance = color_luminance(second)
    lighter = max(first_luminance, second_luminance)
    darker = min(first_luminance, second_luminance)
    return (lighter + 0.05) / (darker + 0.05)


def readable_text_color(background):
    dark = "#101827"
    light = "#FFFFFF"
    if contrast_ratio(dark, background) >= contrast_ratio(light, background):
        return dark
    return light


def readable_accent_color(accent, surface, normal_text):
    return accent if contrast_ratio(accent, surface) >= 4.5 else normal_text


def preferences_path():
    app_data = os.environ.get("APPDATA")
    base = Path(app_data) if app_data else Path.home() / ".config"
    return base / "LaptopUsageTracker" / "settings.json"


def load_preferences(path=None):
    file_path = Path(path) if path is not None else preferences_path()
    try:
        with file_path.open(encoding="utf-8") as file:
            preferences = json.load(file)
    except FileNotFoundError:
        return dict(DEFAULT_PREFERENCES)
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("Could not read theme preferences: {}".format(error)) from error

    if not isinstance(preferences, dict):
        raise RuntimeError("Theme preferences must be a JSON object")
    theme = preferences.get("theme", DEFAULT_PREFERENCES["theme"])
    accent = preferences.get("accent", DEFAULT_PREFERENCES["accent"])
    if theme not in {"dark", "light"} or not isinstance(accent, str) or not ACCENT_PATTERN.fullmatch(accent):
        raise RuntimeError("Theme preferences contain an invalid theme or accent color")
    return {"theme": theme, "accent": accent}


def save_preferences(preferences, path=None):
    theme = preferences.get("theme")
    accent = preferences.get("accent")
    if theme not in {"dark", "light"} or not isinstance(accent, str) or not ACCENT_PATTERN.fullmatch(accent):
        raise ValueError("Theme must be dark or light and accent must be a hex color")

    file_path = Path(path) if path is not None else preferences_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=file_path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            json.dump({"theme": theme, "accent": accent}, file, indent=2)
            file.write("\n")
        os.replace(temporary_path, file_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
