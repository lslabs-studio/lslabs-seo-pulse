"""Server-side weekly report: fetch, clean, baseline and evaluate in one pass.

Raw GSC/GA4 rows never leave the server; the AI receives totals, movers and ranked findings.
"""
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
from datetime import date, timedelta

from . import comparison
from .anomalies import aggregate, detect_anomalies
from .ga4_metrics import ai_sessions, key_events, observed_total, organic_sessions
from .hosts import clean_hosts
from .messages import tr
from .rules import RULES

GSC_DETAILS = ["query", "page"]
BASELINE_WEEKS = 4
TOP_MOVERS = 10


def _window(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


def _change(now, old):
    return (now / old - 1) * 100 if now is not None and old else None


def _gsc_totals(rows):
    if not rows:
        return dict.fromkeys(("clicks", "impressions", "ctr", "position"))
    site = aggregate(rows).get("site", {})
    if not site.get("impressions"):
        site.update(ctr=None, position=None)
    return {k: site.get(k) for k in ("clicks", "impressions", "ctr", "position")}


def _ga4_totals(rows, ai_sources):
    return {"sessions": observed_total(rows, "sessions"),
            "organic_sessions": organic_sessions(rows),
            "google_organic_sessions": organic_sessions(rows, source="google"),
            "ai_sessions": ai_sessions(rows, ai_sources),
            "key_events": key_events(rows)}


def _movers(rows, old_rows, dimension, origin):
    new, old = aggregate(rows, dimension, origin), aggregate(old_rows, dimension, origin)
    ranked = sorted(new.items(), key=lambda kv: (-kv[1]["clicks"], -kv[1]["impressions"], kv[0]))
    return [{"entity": key, "clicks": item["clicks"], "previous_clicks": old.get(key, {}).get("clicks"),
             "impressions": item["impressions"],
             "position": round(item["position"], 1) if item["impressions"] else None}
            for key, item in ranked[:TOP_MOVERS]]


def read_gsc_report(connector, dates, dimensions, filters=None, max_rows=None):
    """A request-local bundle for Google, with a fallback for legacy list adapters."""
    if hasattr(type(connector), "query_with_metadata"):
        result = connector.query_with_metadata(*dates, dimensions, filters, max_rows=max_rows)
        return result["rows"], result["metadata"]
    options = {"filters": filters} if filters else {}
    return connector.query(*dates, dimensions, **options), {}


def read_ga4_report(connector, start, end, settings, production_hosts=None):
    """Read a request-local bundle; never infer clean data from missing metadata."""
    read = getattr(connector, "report_with_metadata", None)
    if callable(read):
        result = read(start, end)
    else:
        result = {"rows": connector.report(start, end), "metadata": {"available": False, "pages": []}}
    raw, metadata = result["rows"], result["metadata"]
    rows, quality = clean_hosts(raw, production_hosts, settings)
    pages = metadata.get("pages", [])
    flags = []
    if metadata.get("truncated"):
        quality.update(truncated=True, truncation_reason=metadata.get("truncation_reason") or "source_limit",
                       excluded_sessions=None, excluded_ratio=None, subdomain_sessions=None, subdomain_hosts=[],
                       pollution_warning=None, pollution_ratio=None)
        flags.append(tr("GA4 明細在取數時遭截斷，不列該期總數，請縮短查詢日期。",
                        "GA4 results were truncated during retrieval. The total is unavailable. Use a shorter range."))
    sample = comparison.sample_dates(connector, settings)
    if comparison.outside_sample(sample, start, end):
        flags.append(comparison.sample_limit(sample))
    flags.extend(_ga4_quality_flags(metadata, pages))
    zones = {page.get("time_zone") for page in pages if page is not None}
    zone = next(iter(zones)) if len(zones) == 1 and None not in zones and metadata.get("available") else None
    if not zone:
        flags.append(tr("GA4 資源時區未取得或分頁不一致。",
                        "The GA4 property time zone is missing or differs across pages."))
    flags = list(dict.fromkeys(flags))
    quality.update(ga4_metadata=metadata, ga4_warnings=flags, ga4_evaluable=not flags,
                   time_zone=zone, rows_returned=len(raw))
    return rows, quality


def _ga4_quality_flags(metadata, pages):
    flags = []
    unknown = tr("未取得完整 GA4 品質資訊，資料完整度未知。",
                 "GA4 quality metadata is incomplete. Data coverage is unknown.")
    if not metadata.get("available") or not pages:
        flags.append(unknown)
    for page in pages:
        if page is None:
            flags.append(unknown)
            continue
        if page.get("subject_to_thresholding") is None:
            flags.append(tr("GA4 未回傳資料門檻旗標，是否受門檻限制未知。",
                            "GA4 did not report whether data thresholds applied."))
        if page.get("subject_to_thresholding"):
            flags.append(tr("GA4 套用資料門檻；可能隱藏部分資料，不能據此確認是否確有缺漏。",
                            "GA4 applied data thresholds. Some data may be hidden, but omissions are unconfirmed."))
        if page.get("data_loss_from_other_row"):
            flags.append(tr("GA4 高基數資料已合併至 (other)，明細不完整。",
                            "GA4 grouped high-cardinality rows under (other). Detail is incomplete."))
        if page.get("sampling_metadatas"):
            flags.append(tr("GA4 回傳取樣資訊，請先檢查 sampling_metadatas。",
                            "GA4 returned sampling information. Check sampling_metadatas."))
        if page.get("data_truncation_reasons"):
            flags.append(tr("GA4 回傳資料截斷資訊，請檢查 data_truncation_reasons。",
                            "GA4 reported truncated data. Check data_truncation_reasons."))
        if page.get("empty_reason"):
            flags.append(tr("GA4 空報表原因：{}。", "GA4 returned an empty report due to {}.").format(page["empty_reason"]))
    return flags


def _property_controls(gsc, baseline_start, previous_start, current_start, end):
    """A date-only property response has at most 35 rows; keep missing dates missing."""
    rows = gsc.query(baseline_start.isoformat(), end.isoformat(), ["date"])
    boundary = current_start.isoformat()
    baseline = [row for row in rows if row["date"] < boundary]
    this_week = [row for row in rows if row["date"] >= boundary]
    last_start = previous_start.isoformat()
    return this_week, [row for row in baseline if row["date"] >= last_start], baseline


def _weekly_sources(connectors, periods, settings, production_hosts):
    gsc, ga4 = connectors
    current, previous, baseline = periods

    def iso(window):
        return window[0].isoformat(), window[1].isoformat()

    # Check GSC access first. Each connector is used on just one thread, with
    # the same caller context and at most two source reads per active report.
    # A14 uses independent daily property controls. Group diagnostic rows by
    # query and page across each week so a daily breakdown never multiplies them.
    details = {"current": read_gsc_report(gsc, iso(current), GSC_DETAILS)}
    with ThreadPoolExecutor(max_workers=1) as worker:
        def analytics(window):
            return worker.submit(copy_context().run, read_ga4_report, ga4, *iso(window), settings, production_hosts)

        # Finish each pair before starting another. A source failure leaves
        # only its already-issued partner to settle.
        ga4_now = analytics(current)
        if not details["current"][1].get("truncated"):
            details["previous"] = read_gsc_report(gsc, iso(previous), GSC_DETAILS)
        ga4_current = ga4_now.result()
        ga4_old = analytics(previous)
        controls = _property_controls(gsc, baseline[0], previous[0], current[0], current[1])
        ga4_previous = ga4_old.result()
    # If a weekly set is incomplete, detail comparisons and A8 are already
    # ineligible. Skip the high-cardinality baseline, never the property controls.
    if not any(metadata.get("truncated") for _, metadata in details.values()):
        details["baseline"] = read_gsc_report(gsc, iso(baseline), ["query"])
    return details, controls, (ga4_current, ga4_previous)


def _usable_details(details, scope):
    partial = {key: metadata for key, (_, metadata) in details.items() if metadata.get("truncated")}
    if partial:
        scope.update(truncated=True, truncated_details=partial)
        if "current" in partial or "previous" in partial:
            return [], [], []
    return details["current"][0], details["previous"][0], [] if partial else details["baseline"][0]


def _search_scope(controls, current_start, baseline_start):
    site_now, site_old, baseline_site = controls
    scope = comparison.search_scope(site_old, site_now, current_start, 7)
    days = 7 * BASELINE_WEEKS
    scope["baseline_days"] = days - len(comparison.missing_dates(baseline_site, baseline_start, days))
    scope["periods_comparable"] = scope["status"] == "comparable"
    return scope


def _gsc_gaps(baseline, scope, details):
    """Rule eligibility is separate from the two-week change shown in the table."""
    gsc_now, gsc_old = details
    not_evaluated, warnings = [], []
    for period, label in (("current", tr("本週", "This week")), ("previous", tr("上週", "Last week"))):
        missing = scope["missing_dates"][period]
        if missing:
            dates = tr("、", ", ").join(missing)
            warnings.append(tr(
                f"{label} GSC 只有 {7 - len(missing)}/7 天回傳控制列。未回傳日期：{dates}。"
                "可能沒有曝光或尚未取得資料，請核對相同日期，暫不計算全站週變化。",
                f"{label} GSC returned property totals for {7 - len(missing)}/7 days. Missing dates include {dates}. "
                "There may be no impressions or the data may be delayed. Recheck the same dates before comparing weeks."))
    if scope["baseline_days"] < 7 * BASELINE_WEEKS:
        coverage = f'{scope["baseline_days"]}/{7 * BASELINE_WEEKS}'
        warnings.append(tr(f'前四週只有 {coverage} 天回傳控制列，暫不計算每週平均。',
                           f'GSC returned property totals for {coverage} baseline days. The weekly average is unavailable.'))
    if baseline is None:
        not_evaluated.append({"rules": "A1/A2/A8", "reason": tr("前四週沒有 GSC 資料，無法比較 baseline。",
                                                               "GSC returned no data for the four-week baseline.")})
    elif not scope["periods_comparable"] or not baseline["gsc_site"]:
        not_evaluated.append({"rules": "A1/A2", "reason": tr(
            "本週、上週或前四週的全站控制日期不足，無法確認全站下滑。",
            "Missing dates this week, last week or in the baseline prevent confirming a sitewide decline.")})
    partial = scope.get("truncated_details", {})
    weekly_cut = "current" in partial or "previous" in partial
    if partial:
        reason = tr("GSC 診斷明細在取數時遭截斷，獨立的全站控制列仍照常核對。",
                    "GSC details were truncated during retrieval. Property totals are checked separately.")
        warnings.append(reason)
        not_evaluated.append({"rules": "A3-A9" if weekly_cut else "A8", "reason": reason})
    if not gsc_now and not weekly_cut:
        not_evaluated.append({"rules": "A3-A6/A8/A9", "reason": tr(
            "本週沒有回傳 GSC 診斷明細，不代表全站零流量。",
            "GSC returned no detail rows this week. Site traffic may still be positive.")})
    if not gsc_old and not weekly_cut:
        not_evaluated.append({"rules": "A3/A4/A7", "reason": tr(
            "上週沒有回傳 GSC 診斷明細，無法建立頁面／查詢的跨期比較。",
            "GSC returned no detail rows last week, so pages and queries cannot be compared.")})
    if gsc_now and gsc_old and not scope["periods_comparable"]:
        not_evaluated.append({"rules": "A3/A4", "reason": tr(
            "控制日期不足，僅保留明細觀測值，暫不判定頁面跌幅或排名跌出前十。",
            "Missing property dates prevent confirming a page decline or a drop out of the top ten.")})
    if not scope["returned_days"]["current"]:
        not_evaluated.append({"rules": "A14（GSC）", "reason": tr(
            "本週沒有 GSC 控制列，無法辨識日期觀測中斷。",
            "GSC returned no property totals this week, so daily gaps cannot be identified.")})
    return not_evaluated, warnings


def _ga4_metric_gaps(totals, not_evaluated, warnings):
    """Complete periods may have no rows for one specific channel or source."""
    missing = {key for period in ("previous", "current") for key, value in totals[period].items() if value is None}
    labels = [("A10", "organic_sessions", tr("自然搜尋工作階段", "organic search sessions")),
              ("A11", "key_events", tr("關鍵事件", "key events")),
              ("A12", "ai_sessions", tr("AI 來源工作階段", "sessions from AI sources"))]
    for rule, key, label in labels:
        if key in missing:
            reason = tr(f"至少一期未取得「{label}」資料，無法判定變化。",
                        f"At least one period lacks data for {label}. The change is unknown.")
            not_evaluated.append({"rules": rule, "reason": reason})
    if "google_organic_sessions" in missing and "organic_sessions" not in missing:
        warnings.append(tr("至少一期缺少 Google 自然搜尋工作階段，其他搜尋來源仍列入自然搜尋合計。",
                           "Google organic sessions are missing for at least one period. "
                           "Organic search totals include other search sources."))


def _ga4_gaps(not_evaluated, warnings, totals, qualities, comparability):
    """Append the rules the GA4 reads cannot support, the A13 note and the GA4 quality warnings."""
    quality_now, quality_old = qualities
    same_ga4_timezone, ga4_evaluable = comparability
    if ga4_evaluable:
        _ga4_metric_gaps(totals, not_evaluated, warnings)
    else:
        not_evaluated.append({"rules": "A10-A12/A14（GA4）", "reason": tr(
            "GA4 品質資訊不足、受限制、兩期時區不可比較或任一期沒有正式網域列；不推定零值跌幅或追蹤故障。",
            "GA4 quality restrictions, incomplete metadata, incompatible time zones or missing production rows "
            "prevent confirming a drop to zero or a tracking failure.")})
    not_evaluated.append({"rules": "A13", "reason": tr(
        "尚未核對 GSC 屬性與 GA4 主機範圍、來源時區；clicks 與 sessions 不能直接對帳。",
        "The GSC property, GA4 host scope and source time zones have not been reconciled. "
        "Avoid comparing clicks directly with sessions.")})
    for prefix, quality in ((tr("本週：", "This week, "), quality_now), (tr("上週：", "Last week, "), quality_old)):
        warnings.extend(prefix + warning for warning in quality["ga4_warnings"])
    if not same_ga4_timezone:
        warnings.append(tr("GA4 兩期時區不同或未知，停止週對週比較。",
                           "GA4 time zones differ or are unknown. The weeks cannot be compared."))
    if not ga4_evaluable:
        warnings.append(tr("GA4 表格只列 API 回傳的觀測值，完整度或兩期可比性未確認，變化百分比不予計算。",
                           "GA4 shows observed values only. Percentage changes require comparable, complete data."))


def build_weekly_report(gsc, ga4, settings, end_date=None, top_n=20, now=None, rules=None,
                        production_hosts=None):
    # Anomaly detection also filters GA4 rows. Use the same request-local settings
    # for both passes, including callers that invoke the report builder directly.
    if production_hosts is not None:
        settings = replace(settings, production_hosts=tuple(production_hosts))
    sample = comparison.sample_dates(ga4, settings)
    if sample and end_date is None and now is None:
        end_date = sample["end"]
    end = date.fromisoformat(end_date) if end_date else settings.default_end_date(now)
    if not 1 <= top_n <= 100:
        raise ValueError("top_n must be between 1 and 100")
    current = (end - timedelta(days=6), end)
    previous = (end - timedelta(days=13), end - timedelta(days=7))
    baseline_window = (end - timedelta(days=7 * BASELINE_WEEKS + 6), end - timedelta(days=7))

    details, controls, ga4_pair = _weekly_sources(
        (gsc, ga4), (current, previous, baseline_window), settings, production_hosts)
    site_now, site_old, baseline_site = controls
    # Only the property controls need a weekly average. A8 checks query membership.
    scope = _search_scope(controls, current[0], baseline_window[0])
    gsc_now, gsc_old, baseline_rows = _usable_details(details, scope)
    baseline = None
    if baseline_site or baseline_rows:
        weekly_average = [{**r, "clicks": r["clicks"] / BASELINE_WEEKS,
                           "impressions": r["impressions"] / BASELINE_WEEKS} for r in baseline_site]
        baseline = {"gsc": baseline_rows,
                    "gsc_truncated": scope.get("truncated", False),
                    "gsc_site": weekly_average if scope["baseline_days"] == 7 * BASELINE_WEEKS else []}

    # Measure data quality on raw rows before anomaly detection rechecks hosts.
    (ga_now, quality_now), (ga_old, quality_old) = ga4_pair
    same_ga4_timezone = bool(quality_now["time_zone"]) and quality_now["time_zone"] == quality_old["time_zone"]
    ga4_status = comparison.analytics_status(ga4_pair[1], ga4_pair[0])
    ga4_evaluable = ga4_status == "comparable"
    if quality_now.get("truncated"):
        ga_now = []
    if quality_old.get("truncated"):
        ga_old = []

    findings = detect_anomalies({"gsc": gsc_now, "gsc_site": site_now, "ga4": ga_now,
                                "baseline": baseline, "data_quality": quality_now,
                                "gsc_comparable": scope["periods_comparable"],
                                "ga4_evaluable": ga4_evaluable, "cross_source_comparable": False},
                                {"gsc": gsc_old, "gsc_site": site_old, "ga4": ga_old,
                                 "data_quality": quality_old}, rules, settings)
    for item in findings:
        item.pop("data_quality", None)

    not_evaluated, warnings = _gsc_gaps(baseline, scope, (gsc_now, gsc_old))
    ai_sources = (rules or {}).get("ai_sources", RULES["ai_sources"])
    ga4_totals = {"current": _ga4_totals(ga_now, ai_sources),
                  "previous": _ga4_totals(ga_old, ai_sources)}
    _ga4_gaps(not_evaluated, warnings, ga4_totals, (quality_now, quality_old),
              (same_ga4_timezone, ga4_evaluable))
    warnings.append(tr("GSC 頁面／查詢為 API 回傳的診斷明細，可能省略匿名或其他列；不能加總為全站、推定未回傳項目為零或計算可信覆蓋率。",
                       "GSC page and query results may omit anonymous or other rows. Do not sum them for site totals, "
                       "treat missing rows as zero or infer coverage."))
    if quality_now["pollution_warning"]:
        ratio = f"{quality_now['pollution_ratio']:.0%}"
        warnings.append(tr(f"資料污染警告：本週 GA4 有 {ratio} sessions 來自非正式網域。",
                           f"Check the host filter. Nonproduction hosts accounted for {ratio} of GA4 sessions this week."))
    # A chosen host list is a scope decision; only prompt when hosts were derived from site_url.
    if quality_now["subdomain_sessions"] and not settings.hosts_explicit:
        hosts = tr("、", ", ").join(quality_now["subdomain_hosts"])
        sessions = f"{quality_now['subdomain_sessions']:,}"
        warnings.append(tr(f"同網域其他子網域（{hosts}）本週 {sessions} sessions 未計入 GA4；"
                           "Search Console 網域屬性會計入這些子網域，若它們也是正式站，請傳 production_hosts。",
                           f"GA4 excludes {sessions} sessions this week from sibling hosts including {hosts}. "
                           "The GSC domain property includes them. Set production_hosts if they are production sites."))

    origin = settings.canonical_origin
    gsc_totals = {"current": _gsc_totals(site_now), "previous": _gsc_totals(site_old),
                  "baseline_weekly_avg": _gsc_totals(baseline["gsc_site"]) if baseline and baseline["gsc_site"] else None}
    gsc_totals["change_pct"] = {k: _change(gsc_totals["current"][k], gsc_totals["previous"][k])
                                if scope["periods_comparable"] else None for k in gsc_totals["current"]}
    ga4_totals["change_pct"] = {k: _change(ga4_totals["current"][k], ga4_totals["previous"][k]) if ga4_evaluable else None
                                for k in ga4_totals["current"]}
    return {
        "site": origin,
        "fixture": settings.connector == "fixture",
        "timezone": settings.timezone,
        "data_scope": {"gsc": {**scope, "aggregation": "byProperty", "dimensions": ["date"],
                                "timezone": "America/Los_Angeles", "site_url": settings.gsc_site_url,
                                "details": "returned_query_page_rows"},
                       "ga4": {"status": ga4_status, "production_hosts": list(settings.production_hosts),
                               "periods_comparable": ga4_evaluable,
                               "current_timezone": quality_now["time_zone"],
                               "previous_timezone": quality_old["time_zone"]},
                       "cross_source_comparable": False},
        "periods": {"current": _window(*current), "previous": _window(*previous),
                    "baseline": {**_window(*baseline_window), "weeks": BASELINE_WEEKS}},
        "totals": {"gsc": gsc_totals, "ga4": ga4_totals},
        "data_quality": {"current": quality_now, "previous": quality_old},
        "top_pages": _movers(gsc_now, gsc_old, "page", origin),
        "top_queries": _movers(gsc_now, gsc_old, "query", origin),
        "findings": findings[:top_n],
        "findings_total": len(findings),
        "priority_counts": {p: sum(f["priority"] == p for f in findings) for p in ("P0", "P1", "P2")},
        "not_evaluated": not_evaluated,
        "warnings": warnings,
    }
