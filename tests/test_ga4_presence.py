"""The same observed rows must tell the same story across tools and Markdown."""
import pytest

from seo_pulse_mcp import server
from seo_pulse_mcp.connectors.fixture import FixtureGA4Connector, FixtureGSCConnector
from seo_pulse_mcp.render import render_markdown


@pytest.fixture
def sources(monkeypatch):
    monkeypatch.setenv("SEO_PULSE_CONNECTOR", "fixture")
    gsc, ga4 = FixtureGSCConnector(), FixtureGA4Connector()
    monkeypatch.setattr(server, "get_connectors", lambda *a, **kw: (gsc, ga4))
    return gsc, ga4


def current_production(ga4):
    return [r for r in ga4.data["ga4"] if r["hostName"] == "example.com" and r["date"] >= "2026-10-05"]


@pytest.mark.parametrize("variant,organic,google", [("direct", None, None), ("bing", 140, None), ("zero", 0, 0)])
def test_organic_requires_matching_rows_but_explicit_zero_remains_measurable(sources, variant, organic, google):
    for row in current_production(sources[1]):
        if variant == "direct":
            row.update(sessionDefaultChannelGroup="Direct", sessionSource="(direct)")
        elif variant == "bing":
            row.update(sessionSource="bing")
        else:
            row.update(sessions=0)
    check = server.website_checkup("google_outcomes")
    report = server.weekly_report()
    totals = report["totals"]["ga4"]
    assert totals["current"]["organic_sessions"] == organic
    assert totals["current"]["google_organic_sessions"] == check["metrics"]["sessions"]["current"] == google
    assert totals["change_pct"]["google_organic_sessions"] == check["metrics"]["sessions"]["change_pct"]
    assert check["decision"]["can_compare"] == (google is not None)
    rules = {item["rule"] for item in report["findings"]}
    assert ("A10" in rules) == (organic is not None)
    assert "A11" in rules  # a missing channel must not disable independent all-host totals
    if variant == "direct":
        assert "A10" in {item["rules"] for item in report["not_evaluated"]}
        assert totals["change_pct"]["organic_sessions"] is None
        assert "| 自然搜尋 sessions | — | 280 | 無法計算 |" in render_markdown(report)
        assert "-100.0%" not in render_markdown(report)
        pair = server.ga4_compare_weeks("2026-10-11")
        assert "Organic Search" not in pair["channel_sessions"]["current"]
    elif variant == "zero":
        assert totals["change_pct"]["organic_sessions"] == -100
        assert "| Google 自然搜尋 sessions | 0 | 280 | -100.0% |" in render_markdown(report)


@pytest.mark.parametrize("old,new", [(8, None), (None, 8), (0, 8), (8, 0)])
def test_ai_source_absence_and_zero_are_distinct_in_both_periods(sources, old, new):
    analytics = sources[1]
    for day, value in (("2026-09-28", old), ("2026-10-05", new)):
        if value is not None:
            analytics.data["ga4"].append(dict(current_production(analytics)[0], date=day, sessions=value,
                                               sessionSource="chatgpt.com", sessionDefaultChannelGroup="Referral"))
    report = server.weekly_report()
    totals = report["totals"]["ga4"]
    assert totals["previous"]["ai_sessions"] == old
    assert totals["current"]["ai_sessions"] == new
    assert totals["change_pct"]["ai_sessions"] == (-100 if new == 0 else None)
    assert ("A12" in {item["rule"] for item in report["findings"]}) == (None not in (old, new))
    assert ("A12" in {item["rules"] for item in report["not_evaluated"]}) == (None in (old, new))


def test_one_missing_event_value_cannot_turn_into_a_drop(sources):
    current_production(sources[1])[0].pop("keyEvents")
    report = server.weekly_report()
    assert report["totals"]["ga4"]["current"]["key_events"] is None
    assert "A11" not in {item["rule"] for item in report["findings"]}
    assert "A11" in {item["rules"] for item in report["not_evaluated"]}
    check = server.website_checkup("actions")
    assert check["status"] == "insufficient_data" and check["metrics"]["key_events"]["current"] is None
    assert server.website_checkup("traffic")["metrics"]["sessions"]["change_pct"] == -50


def test_a13_does_not_compare_missing_google_rows_against_gsc(sources):
    current = dict(ga4=[dict(current_production(sources[1])[0], sessionSource="bing")],
                   gsc_site=[dict(clicks=100)], ga4_evaluable=True, cross_source_comparable=True)
    assert not server.detect_anomalies(current, current, {"minimums": {"A13": 0}})


def test_ai_totals_describe_the_source_independently_of_the_channel(sources, monkeypatch):
    monkeypatch.setenv("SEO_PULSE_LANGUAGE", "en")
    row = current_production(sources[1])[0]
    row.update(sessionSource="chatgpt.com", sessionDefaultChannelGroup="Unassigned")
    markdown = server.weekly_report(format="markdown")
    assert "| Sessions from AI sources | 20 | — | Unavailable |" in markdown
    assert "Skipped A12." in markdown


@pytest.mark.parametrize("language", ["zh-TW", "en"])
def test_daily_observation_never_uses_the_previous_day_as_last_week(sources, monkeypatch, language):
    monkeypatch.setenv("SEO_PULSE_LANGUAGE", language)
    for name, connector in zip(("gsc", "ga4"), sources, strict=True):
        connector.data[name] = [row for row in connector.data[name] if row["date"] != "2026-10-07"]
    report = server.weekly_report()
    gaps = [item for item in report["findings"] if item["rule"] == "A14"]
    assert {item["entity"] for item in gaps} == {"gsc:2026-10-07", "ga4:2026-10-07"}
    for item in gaps:
        assert item["current"] is item["previous"] is item["change_pct"] is None
        assert all(day in item["evidence_note"] for day in ("2026-10-06", "2026-10-08"))
        assert f'| {item["entity"]} | — | — |' in render_markdown(report)
