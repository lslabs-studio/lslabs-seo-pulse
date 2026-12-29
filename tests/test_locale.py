"""Only generated prose changes language. Search queries and evidence stay intact."""
import re

import pytest

from seo_pulse_mcp import server
from seo_pulse_mcp.branding import footer
from seo_pulse_mcp.render import render_markdown
from seo_pulse_mcp.report import _ga4_quality_flags
from seo_pulse_mcp.rules import RULE_LABELS


@pytest.fixture
def english(monkeypatch):
    monkeypatch.setenv("SEO_PULSE_CONNECTOR", "fixture")
    monkeypatch.setenv("SEO_PULSE_LANGUAGE", "en")


def assert_english(text):
    assert text and not re.search(r"[\u4e00-\u9fff]", text), text


@pytest.mark.usefixtures("english")
@pytest.mark.parametrize("end", ["2026-10-11", "2026-10-12", "2027-01-01"])
def test_report_messages_preserve_data_quality(end):
    report = server.weekly_report(end)
    for warning in report["warnings"]:
        assert_english(warning)
    for item in report["not_evaluated"]:
        assert_english(item["reason"])
    for finding in report["findings"]:
        assert_english(finding["possible_cause"])
        assert_english(finding["recommendation"])
        if finding.get("evidence_note"):
            assert_english(finding["evidence_note"])
    if end == "2026-10-12":
        assert any("2026-10-12" in warning and "6/7" in warning for warning in report["warnings"])
        assert report["totals"]["gsc"]["change_pct"]["clicks"] is None


@pytest.mark.usefixtures("english")
def test_quality_flags_include_missing_unknown_and_restricted_metadata():
    metadata = {"subject_to_thresholding": True, "data_loss_from_other_row": True,
                "sampling_metadatas": [{"sample": 10}], "data_truncation_reasons": ["limit"],
                "empty_reason": "CUSTOM_REASON"}
    flags = _ga4_quality_flags({}, [None, {}, metadata])
    for flag in flags:
        assert_english(flag)
    assert {"sampling_metadatas", "data_truncation_reasons", "CUSTOM_REASON"} <= {
        word.strip(".") for flag in flags for word in flag.split()
    }


@pytest.mark.usefixtures("english")
@pytest.mark.parametrize("question", ["search", "traffic", "actions", "google_outcomes"])
@pytest.mark.parametrize("end", ["2026-10-11", "2026-10-12", "2027-01-01"])
def test_checkup_includes_english_limits_and_actions(question, end):
    result = server.website_checkup(question, end_date=end)
    assert_english(result["next_step"])
    assert_english(result["answer"])
    assert result["answer"].startswith("[Sample data] ")
    assert result["answer"].endswith(result["next_step"])
    assert result["source"] in result["answer"] and end in result["answer"]
    if question == "google_outcomes":
        assert "order" in result["answer"] and "causation" in result["answer"]
    for limit in result["limits"]:
        assert_english(limit)
    if question == "search" and end == "2026-10-12":
        assert "2026-10-12" in result["next_step"]
        assert result["decision"]["priority"] == "check_coverage"
        assert "%" not in result["answer"] and "64" in result["answer"] and "24" in result["answer"]


def test_language_changes_only_generated_text(monkeypatch, english):
    report = server.weekly_report("2026-10-11")
    search = server.website_checkup("search", end_date="2026-10-11")
    md = server.weekly_report("2026-10-11", format="markdown")
    assert md.startswith("# LS-Labs SEO Pulse\n")
    assert "This week 2026-10-05" in md and "Last week 2026-09-28" in md
    assert "Prior 4-week average" in md and md.count("> AI:") == 2
    assert "| Clicks | 28 | 70 | -60.0% |" in md
    assert "A10 Organic search sessions fell" in md
    assert "## Data quality" in md and "A13" in md and "7/28" in md
    query = report["top_queries"][0]["entity"]
    assert query in md and "假資料" in query
    assert_english(md.replace(query, ""))
    assert "60.0%" in search["answer"] and "impressions" in search["answer"]
    monkeypatch.setenv("SEO_PULSE_LANGUAGE", "zh-TW")
    default = server.weekly_report("2026-10-11")
    zh = server.website_checkup("search", end_date="2026-10-11")
    for key in ("totals", "top_queries", "top_pages", "periods", "priority_counts", "data_scope"):
        assert report[key] == default[key]
    for key in ("metrics", "periods", "decision", "scope", "status"):
        assert search[key] == zh[key]


