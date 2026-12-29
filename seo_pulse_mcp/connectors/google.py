"""Small, independently written adapters for Google's read-only reporting APIs."""
import os
from datetime import date, datetime
from itertools import islice
from time import monotonic

from googleapiclient.discovery import build
from googleapiclient.http import build_http
from google_auth_httplib2 import AuthorizedHttp
from google.analytics.data_v1beta import BetaAnalyticsDataClient

from ..query_limits import query_limit
from .base import GSCConnector, GA4Connector
from .credentials import local_provider
# Re-exported for backward-compatible access; `X as X` marks each name as an intentional export.
from .credentials import (
    AUTH_REQUIRED as AUTH_REQUIRED,
    GA4_SCOPES as GA4_SCOPES,
    GSC_SCOPES as GSC_SCOPES,
    CredentialProvider as CredentialProvider,
    LocalFileCredentialProvider as LocalFileCredentialProvider,
    _credentials as _credentials,
    authenticate as authenticate,
)

_PAGE_SIZE = 25_000
_MAX_PAGES = 8
_REQUEST_SECONDS = 10
_PAGINATION_SECONDS = 20


def _row_limit(context, requested=None, *, property_control=False):
    limit = query_limit(os.environ, hosted=context is not None)
    if property_control:
        # Reserve room for two 28-day periods even with a tight detail budget.
        limit = max(limit, 56)
    if requested is None:
        return limit
    if type(requested) is not int or requested < 1:
        raise ValueError("max_rows must be a positive integer")
    return min(requested, limit)


def _discovery(api, version, *, credentials, cache_discovery):
    # Give this Google client a bounded socket timeout without changing the process default.
    http = build_http()
    http.timeout = _REQUEST_SECONDS
    return build(api, version, http=AuthorizedHttp(credentials, http=http), cache_discovery=cache_discovery)


def _bundle(rows, pages=None, reason=None):
    metadata = {} if pages is None else {"available": all(page is not None for page in pages), "pages": pages}
    if reason:
        metadata.update(truncated=True, truncation_reason=reason, rows_returned=len(rows))
    return {"rows": rows, "metadata": metadata}


def _complete(result):
    if result["metadata"].get("truncated"):
        raise ValueError("Google result truncated. Narrow the dates or request a result with metadata.")
    return result["rows"]


def _dates(start, end):
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("start_date must be <= end_date")


def _ga4_metadata(response):
    """Keep per-page API metadata; an absent message is unknown, not clean."""
    proto = getattr(response, "_pb", None)
    if proto is not None and not proto.HasField("metadata"):
        return None
    metadata = getattr(response, "metadata", None)
    if metadata is None:
        return None
    return type(metadata).to_dict(metadata, preserving_proto_field_name=True)


def _gsc_row(dimensions, row):
    clicks, impressions = row.get("clicks", 0), row.get("impressions", 0)
    return {**dict(zip(dimensions, row.get("keys", []), strict=False)),
            "clicks": clicks, "impressions": impressions, "position": row.get("position", 0),
            "ctr": clicks / impressions if impressions else 0}


def _append_unique_page(result, page, dimensions):
    """Reject overlapping groups even if the row count or metrics look plausible.

    Index only this page and scan at most seven earlier pages. GSC may reorder
    tied rows, so an overlap signals trouble but its absence cannot prove a snapshot.
    """
    if not page:
        return True

    def key(row):
        return tuple(row.get(name) for name in dimensions)

    keys = {key(row) for row in page}
    if len(keys) != len(page) or any(key(row) in keys for row in result):
        return False
    result.extend(page)
    return True


def _search_pages(client, site, body, limit):
    result = []
    deadline = monotonic() + _PAGINATION_SECONDS
    for _ in range(_MAX_PAGES):
        if monotonic() >= deadline:
            return _bundle(result, reason="source_time")
        # GSC has no row_count. Ask for one extra row (even at a page boundary)
        # so an exact fit is not mistaken for a partial result.
        remaining = limit - len(result)
        size = min(_PAGE_SIZE, remaining + 1)
        request = {**body, "rowLimit": size, "startRow": len(result)}
        rows = client.searchanalytics().query(siteUrl=site, body=request).execute().get("rows", [])
        page = [_gsc_row(body["dimensions"], row) for row in islice(rows, remaining)]
        if not _append_unique_page(result, page, body["dimensions"]):
            return _bundle(result, reason="duplicate_dimensions")
        if len(rows) > remaining:
            return _bundle(result, reason="source_rows")
        if len(rows) < size:
            return _bundle(result)
    return _bundle(result, reason="source_pages")


