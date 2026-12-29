"""Google SDK request shapes and local cutoffs, using no accounts or network."""
from datetime import date, timedelta
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("googleapiclient", reason="Install the google extra for connector tests")
from google.analytics.data_v1beta.types import RunReportRequest, RunReportResponse
from seo_pulse_mcp import server
from seo_pulse_mcp.connectors import google as g

START, END = "2026-10-05", "2026-10-11"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("SEO_PULSE_CONNECTOR", "fixture")
    monkeypatch.delenv("SEO_PULSE_MAX_ROWS", raising=False)
    with patch("socket.socket.connect", side_effect=AssertionError("No network")):
        yield


def _search(size, hosted=False):
    client = Mock()
    calls = []

    def query(siteUrl, body):
        calls.append(body)
        start = body["startRow"]
        stop = min(size, start + body["rowLimit"])
        return Mock(execute=Mock(return_value={"rows": [{"keys": [str(i)]} for i in range(start, stop)]}))

    client.searchanalytics.return_value.query.side_effect = query
    connector = g.GoogleGSCConnector(Mock(return_value=client), "sc-domain:example.org", Mock(),
                                    credential_context=object() if hosted else None)
    return connector, calls


def _analytics(*pages, sources=None):
    client = Mock()
    names = iter(sources if sources is not None else range(sum(size for size, _ in pages)))

    def row():
        values = ("20261011", "example.com", "Organic Search", str(next(names)))
        return {"dimension_values": [{"value": v} for v in values],
                "metric_values": [{"value": "20"}, {"value": "2.5"}]}

    client.run_report.side_effect = [
        RunReportResponse(rows=[row() for _ in range(size)], row_count=count,
                          metadata={"subject_to_thresholding": False, "time_zone": "Asia/Taipei"})
        for size, count in pages]
    return g.GoogleGA4Connector(Mock(return_value=client), "123", Mock()), client


def test_ga4_paginates_in_explicit_dimension_order_and_accepts_empty_reports():
    connector, client = _analytics((1, 2), (1, 2), (0, 0))
    assert len(connector.report(START, END)) == 2
    assert connector.report(START, END) == []
    for call in client.run_report.call_args_list:
        request = RunReportRequest(**call.kwargs["request"])
        assert [order.dimension.dimension_name for order in request.order_bys] == [
            "date", "hostName", "sessionDefaultChannelGroup", "sessionSource"]
        assert all(not order.desc for order in request.order_bys)


@pytest.mark.parametrize("pages", [[(3, 3)], [(2, 3), (1, 3)], [(1, 3)] * 3])
def test_ga4_repeated_dimensions_with_unchanged_row_count_block_channel_totals(monkeypatch, pages):
    connector, client = _analytics(*pages, (1, 1), sources=["a", "b", "a", "a"])
    monkeypatch.setattr(server, "get_connectors", lambda *args, **kwargs: (None, connector))
    result = server.ga4_compare_weeks(END)
    assert client.run_report.call_count == len(pages) + 1
    assert result["truncated"] and not result["channels_comparable"]
    quality = result["data_quality"]["current"]
    assert not quality["ga4_evaluable"] and quality["truncation_reason"] == "duplicate_dimensions"
    assert result["channel_sessions"] == {"current": None, "previous": {"Organic Search": 20}}
    assert len(result["current"]) == 3 - pages[-1][0]


