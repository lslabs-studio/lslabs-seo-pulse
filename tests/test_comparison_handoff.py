"""The low-level API must retain the same gaps the weekly report sees."""
import pytest

from seo_pulse_mcp import server
from seo_pulse_mcp.connectors.fixture import FixtureGSCConnector


@pytest.mark.parametrize(("end", "comparable"), [("2026-10-11", True), ("2026-10-12", False)])
def test_coverage_survives_a_round_trip_from_details_to_alerts(end, comparable):
    control = server.gsc_compare_weeks(end, ["date"])
    detail = server.gsc_compare_weeks(end)
    baseline = {"gsc_site": [{"clicks": 70, "impressions": 700, "position": 5}]}
    for result in (detail, control):
        periods = [{"gsc": detail[p], "gsc_site": control[p], "data_quality": result["data_quality"][p]}
                   for p in ("current", "previous")]
        findings = server.detect_anomalies(*periods)
        assert ({"A3", "A4"} <= {f["rule"] for f in findings}) == comparable
        assert result["fixture"] and result["gsc_comparable"] == comparable
        assert result["data_quality"]["current"]["gsc_missing_dates"] == ([] if comparable else [end])
        assert result["data_quality"]["previous"]["gsc_returned_days"] == 7
        assert result["data_quality"]["current"]["gsc_comparable"] == comparable
        assert _search_alerts(findings) == _search_alerts(server.weekly_report(end)["findings"])
        # This fixture lacks a four-week baseline. Supply an independent one to exercise A1 and A2.
        periods[0]["baseline"] = baseline
        site_alerts = {"A1", "A2"} & _search_alerts(server.detect_anomalies(*periods))
        assert site_alerts == ({"A1", "A2"} if comparable else set())


def _search_alerts(findings):
    return {item["rule"] for item in findings} & {"A1", "A2", "A3", "A4", "A5", "A6"}


def test_previous_gap_cannot_be_overridden_by_a_true_caller_flag():
    data = server.gsc_compare_weeks("2026-10-11")
    findings = server.detect_anomalies(
        {"gsc": data["current"], "gsc_comparable": True},
        {"gsc": data["previous"], "data_quality": {"gsc_comparable": False}},
    )
    assert not any(f["rule"] in {"A3", "A4"} for f in findings)


def test_query_specific_dates_are_never_used_to_prove_property_coverage(monkeypatch):
    calls = []
    original = FixtureGSCConnector.query

    def observe(self, start, end, dimensions, filters=None):
        calls.append((tuple(dimensions), filters))
        return original(self, start, end, dimensions, filters)

    monkeypatch.setattr(FixtureGSCConnector, "query", observe)
    result = server.gsc_compare_weeks("2026-10-11", ["date"], {"query": "not in this sample"})
    assert result["current"] == [] and result["previous"] == []
    assert result["data_quality"]["current"]["gsc_returned_days"] == 7
    assert calls.count((("date",), None)) == 1


@pytest.mark.parametrize("tool,args", [
    (server.gsc_query, ("2026-10-05", "2026-10-11", ["date"])),
    (server.gsc_compare_weeks, ("2026-10-11",)),
    (server.ga4_report, ("2026-10-05", "2026-10-11")),
    (server.ga4_compare_weeks, ("2026-10-11",)),
])
def test_detail_tools_never_attribute_examples_to_a_supplied_client(tool, args):
    with pytest.raises(ValueError, match="example.com"):
        tool(*args, site_url="sc-domain:client.invalid")


def test_fixture_scope_survives_real_defaults_and_rejects_mismatched_ids(monkeypatch):
    monkeypatch.setenv("SEO_PULSE_PRODUCTION_HOSTS", "client.invalid")
    with pytest.raises(ValueError, match="example.com"):
        server.ga4_compare_weeks("2026-10-11", property_id="222")
    with pytest.raises(ValueError, match="example.com"):
        server.ga4_compare_weeks("2026-10-11", production_hosts=["client.invalid"])
    weeks = server.ga4_compare_weeks("2026-10-11")
    assert weeks["fixture"] and weeks["channels_comparable"]
    assert weeks["channel_sessions"]["current"]["Organic Search"] == 140
    sample = server.ga4_report("2026-10-05", "2026-10-11", include_metadata=True)
    assert sample["fixture"] and sample["data_quality"]["ga4_evaluable"]
