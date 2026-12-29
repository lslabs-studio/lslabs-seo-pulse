"""GA4 counts for rows already filtered to the requested hosts."""
from collections import defaultdict


def channel_sessions(rows):
    counts = defaultdict(int)
    for row in rows:
        counts[row["sessionDefaultChannelGroup"]] += row["sessions"]
    return dict(counts)


def organic_sessions(rows, source=None):
    return sum(row.get("sessions", 0) for row in rows
               if row.get("sessionDefaultChannelGroup") == "Organic Search"
               and (source is None or row.get("sessionSource") == source))


def ai_sessions(rows, sources):
    return sum(row.get("sessions", 0) for row in rows if row.get("sessionSource") in sources)


def key_events(rows):
    return sum(row.get("keyEvents", 0) for row in rows)