@pytest.mark.parametrize("last", ["a", "c"])
def test_search_pagination_checks_full_keys_even_when_click_counts_change(monkeypatch, last):
    monkeypatch.setattr(g, "_PAGE_SIZE", 2)
    client = Mock()
    controls = [{"keys": [(date.fromisoformat(END) - timedelta(days=i)).isoformat()]}
                for i in reversed(range(14))]
    client.searchanalytics.return_value.query.return_value.execute.side_effect = [
        {"rows": [{"keys": ["same", "a"], "clicks": 3}, {"keys": ["same", "b"], "clicks": 2}]},
        {"rows": [{"keys": ["same", last], "clicks": 1}]},
        {"rows": []},
        *[{"rows": controls[i:i+2]} for i in range(0, 14, 2)],
        {"rows": []},
    ]
    connector = g.GoogleGSCConnector(Mock(return_value=client), "sc-domain:example.org", Mock())
    monkeypatch.setattr(server, "get_connectors", lambda *args, **kwargs: (connector, None))
    result = server.gsc_compare_weeks(END)
    assert result["previous"] == []
    if last == "c":
        assert not result["truncated"] and len(result["current"]) == 3
        assert result["gsc_comparable"]
        assert all(q["gsc_returned_days"] == 7 for q in result["data_quality"].values())
    else:
        assert result["truncated"] and len(result["current"]) == 2
        assert not result["gsc_comparable"]
        quality = result["data_quality"]["current"]
        assert quality["gsc_truncated"] and quality["truncation_reason"] == "duplicate_dimensions"


def test_repeated_search_controls_cannot_be_used_for_a_weekly_change():
    client = Mock()
    client.searchanalytics.return_value.query.return_value.execute.return_value = {
        "rows": [{"keys": [START], "clicks": 1}, {"keys": [START], "clicks": 2}]}
    connector = g.GoogleGSCConnector(Mock(return_value=client), "sc-domain:example.org", Mock())
    with pytest.raises(ValueError, match="truncated"):
        connector.query(START, END, ["date"])


@pytest.mark.parametrize("data_count,expected_calls,partial", [
    (1, [(0, 3)], False), (2, [(0, 3)], False), (3, [(0, 3)], True),
    (25000, [(0, 25000), (25000, 1)], False),
    (25001, [(0, 25000), (25000, 1)], True),
])
def test_gsc_looks_ahead_without_marking_exact_limits_as_partial(data_count, expected_calls, partial):
    connector, calls = _search(data_count)
    limit = 25000 if data_count >= 25000 else 2
    result = connector.query_with_metadata(START, END, ["query"], max_rows=limit)
    assert len(result["rows"]) == min(data_count, limit)
    assert bool(result["metadata"].get("truncated")) == partial
    assert [(b["startRow"], b["rowLimit"]) for b in calls] == expected_calls
    if partial:
        assert result["metadata"]["truncation_reason"] == "source_rows"


def test_gsc_default_stops_before_a_third_large_page_and_keeps_date_controls(monkeypatch):
    connector, calls = _search(200000)
    result = connector.query_with_metadata(START, END, ["query", "page"])
    assert len(result["rows"]) == 50000 and result["metadata"]["truncated"]
    assert [b["rowLimit"] for b in calls] == [25000, 25000, 1]
    hosted, _ = _search(5001, hosted=True)
    assert len(hosted.query_with_metadata(START, END, ["page"])["rows"]) == 5000
    monkeypatch.setenv("SEO_PULSE_MAX_ROWS", "2")
    control, calls = _search(56)
    assert len(control.query("2026-08-17", END, ["date"])) == 56
    assert calls[0]["aggregationType"] == "byProperty"
    with pytest.raises(ValueError, match="truncated"):
        connector.query(START, END, ["query"])


def test_tool_queries_request_only_the_preview_and_one_row(monkeypatch):
    connector, calls = _search(1000000)
    monkeypatch.setattr(server, "get_connectors", lambda *args, **kwargs: (connector, None))
    with pytest.raises(ValueError, match="gsc_compare_weeks"):
        server.gsc_query(START, END, ["query"])
    result = server.gsc_compare_weeks(END)
    assert [b["rowLimit"] for b in calls] == [201, 101, 101]
    assert result["truncated"] and result["data_quality"]["current"]["gsc_truncated"]
    assert result["data_quality"]["current"]["truncation_reason"] == "source_rows"


