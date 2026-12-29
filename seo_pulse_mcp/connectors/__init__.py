from importlib import import_module

from ..caller import current_caller
from ..messages import tr
from ..rules import RULES
from ..settings import load_settings
from .fixture import FixtureGSCConnector, FixtureGA4Connector


def google_adapter():
    """Load the optional Google client libraries only when requested."""
    try:
        return import_module(".google", __name__)
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] not in {"google", "googleapiclient", "google_auth_httplib2"}:
            raise
        raise RuntimeError(tr(
            "缺少 Google 連接器相依套件。請用 uv run --locked --extra google seo-pulse，或安裝 .[google]。",
            "Install the Google clients with .[google] or run uv run --locked --extra google seo-pulse.",
        )) from exc


def get_connectors(settings=None, *, site_url=None, property_id=None, production_hosts=None,
                   require_hosts=True):
    """site_url/property_id/production_hosts are per-request overrides for the Google
    connectors (see seo_pulse_mcp.resources for how tools resolve them); fixture mode
    ignores all three. Listing tools pass require_hosts=False: the production-host
    guard only matters when GA4 rows are cleaned. With a hosted Caller the connectors use that person's Google
    authorization instead of this machine's token files."""
    settings = settings or load_settings()
    if settings.connector == "fixture":
        return FixtureGSCConnector(), FixtureGA4Connector()
    if settings.connector == "google":
        blocked = require_hosts and (list(production_hosts) == RULES['production_hosts']
                                     if production_hosts is not None else settings.uses_default_hosts)
        if blocked:
            raise ValueError("Google 模式請設定 SEO_PULSE_PRODUCTION_HOSTS 為正式網域，不能沿用 example.com。")
        google = google_adapter()
        caller = current_caller()
        if caller is None:
            return google.GoogleGSCConnector(site_url=site_url), google.GoogleGA4Connector(property_id=property_id)
        from .credentials import remote_provider
        provider = remote_provider()
        return (google.GoogleGSCConnector(site_url=site_url, credential_provider=provider, credential_context=caller),
                google.GoogleGA4Connector(property_id=property_id, credential_provider=provider, credential_context=caller))
    raise ValueError("SEO_PULSE_CONNECTOR must be fixture or google")