class GoogleGSCConnector(GSCConnector):
    def __init__(self, client_factory=None, site_url=None, credential_provider=None, credential_context=None):
        self.client_factory = client_factory or _discovery
        self.site_url = site_url
        self.credential_provider = credential_provider or local_provider()
        self.credential_context = credential_context

    def _client(self):
        credentials = self.credential_provider.get("gsc", self.credential_context)
        return self.client_factory("searchconsole", "v1", credentials=credentials, cache_discovery=False)

    def list_sites(self):
        return self._client().sites().list().execute().get("siteEntry", [])

    def query(self, start_date, end_date, dimensions, filters=None):
        return _complete(self.query_with_metadata(start_date, end_date, dimensions, filters))

    def query_with_metadata(self, start_date, end_date, dimensions, filters=None, *, max_rows=None):
        _dates(start_date, end_date)
        allowed = {"date", "query", "page"}
        if not set(dimensions) <= allowed or not set(filters or {}) <= allowed:
            raise ValueError("Supported dimensions/filters: date, query, page (exact match)")
        site = self.site_url or os.environ.get("SEO_PULSE_GSC_SITE_URL")
        if not site:
            raise RuntimeError("請設定 SEO_PULSE_GSC_SITE_URL（例如 sc-domain:example.com）。")
        control = set(dimensions) <= {"date"} and not filters
        limit = _row_limit(self.credential_context, max_rows, property_control=control)
        body = {"startDate": start_date, "endDate": end_date,
                "dimensions": list(dimensions), "type": "web", "dataState": "final"}
        if control:
            body["aggregationType"] = "byProperty"
        if filters:
            body["dimensionFilterGroups"] = [{"filters": [
                {"dimension": key, "operator": "equals", "expression": value}
                for key, value in filters.items()]}]
        return _search_pages(self._client(), site, body, limit)


def _ga4_row(dimensions, row):
    item = dict(zip(dimensions, (v.value for v in row.dimension_values), strict=False))
    item["date"] = datetime.strptime(item["date"], "%Y%m%d").date().isoformat()
    item.update(sessions=int(row.metric_values[0].value), keyEvents=float(row.metric_values[1].value))
    return item


def _analytics_pages(client, request, limit):
    dimensions = [d["name"] for d in request["dimensions"]]
    result, pages, expected = [], [], None
    deadline = monotonic() + _PAGINATION_SECONDS
    for _ in range(_MAX_PAGES):
        if monotonic() >= deadline:
            return _bundle(result, pages, "source_time")
        size = min(_PAGE_SIZE, limit - len(result))
        response = client.run_report(request={**request, "limit": size, "offset": len(result)},
                                     retry=None, timeout=_REQUEST_SECONDS)
        pages.append(_ga4_metadata(response))
        if ((expected is not None and expected != response.row_count)
                or len(result) + len(response.rows) > response.row_count or len(response.rows) > size):
            return _bundle(result, pages, "unstable_count")
        expected = response.row_count
        page = [_ga4_row(dimensions, row) for row in response.rows]
        if not _append_unique_page(result, page, dimensions):
            return _bundle(result, pages, "duplicate_dimensions")
        if len(result) == expected:
            return _bundle(result, pages)
        if not page or len(result) == limit:
            return _bundle(result, pages, "incomplete_page" if not page else "source_rows")
    return _bundle(result, pages, "source_pages")


class GoogleGA4Connector(GA4Connector):
    def __init__(self, client_factory=None, property_id=None, credential_provider=None,
                 credential_context=None, admin_factory=None):
        self.client_factory = client_factory or BetaAnalyticsDataClient
        self.admin_factory = admin_factory or _discovery
        self.property_id = property_id
        self.credential_provider = credential_provider or local_provider()
        self.credential_context = credential_context

    def list_properties(self):
        """GA4 properties this Google account can read (Analytics Admin API, read-only scope)."""
        credentials = self.credential_provider.get("ga4", self.credential_context)
        admin = self.admin_factory("analyticsadmin", "v1beta", credentials=credentials, cache_discovery=False)
        result, token, seen = [], None, set()
        deadline = monotonic() + _PAGINATION_SECONDS
        for _ in range(_MAX_PAGES):
            if monotonic() >= deadline:
                break
            try:
                page = admin.accountSummaries().list(pageSize=200, pageToken=token).execute()
            except Exception as exc:  # googleapiclient.errors.HttpError; kept generic for the optional extra
                if "SERVICE_DISABLED" in str(exc) or "has not been used" in str(exc):
                    raise RuntimeError("Google Cloud 專案尚未啟用 Google Analytics Admin API，"
                                       "請改從 GA4「管理 → 資源設定」查詢資源 ID。") from None
                raise
            for account in page.get("accountSummaries", []):
                result.extend({"property_id": prop["property"].split("/")[-1],
                               "display_name": prop.get("displayName", ""),
                               "account_name": account.get("displayName", "")}
                              for prop in account.get("propertySummaries", []))
            token = page.get("nextPageToken")
            if not token:
                return result
            if token in seen:
                break
            seen.add(token)
        raise ValueError("GA4 property list truncated. Specify the property ID from Analytics Admin.")

    def report(self, start_date, end_date):
        return _complete(self.report_with_metadata(start_date, end_date))

    def report_with_metadata(self, start_date, end_date, *, max_rows=None):
        _dates(start_date, end_date)
        property_id = self.property_id or os.environ.get("SEO_PULSE_GA4_PROPERTY_ID")
        if not property_id:
            raise RuntimeError("請設定 SEO_PULSE_GA4_PROPERTY_ID。")
        limit = _row_limit(self.credential_context, max_rows)
        client = self.client_factory(credentials=self.credential_provider.get("ga4", self.credential_context))
        dimensions = ["date", "hostName", "sessionDefaultChannelGroup", "sessionSource"]
        metrics = ["sessions", "keyEvents"]
        request = {"property": f"properties/{property_id}",
                   "date_ranges": [{"start_date": start_date, "end_date": end_date}],
                   "dimensions": [{"name": name} for name in dimensions],
                   "order_bys": [{"dimension": {"dimension_name": name}} for name in dimensions],
                   "metrics": [{"name": name} for name in metrics]}
        return _analytics_pages(client, request, limit)