def test_date_only_control_keeps_tiny_detail_budget_out_of_weekly_comparisons(monkeypatch):
    monkeypatch.setenv("SEO_PULSE_MAX_ROWS", "2")
    connector, _ = _search(7)
    monkeypatch.setattr(server, "get_connectors", lambda *args, **kwargs: (connector, None))
    result = server.gsc_compare_weeks(END, ["date"])
    assert not result["truncated"] and len(result["current"]) == 7
    explicit = connector.query_with_metadata(START, END, ["date"], max_rows=2)
    assert explicit["metadata"]["truncated"] and len(explicit["rows"]) == 2


def test_page_budget_stops_without_starting_a_late_request(monkeypatch):
    monkeypatch.setattr(g, "_PAGE_SIZE", 2)
    search, calls = _search(4)
    ga4, client = _analytics((1, 3))
    with patch.object(g, "monotonic", side_effect=[0, 1, 21]):
        details = search.query_with_metadata(START, END, ["query"])
    with patch.object(g, "monotonic", side_effect=[0, 1, 21]):
        analytics = ga4.report_with_metadata(START, END)
    assert len(calls) == client.run_report.call_count == 1
    for page in (details, analytics):
        assert page["metadata"]["truncated"] and page["metadata"]["truncation_reason"] == "source_time"


@pytest.mark.parametrize("bad", ["0", "-1", "1.5", "false", "100001"])
def test_invalid_limits_fail_before_api_reads(monkeypatch, bad):
    monkeypatch.setenv("SEO_PULSE_MAX_ROWS", bad)
    search, calls = _search(5)
    ga4, client = _analytics((1, 1))
    with pytest.raises(ValueError, match="SEO_PULSE_MAX_ROWS"):
        search.query(START, END, ["query"])
    with pytest.raises(ValueError, match="SEO_PULSE_MAX_ROWS"):
        ga4.report(START, END)
    assert calls == []
    client.run_report.assert_not_called()


def test_ga4_row_count_distinguishes_exact_limit_from_partial_and_is_request_local(monkeypatch):
    monkeypatch.setenv("SEO_PULSE_MAX_ROWS", "2")
    connector, client = _analytics((1, 50), (1, 50), (2, 2), (2, 3))
    partial = connector.report_with_metadata(START, END)
    assert len(partial["rows"]) == 2 and partial["metadata"]["truncated"]
    assert partial["metadata"]["truncation_reason"] == "source_rows"
    assert len(partial["metadata"]["pages"]) == 2
    first, second = client.run_report.call_args_list
    assert [c.kwargs["request"]["limit"] for c in (first, second)] == [2, 1]
    assert all(c.kwargs["timeout"] == 10 and c.kwargs["retry"] is None for c in (first, second))
    assert len(connector.report(START, END)) == 2
    with pytest.raises(ValueError, match="truncated"):
        connector.report(START, END)


@pytest.mark.parametrize("pages,reason", [
    ([(1, 3), (0, 3)], "incomplete_page"),
    ([(1, 3), (1, 2)], "unstable_count"),
    ([(1, 50)] * 8, "source_pages"),
])
def test_ga4_empty_or_unstable_pages_do_not_claim_success(pages, reason):
    connector, client = _analytics(*pages)
    result = connector.report_with_metadata(START, END)
    assert client.run_report.call_count == len(pages)
    assert result["metadata"]["truncated"] and result["metadata"]["truncation_reason"] == reason


def test_discovery_transport_sets_a_local_timeout():
    import socket
    before = socket.getdefaulttimeout()
    with patch.object(g, "build") as factory:
        g.GoogleGSCConnector(credential_provider=Mock()).list_sites()
        assert factory.call_args.kwargs["http"].http.timeout == 10
    assert socket.getdefaulttimeout() == before


def test_admin_repeated_token_stops_pagination():
    admin = Mock()
    execute = admin.accountSummaries.return_value.list.return_value.execute
    execute.side_effect = [{"nextPageToken": "again"}] * 2
    ga4 = g.GoogleGA4Connector(credential_provider=Mock(), admin_factory=Mock(return_value=admin))
    with pytest.raises(ValueError, match="truncated"):
        ga4.list_properties()
    assert execute.call_count == 2
