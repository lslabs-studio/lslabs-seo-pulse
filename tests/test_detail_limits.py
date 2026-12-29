"""End-to-end budgets on MCP data, independent of Google's optional libraries."""
import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from seo_pulse_mcp import server
from seo_pulse_mcp.connectors.fixture import FixtureGA4Connector, FixtureGSCConnector

START, END = '2026-10-05', '2026-10-11'


@pytest.fixture(autouse=True)
def fixture_only(monkeypatch):
    monkeypatch.setenv('SEO_PULSE_CONNECTOR', 'fixture')


def _search(monkeypatch, count, query='term'):
    rows = [{'query': f'{query}{n}', 'clicks': n, 'impressions': 100, 'position': 4}
            for n in range(count)]
    monkeypatch.setattr(FixtureGSCConnector, 'query', lambda *_args, **_kwargs: rows)
    return rows


def _analytics(monkeypatch, count):
    read = FixtureGA4Connector.report_with_metadata

    def many(self, start, end):
        report = read(self, start, end)
        report['rows'] = [dict(report['rows'][0], hostName='example.com', sessionSource=str(n),
                               sessionDefaultChannelGroup='Organic Search',
                               sessions=1 if end == END else 4) for n in range(count)]
        return report

    monkeypatch.setattr(FixtureGA4Connector, 'report_with_metadata', many)


def _small(result):
    assert len(json.dumps(result, ensure_ascii=False).encode()) <= 64 * 1024


def test_exact_limit_keeps_the_original_list(monkeypatch):
    rows = _search(monkeypatch, 200)
    assert server.gsc_query(START, END, ['query']) == rows


@pytest.mark.parametrize('count,query', [(201, 'q'), (120, '超長搜尋詞' * 90)], ids=['rows', 'bytes'])
def test_oversized_search_rows_require_metadata_and_have_a_bounded_preview(monkeypatch, count, query):
    rows = _search(monkeypatch, count, query)
    with pytest.raises(ValueError, match='gsc_compare_weeks'):
        server.gsc_query(START, END, ['query'])
    pair = server.gsc_compare_weeks(END)
    assert pair['truncated'] and len(pair['current']) + len(pair['previous']) <= 200
    assert 0 < len(pair['current']) < count
    assert pair['current'] == rows[:len(pair['current'])]
    assert all(quality['gsc_truncated'] for quality in pair['data_quality'].values())
    _small(pair)


def test_ga4_preview_never_replaces_complete_channel_totals_or_reenters_alerts(monkeypatch):
    _analytics(monkeypatch, 501)
    with pytest.raises(ValueError, match='include_metadata'):
        server.ga4_report(START, END)
    direct = server.ga4_report(START, END, include_metadata=True)
    assert direct['truncated'] and not direct['data_quality']['ga4_evaluable']
    assert 0 < len(direct['rows']) <= 200
    _small(direct)
    pair = server.ga4_compare_weeks(END)
    assert pair['truncated'] and len(pair['current']) + len(pair['previous']) <= 200
    assert pair['channels_comparable']
    assert pair['channel_sessions']['current'] == {'Organic Search': 501}
    assert pair['channel_sessions']['previous'] == {'Organic Search': 2004}
    _small(pair)
    snapshots = [{'ga4': pair[p], 'data_quality': pair['data_quality'][p], 'ga4_evaluable': True}
                 for p in ('current', 'previous')]
    assert server.detect_anomalies(*snapshots) == []


def test_truncated_search_preview_cannot_trigger_a_drop(monkeypatch):
    _search(monkeypatch, 201)
    result = server.gsc_compare_weeks(END)
    period = {'gsc': result['current'], 'data_quality': result['data_quality']['current']}
    previous = {'gsc': [dict(r, clicks=500, position=1) for r in result['previous']]}
    assert server.detect_anomalies(period, previous) == []


@pytest.mark.parametrize('tool', ['list_sites', 'list_ga4_properties'])
def test_resource_discovery_never_returns_an_unmarked_partial_list(monkeypatch, tool):
    connector, method = ((FixtureGSCConnector, 'list_sites') if tool == 'list_sites'
                         else (FixtureGA4Connector, 'list_properties'))
    monkeypatch.setattr(connector, method, lambda self: [{'display_name': 'test'}] * 201)
    with pytest.raises(ValueError, match='200'):
        getattr(server, tool)()


def test_oversized_anomaly_list_and_weekly_top_n_are_bounded():
    current = {'gsc': [{'query': str(n), 'clicks': 10, 'impressions': 100, 'position': 15}
                       for n in range(201)]}
    with pytest.raises(ValueError, match='200'):
        server.detect_anomalies(current, {})
    with pytest.raises(ValueError, match='top_n'):
        server.weekly_report(top_n=100000)


@pytest.mark.anyio
async def test_mcp_refuses_a_partial_list_and_offers_marked_weekly_preview(monkeypatch):
    _search(monkeypatch, 25001, 'x' * 512)
    args = {'start_date': START, 'end_date': END, 'dimensions': ['query']}
    async with create_connected_server_and_client_session(server.build_mcp()) as session:
        error = await session.call_tool('gsc_query', args)
        assert error.isError and 'gsc_compare_weeks' in error.content[0].text
        preview = await session.call_tool('gsc_compare_weeks', {'end_date': END})
        assert not preview.isError
        result = json.loads(preview.content[0].text)
        assert result['truncated'] and 0 < len(result['current']) <= 100
        assert len(preview.model_dump_json().encode()) <= 64 * 1024
        _small(result)
        expected = _search(monkeypatch, 2)
        small = await session.call_tool('gsc_query', args)
        assert small.structuredContent['result'] == expected
