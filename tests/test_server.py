from importlib import metadata
import sys

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from seo_pulse_mcp import server
from seo_pulse_mcp.branding import _read_pyproject_version

pytestmark = pytest.mark.anyio


def test_cli_reports_version_without_starting_server(capsys):
    with pytest.raises(SystemExit) as stopped:
        server.main(["--version"])
    assert stopped.value.code == 0
    assert _read_pyproject_version() in capsys.readouterr().out


@pytest.mark.parametrize(("language", "marker"), [("en", "Sample data"), ("zh-TW", "示範資料")])
def test_sample_replays_both_cutoffs_without_using_a_configured_account(monkeypatch, capsys, language, marker):
    monkeypatch.setenv("SEO_PULSE_CONNECTOR", "google")
    monkeypatch.setattr(server, "get_connectors", lambda *a, **k: pytest.fail("must only use fixtures"))
    server.main(["sample", "--language", language])
    text = capsys.readouterr().out
    assert text.count(marker) == 2
    assert "70" in text and "28" in text and "60.0%" in text
    assert "64" in text and "24" in text and "2026-10-12" in text


def test_missing_google_extra_has_install_guidance(monkeypatch, capsys):
    monkeypatch.setenv("SEO_PULSE_CONNECTOR", "google")
    monkeypatch.setenv("SEO_PULSE_LANGUAGE", "en")
    monkeypatch.delitem(sys.modules, "seo_pulse_mcp.connectors.google", raising=False)
    monkeypatch.setitem(sys.modules, "googleapiclient.discovery", None)
    with pytest.raises(RuntimeError, match="--extra google"):
        server.list_sites()
    with pytest.raises(SystemExit) as stopped:
        server.main(["auth"])
    assert stopped.value.code != 0
    assert "--extra google" in capsys.readouterr().err


def test_server_tools():
    assert server.list_sites()[0]['fake']
    gsc=server.gsc_compare_weeks('2026-10-11')
    assert gsc['previous'][0]['clicks']==70
    assert gsc['current'][0]['clicks']==28
    ga=server.ga4_compare_weeks('2026-10-11')
    assert sum(r['sessions'] for r in ga['current'])==140
    assert ga['data_quality']['current']['excluded_sessions']==770
    assert {r['hostName'] for r in server.ga4_report('2026-09-28','2026-10-11')}=={'example.com'}
    anomalies=server.detect_anomalies({'gsc':gsc['current'],'ga4':ga['current'],
                                     'data_quality':ga['data_quality']['current'],
                                     'baseline':{'gsc':gsc['previous']}},
                                    {'gsc':gsc['previous'],'ga4':ga['previous'],
                                     'data_quality':ga['data_quality']['previous']})
    assert {'A3','A4','A6','A10','A11'} <= {a['rule'] for a in anomalies}
    assert not {'A1','A2','A13'} & {a['rule'] for a in anomalies}  # No property controls supplied.


async def test_initialize_reports_package_version_as_server_info():
    """serverInfo.version must be our package version, not the mcp SDK's."""
    async with create_connected_server_and_client_session(server.mcp) as client:
        result = await client.initialize()
    assert result.serverInfo.name == "seo-pulse"
    assert result.serverInfo.version == metadata.version("seo-pulse-mcp") == _read_pyproject_version()
