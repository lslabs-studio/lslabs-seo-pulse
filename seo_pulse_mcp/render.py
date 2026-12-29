"""Chat-ready checkups and Markdown weekly reports based on the computed metrics."""
from .branding import DISPLAY_NAME, footer
from .caller import current_caller
from .messages import language, tr
from .rules import RULE_LABELS

POSITION_RULES = {"A4", "A6"}
RATE_RULES = {"A5"}
RULE_LABELS_EN = {
    "A1": "Site clicks fell", "A2": "Site impressions fell", "A3": "Page clicks fell",
    "A4": "Query fell out of the top 10", "A5": "Low CTR in the top 10",
    "A6": "Query ranks 11–20", "A7": "Query missing this period",
    "A8": "Newly observed query", "A9": "Noncanonical URL in search results",
    "A10": "Organic search sessions fell", "A11": "Key events fell",
    "A12": "Traffic from AI sources changed", "A13": "Gap between GSC clicks and GA4 organic sessions",
    "A14": "Missing or zero daily value to check",
}


def _cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def _number(value):
    if value is None:
        return "—"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.1f}"
    return f"{int(value):,}"


def _percent(value):
    return "—" if value is None else f"{value * 100:.2f}%"


def _position(value):
    return "—" if value is None else f"{value:.1f}"


def _change(value):
    return tr("無法計算", "Unavailable") if value is None else f"{value:+.1f}%".replace("+-", "-")


def _verdict(metric, values, status):
    if status != "comparable":
        return tr(f"{metric}是否增減，目前無法判斷。", f"{metric} cannot be compared yet.")
    pct = values["change_pct"]
    if pct is None:
        return tr(f"{metric}前期為零，無法計算變化百分比。",
                  f"{metric} were zero in the previous period. Percentage change is undefined.")
    if pct == 0:
        return tr(f"{metric}與前期持平。", f"{metric} were unchanged.")
    direction = tr("減少", "fell") if pct < 0 else tr("增加", "rose")
    amount = f"{abs(pct):.1f}%" if abs(pct) >= 0.05 else tr("不到 0.1%", "less than 0.1%")
    return tr(f"{metric}比前期{direction} {amount}。", f"{metric} {direction} by {amount}.")


def _checkup_evidence(result):
    metrics = result["metrics"]
    if result["question"] == "google_outcomes":
        events, rate = metrics["key_events"], metrics["events_per_100_sessions"]
        counts = [tr("—", "unknown") if events[p] is None else _number(events[p]) for p in ("previous", "current")]
        values = tr("關鍵事件前期 {} 次，本期 {} 次。", "The key event count was {} previously and {} this period.").format(*counts)
        if rate["previous"] is not None and rate["current"] is not None:
            values += tr("每百次工作階段分別有 {} 和 {} 次關鍵事件。",
                         " That amounts to {} and {} key events per 100 sessions, respectively.").format(
                _number(rate["previous"]), _number(rate["current"]))
        return values + tr("事件合計無法證明訂單變化或因果關係。",
                           " Event totals cannot establish changes in orders or causation.")
    if result["question"] != "search" or not result["decision"]["can_compare"]:
        return ""
    labels = (("impressions", tr("曝光", "Impressions"), _number),
              ("position", tr("平均排名", "Average position"), _position), ("ctr", tr("點閱率", "CTR"), _percent))
    changes = []
    for key, label, fmt in labels:
        pair = metrics[key]
        if pair["previous"] is not None and pair["current"] is not None:
            changes.append(f'{label} {fmt(pair["previous"])} → {fmt(pair["current"])}')
    return tr("，", ". ").join(changes) + tr("。", ".") if changes else ""


def _observations(result, values):
    counts = []
    for period in ("previous", "current"):
        dates = result["periods"][period]
        count = (tr("次數未知", "no count") if values[period] is None
                 else tr("記錄到 {} 次", "{}").format(_number(values[period])))
        counts.append(tr("{start} 至 {end} {count}", "{count} from {start} to {end}").format(count=count, **dates))
    return tr("依據 {source} 的 {site} 資料，{}，{}。", "{source} for {site} showed {} and {}.").format(
        *counts, source=result["source"], site=result["site"])


