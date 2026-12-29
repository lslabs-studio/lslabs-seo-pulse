"""Bound the data passed to MCP, independently of how much Google returned."""
import json
from datetime import date

from .comparison import analytics_status, search_scope
from .ga4_metrics import channel_sessions
from .messages import tr

MAX_ROWS = 200
MAX_BYTES = 64 * 1024
# Leave room for the surrounding fields, including measurements of data quality.
_DETAIL_BYTES = 48 * 1024


def checked(value):
    """Never silently crop a list or structured report without coverage metadata."""
    if isinstance(value, list) and len(value) > MAX_ROWS:
        raise ValueError(tr("超過 200 列，請縮小範圍或指定資源 ID。",
                            "Over 200 rows. Narrow the scope or specify a resource ID."))
    remaining = MAX_BYTES
    for chunk in json.JSONEncoder(ensure_ascii=False).iterencode(value):
        remaining -= len(chunk.encode())
        if remaining < 0:
            raise ValueError(tr("結果超過 64 KiB，請縮小範圍、減少 top_n 或改用 website_checkup。",
                                "Result exceeds 64 KiB. Narrow the scope, reduce top_n or use website_checkup."))
    return value


def _preview(rows, periods):
    remaining = _DETAIL_BYTES // periods
    for index, row in enumerate(rows):
        if index >= MAX_ROWS // periods:
            return rows[:index], 'response_rows'
        remaining -= len(json.dumps(row, ensure_ascii=False).encode()) + 2
        if remaining < 0:
            return rows[:index], 'response_bytes'
    return rows, None


def detail(source, data, include_metadata, periods=1):
    """Keep the legacy list contract without silently returning partial data."""
    rows, quality = data
    shown, reason = _preview(rows, periods)
    if quality.get('truncated'):
        reason = quality.get('truncation_reason') or 'source_limit'
    if reason and not include_metadata:
        if source == 'gsc':
            raise ValueError(tr("GSC 明細超過上限。請縮短日期、加上 filters，或用 gsc_compare_weeks 取得每週預覽。",
                                "GSC details exceed limits. Narrow the dates, add filters, or use "
                                "gsc_compare_weeks for a marked weekly preview."))
        raise ValueError(tr("明細超過上限。請縮小範圍，或用 include_metadata=true 取得標示截斷的預覽。",
                            "Details exceed limits. Narrow the scope or use include_metadata=true for a marked preview."))
    if not include_metadata:
        return shown
    if reason:
        quality = {**quality, 'truncated': True, 'truncation_reason': reason, 'rows_shown': len(shown)}
        if source == 'gsc':
            quality['gsc_truncated'] = True
        else:
            warning = tr("GA4 只顯示部分明細，不可加總為全期或用於異常偵測。",
                         "Only some GA4 rows are shown. Do not sum or score the preview.")
            quality.update(ga4_evaluable=False, ga4_warnings=[*quality['ga4_warnings'], warning])
    return {'rows': shown, 'data_quality': quality, 'truncated': bool(reason)}


def comparison(source, current, previous):
    """Return bounded rows. Channel counts are calculated *before* preview limits."""
    results = {period: detail(source, data, True, periods=2)
               for period, data in [('current', current), ('previous', previous)]}
    payload = {period: item['rows'] for period, item in results.items()}
    payload['truncated'] = any(item['truncated'] for item in results.values())
    payload['data_quality'] = {period: item['data_quality'] for period, item in results.items()}
    if source == 'ga4':
        payload['channels_comparable'] = analytics_status(previous, current) == 'comparable'
        payload['channel_sessions'] = {
            period: channel_sessions(rows) if not quality.get('truncated') else None
            for period, (rows, quality) in [('current', current), ('previous', previous)]
        }
    return payload


def search_coverage(result, start, controls=None):
    """Coverage comes from the property, even when comparing filtered details."""
    if controls is None:
        previous, current = result["previous"], result["current"]
        limited = result["truncated"]
    else:
        previous = current = controls[0]
        limited = controls[1].get("truncated", False)
    scope = None if limited else search_scope(previous, current, date.fromisoformat(start), 7)
    comparable = scope is not None and scope["status"] == "comparable" and not result["truncated"]
    result["gsc_comparable"] = comparable
    for period, quality in result["data_quality"].items():
        quality.update(gsc_comparable=comparable,
                       gsc_returned_days=scope["returned_days"][period] if scope else None,
                       gsc_missing_dates=scope["missing_dates"][period] if scope else None)
    return result
