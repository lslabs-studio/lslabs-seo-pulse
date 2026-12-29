"""The sample and the OAuth scope declarations have no Google client dependency."""
import subprocess
import sys
from textwrap import dedent


def test_fixture_and_scope_declarations_do_not_load_google_clients():
    # Exercise a fresh interpreter even when the developer has all extras installed.
    program = dedent("""
        import os
        import sys
        os.environ["SEO_PULSE_CONNECTOR"] = "fixture"
        from seo_pulse_mcp.auth import READ_SCOPES
        from seo_pulse_mcp.server import weekly_report
        assert len(READ_SCOPES) == 2
        assert all(scope.endswith(".readonly") for scope in READ_SCOPES)
        assert weekly_report(end_date="2026-10-11", format="json")["fixture"]
        optional = ("google.auth", "google.oauth2", "google_auth_oauthlib", "googleapiclient")
        assert not set(optional).intersection(sys.modules)
    """)
    subprocess.run([sys.executable, "-c", program], check=True, timeout=45)


def test_hosted_provider_does_not_load_desktop_consent_flow():
    script = dedent("""
        import sys
        from seo_pulse_mcp.connectors.credentials import RemoteUserCredentialProvider
        RemoteUserCredentialProvider("test", "test")
        assert "google_auth_oauthlib" not in sys.modules
    """)
    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
