"""Process-wide language for generated messages, never for source data."""
import os
from contextvars import ContextVar


sample_language = ContextVar("sample_language", default=None)


def language(env=None) -> str:
    env = os.environ if env is None else env
    value = env.get("SEO_PULSE_LANGUAGE", "zh-TW").strip().lower()
    if value not in {"en", "zh-tw"}:
        raise ValueError("SEO_PULSE_LANGUAGE must be en or zh-TW")
    return "en" if value == "en" else "zh-TW"


def tr(zh: str, en: str) -> str:
    return en if (sample_language.get() or language()) == "en" else zh
