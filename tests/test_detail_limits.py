"""End-to-end budgets on MCP data, independent of Google's optional libraries."""
import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from seo_pulse_mcp import payload, server
from seo_pulse_mcp.connectors.fixture import FixtureGA4Connector, FixtureGSCConnector
from test_comparison_consistency import _controls
from test_measurement_scope import QualityGA4, ScopedGSC, ga, row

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


@pytest.mark.parametrize('value,limit', [('1', 1), ('100000', 100000), ('31', 31)])
def test_query_limits_are_available_without_google(value, limit):
    from seo_pulse_mcp.query_limits import query_limit

    assert query_limit({}, hosted=False) == 50000
    assert query_limit({}, hosted=True) == 5000
    assert query_limit({'SEO_PULSE_MAX_ROWS': value}, hosted=True) == limit


@pytest.mark.parametrize('bad', ['0', '-1', '1.5', 'false', '100001', ''])
def test_invalid_query_limit_is_rejected_without_google(bad):
    from seo_pulse_mcp.query_limits import query_limit

    with pytest.raises(ValueError, match='SEO_PULSE_MAX_ROWS'):
        query_limit({'SEO_PULSE_MAX_ROWS': bad}, hosted=False)


def test_all_tool_results_have_a_utf8_byte_bound_even_without_detail_rows(monkeypatch):
    monkeypatch.setattr(FixtureGSCConnector, 'list_sites', lambda self: [{'siteUrl': '網' * 22000}])
    with pytest.raises(ValueError, match='64 KiB'):
        server.list_sites()


def test_missing_reason_does_not_turn_partial_results_into_complete_lists():
    partial = ([{'query': 'term'}], {'truncated': True})
    with pytest.raises(ValueError, match='gsc_compare_weeks'):
        payload.detail('gsc', partial, False)
    preview = payload.detail('gsc', partial, True)
    assert preview['truncated'] and preview['data_quality']['truncation_reason'] == 'source_limit'


def test_a8_uses_baseline_queries_without_copying_unrelated_metrics(monkeypatch):
    class Search(ScopedGSC):
        def query(self, start, end, dimensions, filters=None):
            if (start, end) == ('2026-09-14', '2026-10-11'):
                return [{'query': 'observed before'}]
            return super().query(start, end, dimensions, filters)

    search = Search(_controls(), [
        row('2026-10-18', 5, 100, query='observed before', page='https://example.com/another'),
        row('2026-10-18', 5, 100, query='new', page='https://example.com/new'),
        row('2026-10-11', 5, 100, query='last week', page='https://example.com/test'),
    ])
    monkeypatch.setattr(server, 'get_connectors', lambda *args, **kwargs: (search, QualityGA4()))
    report = server.weekly_report('2026-10-18')
    assert [f['entity'] for f in report['findings'] if f['rule'] == 'A8'] == ['new']
    assert report['totals']['gsc']['baseline_weekly_avg']['clicks'] == 70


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


@pytest.mark.parametrize('period', ['current', 'previous', 'baseline'])
@pytest.mark.parametrize('language,warning', [('zh-TW', '截斷'), ('en', 'truncated')])
def test_gsc_cutoff_never_impairs_property_controls_or_invents_movers(monkeypatch, period, language, warning):
    class PartialSearch(ScopedGSC):
        def query_with_metadata(self, start, end, dimensions, filters=None, max_rows=None):
            window = ('baseline' if dimensions == ['query'] else
                      'current' if end == '2026-10-18' else 'previous')
            metadata = {'truncated': True, 'truncation_reason': 'source_rows'} if window == period else {}
            return {'rows': self.query(start, end, dimensions), 'metadata': metadata}

    search = PartialSearch(_controls(), [
        row('2026-10-18', 1, 100, query='same', page='https://example.com/test'),
        row('2026-10-18', 2, 100, query='new', page='https://example.com/new'),
        row('2026-10-11', 80, 100, query='same', page='https://example.com/test'),
    ])
    monkeypatch.setattr(server, 'get_connectors', lambda *args, **kwargs: (search, QualityGA4()))
    monkeypatch.setenv('SEO_PULSE_LANGUAGE', language)
    report = server.weekly_report('2026-10-18')
    assert len(search.calls) == {'current': 2, 'previous': 3, 'baseline': 4}[period]
    scope = report['data_scope']['gsc']
    assert scope['truncated'] and scope['truncated_details'][period]['truncation_reason'] == 'source_rows'
    assert scope['periods_comparable']
    assert report['totals']['gsc']['change_pct']['clicks'] == -50
    rules = {item['rule'] for item in report['findings']}
    assert {'A1', 'A2'} <= rules and 'A8' not in rules
    skipped = {item['rules'] for item in report['not_evaluated']}
    if period == 'baseline':
        assert 'A3' in rules and 'A8' in skipped and report['top_pages']
    else:
        assert not rules.intersection({'A3', 'A4', 'A5', 'A6', 'A7', 'A9'})
        assert 'A3-A9' in skipped and not report['top_pages'] and not report['top_queries']
    assert warning in server.weekly_report('2026-10-18', format='markdown')


@pytest.mark.parametrize('language,warning', [('zh-TW', '截斷'), ('en', 'truncated')])
def test_source_cutoff_withholds_analytics_totals_and_comparisons_across_tools(monkeypatch, language, warning):
    class PartialAnalytics(QualityGA4):
        def report_with_metadata(self, start, end):
            report = super().report_with_metadata(start, end)
            if end == '2026-10-18':
                report['metadata'].update(truncated=True, truncation_reason='source_rows')
            return report

    analytics = PartialAnalytics([ga('2026-10-18', 1)], [ga('2026-10-11', 120)])
    monkeypatch.setattr(server, 'get_connectors', lambda *args, **kwargs: (ScopedGSC(_controls(), []), analytics))
    monkeypatch.setenv('SEO_PULSE_LANGUAGE', language)
    report = server.weekly_report('2026-10-18')
    assert report['data_quality']['current']['truncated']
    assert report['data_quality']['current']['excluded_sessions'] is None
    assert report['data_quality']['current']['excluded_ratio'] is None
    assert report['totals']['ga4']['current']['sessions'] is None
    assert report['totals']['ga4']['previous']['sessions'] == 120
    assert report['totals']['ga4']['change_pct']['sessions'] is None
    assert 'A10' not in {item['rule'] for item in report['findings']}
    markdown = server.weekly_report('2026-10-18', format='markdown')
    assert warning in markdown and 'GA4 排除 sessions' not in markdown and 'host filter excluded' not in markdown
    check = server.website_checkup('traffic', end_date='2026-10-18')
    assert not check['decision']['can_compare'] and check['metrics']['sessions']['current'] is None
    assert warning in ' '.join(check['limits'])
    previews = server.ga4_compare_weeks('2026-10-18')
    assert previews['truncated'] and not previews['channels_comparable']
    assert previews['channel_sessions']['current'] is None
    detail = server.ga4_report('2026-10-12', '2026-10-18', include_metadata=True)
    assert detail['truncated'] and not detail['data_quality']['ga4_evaluable']
    assert detail['rows'] == analytics.current
