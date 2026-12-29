"""Process-wide language for generated messages, never for source data."""
import os


def language() -> str:
    value = os.environ.get("SEO_PULSE_LANGUAGE", "zh-TW").strip().lower()
    if value not in {"en", "zh-tw"}:
        raise ValueError("SEO_PULSE_LANGUAGE must be en or zh-TW")
    return "en" if value == "en" else "zh-TW"


def tr(zh: str, en: str) -> str:
    return en if language() == "en" else zh