def render_checkup(result):
    """Use only the selected source. Never calculate a missing change from raw counts."""
    key, label = {"search": ("clicks", tr("Google 搜尋點擊", "Google Search clicks")),
                  "traffic": ("sessions", tr("工作階段", "Sessions")),
                  "actions": ("key_events", tr("GA4 記錄的關鍵事件", "GA4 key events")),
                  "google_outcomes": ("sessions", tr("Google 自然搜尋工作階段", "Google organic search sessions"))
                  }[result["question"]]
    values = result["metrics"][key]
    marker = tr("【示範資料】", "[Sample data] ") if result["fixture"] else ""
    verdict = marker + _verdict(label, values, result["status"])
    evidence = [_observations(result, values), _checkup_evidence(result)]
    channel = result["channel_change"]
    if channel:
        name = tr("自然搜尋", "Organic Search") if channel["channel"] == "Organic Search" else channel["channel"]
        evidence.append(tr("兩期都有資料的管道中，{}變動最大，從 {} 次變為 {} 次。",
                           "Among channels present in both periods, {} changed the most, from {} to {} sessions.").format(
            name, _number(channel["previous"]), _number(channel["current"])))
    if result["status"] != "comparable":
        evidence.extend(result["limits"])
    if key == "key_events":
        evidence.append(tr("關鍵事件包含多種動作，無法直接推算訂單或詢問量。",
                           "Key events include several types of action. Verify order and inquiry counts separately."))
    return "\n\n".join((verdict, tr("", " ").join(filter(None, evidence)), result["next_step"]))


def _table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return lines


def _finding_value(rule, value):
    if rule in RATE_RULES:
        return _percent(value)
    if rule in POSITION_RULES:
        return _position(value)
    return _number(value)


def _totals(report):
    gsc, ga4 = report["totals"]["gsc"], report["totals"]["ga4"]
    base = gsc.get("baseline_weekly_avg") or {}
    gsc_rows = []
    for key, label, fmt in [("clicks", tr("點擊", "Clicks"), _number),
                            ("impressions", tr("曝光", "Impressions"), _number),
                            ("ctr", "CTR", _percent), ("position", tr("平均排名", "Average position"), _position)]:
        gsc_rows.append([label, fmt(gsc["current"][key]), fmt(gsc["previous"][key]),
                         _change(gsc["change_pct"][key]), fmt(base[key]) if key in base else "—"])
    ga4_rows = [[label, _number(ga4["current"][key]), _number(ga4["previous"][key]), _change(ga4["change_pct"][key])]
                for key, label in [("sessions", "Sessions"),
                                   ("organic_sessions", tr("自然搜尋 sessions", "Organic search sessions")),
                                   ("google_organic_sessions", tr("Google 自然搜尋 sessions", "Google organic sessions")),
                                   ("ai_sessions", tr("AI 來源 sessions", "Sessions from AI sources")),
                                   ("key_events", tr("關鍵事件", "Key events"))]]
    header = [tr("指標", "Metric"), tr("本週", "This week"), tr("上週", "Last week"), tr("變化", "Change")]
    return (["### Google Search Console", ""] + _table(header + [tr("前四週平均", "Prior 4-week average")], gsc_rows)
            + ["", tr("### GA4（已排除測試主機）", "### GA4 (production hosts only)"), ""] + _table(header, ga4_rows))


def _scope_notes(scope):
    gsc, ga4 = scope["gsc"], scope["ga4"]
    unknown = tr("未知", "unknown")
    return [
        tr("- GSC 日期時區：{}；全站總數來自不含 query／page 的屬性控制查詢。",
           "- GSC dates use {}. Site totals come from a property query with no query or page dimension.").format(
            gsc["timezone"]),
        tr("- GA4 資源時區：本週 {}、上週 {}；僅含正式主機：{}。",
           "- GA4 used {} this week and {} last week. Production hosts include {}.").format(
            ga4["current_timezone"] or unknown, ga4["previous_timezone"] or unknown,
            tr("、", ", ").join(ga4["production_hosts"])),
        tr("- — 表示未知或不適用；無法計算包括缺少比較資料與零基期，並非負 100%。",
           "- A dash (—) means unknown or inapplicable. Missing comparisons and zero baselines "
           "leave the percentage change unavailable. Do not infer a 100% drop."),
    ]


def _quality(report):
    lines = [f"- {w}" for w in report["warnings"]]
    skipped = tr("- 未評估 {rules}：{reason}", "- Skipped {rules}. {reason}")
    lines += [skipped.format(**item) for item in report["not_evaluated"]]
    if not lines:
        lines.append(tr("- 未列出品質警示；不代表所有資料均已驗證。",
                        "- No quality warnings were reported. Some data may still be unverified."))
    if report.get("data_scope"):
        lines.extend(_scope_notes(report["data_scope"]))
    q_now, q_old = report["data_quality"]["current"], report["data_quality"]["previous"]
    if q_now.get("truncated") or q_old.get("truncated"):
        return lines
    lines.append(tr("- GA4 排除 sessions：本週 {}（{:.1%}），上週 {}（{:.1%}）。",
                    "- The GA4 host filter excluded {} sessions ({:.1%}) this week and {} ({:.1%}) last week.").format(
        _number(q_now["excluded_sessions"]), q_now["excluded_ratio"],
        _number(q_old["excluded_sessions"]), q_old["excluded_ratio"]))
    return lines


