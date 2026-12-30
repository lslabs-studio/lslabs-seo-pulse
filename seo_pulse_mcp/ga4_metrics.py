"""GA4 counts for rows already filtered to the requested hosts."""
from collections import defaultdict


def observed_total(rows, metric):
    """An empty segment or a missing measurement is unknown. Recorded zeros count."""
    total = None
    for row in rows:
        value = row.get(metric)
        if value is None:
            return None
        total = value if total is None else total + value
    return total


def channel_sessions(rows):
    counts = defaultdict(int)
    for row in rows:
        counts[row["sessionDefaultChannelGroup"]] += row["sessions"]
    return dict(counts)


def organic_rows(rows, source=None):
    return (row for row in rows if row.get("sessionDefaultChannelGroup") == "Organic Search"
            and (source is None or row.get("sessionSource") == source))


def organic_sessions(rows, source=None):
    return observed_total(organic_rows(rows, source), "sessions")


def ai_sessions(rows, sources):
    return observed_total((row for row in rows if row.get("sessionSource") in sources), "sessions")


def key_events(rows):
    return observed_total(rows, "keyEvents")
