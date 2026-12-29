"""Only generated prose changes language. Search queries and evidence stay intact."""
import re

import pytest

from seo_pulse_mcp import server
from seo_pulse_mcp.report import _ga4_quality_flags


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
    for limit in result["limits"]:
        assert_english(limit)
    if question == "search" and end == "2026-10-12":
        assert "2026-10-12" in result["next_step"]
        assert result["decision"]["priority"] == "check_coverage"