def _entity(item):
    # A literal search query such as "site" must never become a translated label.
    if item["rule"] in {"A1", "A2", "A10", "A11", "A12"} and item["entity"] == "site":
        return tr("全站", "Site")
    if item["rule"] == "A13" and item["entity"] == "Google organic vs GSC":
        return tr("GA4 Google 自然搜尋 vs GSC 點擊", "GA4 Google organic sessions vs GSC clicks")
    return item["entity"]


def _findings(report):
    findings = report["findings"]
    if not findings:
        return [tr("本週沒有觸發任何規則。", "No evaluated rules triggered this week.")]
    labels = RULE_LABELS_EN if language() == "en" else RULE_LABELS
    header = ["#", tr("規則", "Rule"), tr("對象", "Subject"), tr("本週", "This week"),
              tr("上週", "Last week"), tr("變化", "Change"), tr("信心", "Confidence")]
    lines = []
    for priority in ("P0", "P1", "P2"):
        group = [f for f in findings if f["priority"] == priority]
        if not group:
            continue
        rows = [[f["rank"], f"{f['rule']} {labels.get(f['rule'], '')}".strip(), _entity(f),
                 _finding_value(f["rule"], f["current"]), _finding_value(f["rule"], f["previous"]),
                 _change(f["change_pct"]), f"{f['confidence']:.1f}"] for f in group]
        lines += [f"### {priority}", ""] + _table(header, rows) + [""]
        separator = tr("：", " — ")
        lines += [f"- {f['rule']} {f['entity']}{separator}{f['evidence_note']}" for f in group if f.get('evidence_note')]
    if len(findings) < report["findings_total"]:
        lines.append(tr("僅列出前 {} 筆，共 {} 筆。", "Showing the first {} of {} findings.").format(
            len(findings), report["findings_total"]))
    return lines


def _movers(items, label):
    if not items:
        return [tr("本週沒有資料。", "No data this week.")]
    rows = [[i["entity"], _number(i["clicks"]), _number(i["previous_clicks"]), _number(i["impressions"]),
             _position(i['position'])] for i in items]
    return _table([label, tr("點擊", "Clicks"), tr("上週點擊", "Last week's clicks"),
                   tr("曝光", "Impressions"), tr("平均排名", "Average position")], rows)


def _sections(report):
    summary = tr("> 由 AI 依下方數字撰寫 3 句內摘要。",
                 "> AI: Summarize the figures below in up to three sentences.")
    advice = tr("> 由 AI 依「異常與機會」撰寫最多 5 條建議：頁面／查詢、本週／上週／變化%、可能原因（假設）、動作、規則 ID。",
                "> AI: Suggest up to five actions based on the findings. Include the page or query, this and last "
                "week's values, percentage change when available, possible cause as a hypothesis, action and rule ID.")
    return [
        (tr("本週摘要", "Summary"), [summary]), (tr("關鍵數字", "Key metrics"), _totals(report)),
        (tr("資料品質", "Data quality"), _quality(report)),
        (tr("異常與機會", "Findings and opportunities"), _findings(report)),
        (tr("熱門頁面", "Top pages"), _movers(report["top_pages"], tr("頁面", "Page"))),
        (tr("熱門查詢", "Top queries"), _movers(report["top_queries"], tr("查詢", "Query"))),
        (tr("下週建議", "Next steps"), [advice]),
    ]


def render_markdown(report):
    periods = report["periods"]
    span = lambda p: f"{p['start']} – {p['end']}"
    edition = "cloud" if current_caller() is not None else "local"
    attribution = footer(edition)
    title = DISPLAY_NAME if attribution else tr("網站成效週報", "Weekly website report")
    lines = [f"# {title}", ""]
    if report.get("fixture"):
        lines += [tr("> 以下為假資料示範。", "> This report uses sample data."), ""]
    heading = tr("網站：{}｜本週 {}｜上週 {}｜日期選擇時區 {}",
                 "{} · This week {} · Last week {} · Date selection time zone {}")
    lines += [heading.format(report["site"], span(periods["current"]), span(periods["previous"]), report["timezone"]), ""]
    for title, body in _sections(report):
        while body and body[-1] == "":
            body = body[:-1]
        lines += [f"## {title}", ""] + body + [""]
    if attribution:
        lines += ["---", "", attribution, ""]
    return "\n".join(lines)