def test_english_rule_labels_and_literal_queries(english):
    report = server.weekly_report("2026-10-11")
    report["findings"] = [{**report["findings"][0], "rule": rule, "entity": "a|b"} for rule in RULE_LABELS]
    md = render_markdown(report)
    assert r"a\|b" in md
    for key in RULE_LABELS:
        assert re.search(rf"\| {key} [A-Za-z]", md)
    report["findings"] = [{**report["findings"][0], "rule": "A4", "entity": "site"}]
    assert "| site |" in render_markdown(report)


def test_unknown_values_cannot_read_as_zero_or_published_data(english):
    result = server.website_checkup("google_outcomes", end_date="2027-03-28")
    assert "no count" in result["answer"]
    assert "count was unknown previously and unknown this period" in result["answer"]
    assert "%" not in result["answer"]
    md = server.weekly_report("2027-03-28", format="markdown")
    assert "No data this week" in md and "Unavailable" in md
    assert "sample data" in md and "2027-03-28" in md


@pytest.mark.parametrize("locale", ["en", "zh-TW"])
def test_branding_is_optional_independently_of_language(monkeypatch, locale):
    monkeypatch.setenv("SEO_PULSE_LANGUAGE", locale)
    monkeypatch.setenv("SEO_PULSE_BRANDING", "off")
    md = server.weekly_report("2026-10-11", format="markdown")
    assert "LS-Labs" not in md and "lslabs.tw" not in md and "utm_" not in md
    assert "\n---\n" not in md and not footer("cloud")
    assert "| 28 | 70 | -60.0% |" in md
    monkeypatch.setenv("SEO_PULSE_BRANDING", "on")
    assert "utm_content=cloud" in footer("cloud")
    assert "utm_content=local" in server.weekly_report("2026-10-11", format="markdown")


@pytest.mark.parametrize("key", ["SEO_PULSE_LANGUAGE", "SEO_PULSE_BRANDING"])
def test_invalid_output_preferences_are_explicit(monkeypatch, key):
    monkeypatch.setenv(key, "typo")
    with pytest.raises(ValueError, match=key):
        server.weekly_report("2026-10-11", format="markdown")


def test_english_fixture_discloses_ignored_property(english):
    result = server.weekly_report("2026-10-11", property_id="123456789")
    assert_english(result["warnings"][0])
    assert "example.com" in result["warnings"][0]


@pytest.mark.anyio
async def test_english_server_instructions_and_opt_out(monkeypatch, english):
    from mcp.shared.memory import create_connected_server_and_client_session

    monkeypatch.setenv("SEO_PULSE_BRANDING", "off")
    async with create_connected_server_and_client_session(server.build_mcp()) as client:
        init = await client.initialize()
        tools = (await client.list_tools()).tools
    assert len(tools) == 9
    for tool in tools:
        assert tool.title and tool.description
        assert_english(tool.title + tool.description)
        assert tool.annotations.title == tool.title
        assert tool.annotations.openWorldHint == (tool.name != "detect_anomalies")
    assert not init.serverInfo.websiteUrl and not init.serverInfo.icons
    assert_english(init.instructions)
    assert len(init.instructions) <= 2000
    assert all(phrase in init.instructions for phrase in (
        "list_sites", "siteUrl", "list_ga4_properties", "website_checkup", "end_date", "fixture",
        "data_quality", "weekly_report", "truncated", "channel_sessions", "channels_comparable", "> AI:",
    ))
    assert "LS-Labs" not in init.instructions
