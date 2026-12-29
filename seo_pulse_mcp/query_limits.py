"""Source row budgets shared by Google adapters and offline configuration checks."""
from collections.abc import Mapping


def query_limit(env: Mapping[str, str], *, hosted: bool) -> int:
    """Return the raw-row budget for a single source query before host filtering."""
    default = 5_000 if hosted else 50_000
    try:
        limit = int(env.get("SEO_PULSE_MAX_ROWS", str(default)))
    except (ValueError, TypeError):
        raise ValueError("SEO_PULSE_MAX_ROWS must be an integer between 1 and 100000") from None
    if not 1 <= limit <= 100_000:
        raise ValueError("SEO_PULSE_MAX_ROWS must be between 1 and 100000")
    return limit
