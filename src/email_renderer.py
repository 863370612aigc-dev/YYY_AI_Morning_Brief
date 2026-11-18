from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .utils import DATA_DIR, TEMPLATE_DIR, http_url


WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]

# Gmail 会把超过约 102KB 的正文截断（"[邮件已截断]"），尾部小节整段丢失。
# 留出余量后按 96KB 作为预算：各数据源丰俭不一（资金流模块在数据齐全时能到 11KB），
# 固定条数无法保证不超限，所以改为按预算逐级收紧展示条数。
EMAIL_BUDGET_BYTES = 96 * 1024

# 从宽到紧的展示档位；越靠后保留的条目越少，但各小节始终都在。
DISPLAY_TIERS: list[dict[str, int]] = [
    {"policy": 5, "domestic": 8, "overseas": 6, "radar": 6, "kr_news": 6},
    {"policy": 5, "domestic": 7, "overseas": 5, "radar": 5, "kr_news": 5},
    {"policy": 4, "domestic": 6, "overseas": 4, "radar": 4, "kr_news": 5},
    {"policy": 4, "domestic": 5, "overseas": 4, "radar": 3, "kr_news": 4},
    {"policy": 3, "domestic": 4, "overseas": 3, "radar": 2, "kr_news": 4},
    {"policy": 3, "domestic": 3, "overseas": 3, "radar": 0, "kr_news": 3},
]


def build_subject(report: dict[str, Any]) -> str:
    """主题行直接携带关键行情，客户不点开也能看到隔夜方向。"""
    date_text = format_date_cn(report.get("report_date", ""))
    parts = [f"AI产业链盘前情报｜{date_text}"]

    us_market = report.get("us_market") or {}
    indices = [item for item in us_market.get("indices", []) if item.get("change_pct")]
    if indices:
        index_text = " ".join(
            f"{item.get('short') or item.get('name')}{item.get('change_pct')}" for item in indices[:2]
        )
        parts.append(index_text)

    focus = "、".join(
        direction.get("name", "")
        for direction in (report.get("focus_directions") or [])[:2]
        if direction.get("name")
    )
    if focus:
        parts.append(f"关注：{focus}")
    return "｜".join(parts)


def format_date_cn(report_date: str) -> str:
    try:
        parsed = datetime.strptime(report_date, "%Y-%m-%d")
        return f"{parsed.month}月{parsed.day}日 周{WEEKDAY_CN[parsed.weekday()]}"
    except ValueError:
        return report_date


def render_email(report: dict[str, Any], generated_at: str = "") -> tuple[str, str]:
    """按体积预算渲染：逐档收紧条目数，直到正文不会被 Gmail 截断。"""
    lead_stories_present = "lead_stories" in report
    render_report = dict(report)
    if lead_stories_present:
        render_report["lead_stories"] = normalize_lead_stories(report.get("lead_stories"))
    if "sections" in report:
        render_report["sections"] = normalize_sections(report.get("sections"))
    if "stock_radar" in report:
        render_report["stock_radar"] = normalize_stock_radar(report.get("stock_radar"))
    if "catalyst_entries" in report:
        render_report["catalyst_entries"] = normalize_catalyst_entries(report.get("catalyst_entries"))
    if "items" in report:
        render_report["items"] = normalize_event_list(report.get("items"))
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = environment.get_template("daily_email.html")
    date_display = format_date_cn(render_report.get("report_date", ""))

    html = ""
    for tier in DISPLAY_TIERS:
        render_report["limits"] = tier
        html = minify_html(
            template.render(report=render_report, generated_at=generated_at, date_display=date_display)
        )
        if len(html.encode("utf-8")) <= EMAIL_BUDGET_BYTES:
            break
    else:
        print(
            f"Email still {len(html.encode('utf-8')) // 1024}KB at the tightest tier; "
            "Gmail may clip the tail."
        )

    return html, build_text_summary(render_report, generated_at)


def minify_html(html: str) -> str:
    """压缩HTML体积：Gmail 会截断约102KB以上的邮件正文，导致尾部内容丢失。"""
    # 去掉模板注释（节标记等）
    html = re.sub(r"<!--(?!\[if).*?-->", "", html, flags=re.S)
    # 去掉每行缩进并合并空行；标签间换行在表格布局中无渲染意义
    lines = [line.strip() for line in html.split("\n")]
    html = "\n".join(line for line in lines if line)
    # 相邻标签之间的换行直接去掉（块级布局不受影响）
    return re.sub(r">\n<", "><", html)


def html_to_text(html: str) -> str:
    """纯文本降级版：只保留头部摘要，避免与HTML正文叠加撑大邮件体积。"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)
    if len(text) > 2500:
        text = text[:2500] + "\n……\n完整内容请使用支持 HTML 的邮件客户端查看。"
    return text


def normalize_lead_stories(raw: Any) -> list[dict[str, Any]]:
    """Normalize the optional reader-first stories without inventing missing values."""
    if not isinstance(raw, list):
        return []
    fields = ("title", "source", "url", "published_at", "summary", "section", "check")
    section_labels = {"policy": "政策", "domestic": "产业", "overseas": "海外"}
    stories: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        story: dict[str, Any] = {field: str(item.get(field) or "") for field in fields}
        story["section"] = section_labels.get(story["section"], story["section"])
        story["url"] = http_url(story["url"])
        story["related_sources"] = normalize_related_sources(item.get("related_sources"), story["url"])
        if story["title"]:
            stories.append(story)
    return stories[:3]


def url_identity(url: str) -> tuple[str, str, str, str, str]:
    parsed = urlsplit(url)
    return (
        parsed.scheme.casefold(),
        parsed.netloc.casefold(),
        parsed.path,
        parsed.query,
        parsed.fragment,
    )


def normalize_related_sources(raw: Any, primary_url: str = "") -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    seen = {url_identity(primary_url)} if primary_url else set()
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = http_url(item.get("url"))
        identity = url_identity(url)
        if not url or identity in seen:
            continue
        title = str(item.get("title") or "").strip()
        source = str(item.get("source") or "").strip()
        if not title and not source:
            continue
        seen.add(identity)
        out.append({"source": source, "title": title, "url": url})
    return out


def normalize_event_item(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    out = dict(item)
    out["url"] = http_url(out.get("url"))
    out["related_sources"] = normalize_related_sources(item.get("related_sources"), out["url"])
    return out


def normalize_event_list(raw: Any) -> list[Any]:
    return [normalize_event_item(item) for item in raw] if isinstance(raw, list) else []


def normalize_sections(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): normalize_event_list(value) if isinstance(value, list) else value
        for key, value in raw.items()
    }


def normalize_stock_radar(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    slots: list[dict[str, Any]] = []
    for slot in raw:
        if not isinstance(slot, dict):
            continue
        out = dict(slot)
        out["headlines"] = normalize_event_list(slot.get("headlines"))
        slots.append(out)
    return slots


def normalize_catalyst_entries(raw: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(raw, dict):
        return {}
    sections: dict[str, list[dict[str, Any]]] = {}
    seen: dict[tuple[str, ...], dict[str, Any]] = {}
    for key, values in raw.items():
        entries: list[dict[str, Any]] = []
        if not isinstance(values, list):
            continue
        for value in values:
            if not isinstance(value, dict):
                continue
            entry = dict(value)
            entry["title"] = str(value.get("title") or "").strip()
            entry["source"] = str(value.get("source") or "").strip()
            entry["url"] = http_url(value.get("url"))
            entry["related_sources"] = normalize_related_sources(value.get("related_sources"), entry["url"])
            if not entry["title"] and not entry["url"]:
                continue
            identity = (
                url_identity(entry["url"])
                if entry["url"]
                else ("title", entry["title"].casefold())
            )
            if identity in seen:
                seen_entry = seen[identity]
                seen_entry["related_sources"] = normalize_related_sources(
                    seen_entry["related_sources"] + entry["related_sources"], seen_entry["url"]
                )
                continue
            seen[identity] = entry
            entries.append(entry)
        if entries:
            sections[str(key)] = entries
    return sections


def build_text_summary(report: dict[str, Any], generated_at: str = "") -> str:
    """Build a compact plain-text reader path from report data, including source URLs."""
    lines = [
        str(report.get("title") or "AI产业链盘前情报"),
        f"日期：{format_date_cn(str(report.get('report_date') or ''))}",
    ]
    if generated_at:
        lines.append(f"生成时间：{generated_at}")
    conclusion = str(report.get("one_line_conclusion") or "本期暂无核心结论。")

    stories = normalize_lead_stories(report.get("lead_stories"))
    if "lead_stories" in report:
        lines.extend(["", "盘前要闻"])
        if not stories:
            lines.append("本期暂无可列入导读的原文。")
        for index, story in enumerate(stories, 1):
            lines.append(f"{index}. {story['title']}")
            lines.append(f"来源：{story['source'] or '来源未注明'}")
            if story["published_at"]:
                lines.append(f"时间：{story['published_at']}（北京时间）")
            else:
                lines.append("时间：发布时间未核实")
            if story["section"]:
                lines.append(f"栏目：{story['section']}")
            if story["summary"]:
                lines.append(f"摘要：{story['summary']}")
            if story["check"]:
                lines.append(f"读原文时可核对：{story['check']}")
            if story["url"]:
                lines.append(f"原文：{story['url']}")
            for related in story["related_sources"]:
                lines.append(
                    f"副来源：{related['source'] or '来源未注明'}｜{related['title'] or '原文'}｜{related['url']}"
                )
        lines.extend(["", "核心结论", conclusion])
    else:
        lines.extend(["", "核心结论", conclusion])
        briefing = [row for row in (report.get("briefing") or []) if isinstance(row, dict)]
        lines.extend(["", "盘前导读"])
        if briefing:
            for row in briefing:
                label = str(row.get("label") or "要点")
                text = str(row.get("text") or "").strip()
                if text:
                    lines.append(f"{label}：{text}")
        else:
            lines.append("本期暂无导读。")

    catalyst_entries = normalize_catalyst_entries(report.get("catalyst_entries"))
    appendix: list[str] = []
    seen_urls = {url_identity(story["url"]) for story in stories if story["url"]}
    for story in stories:
        seen_urls.update(url_identity(item["url"]) for item in story["related_sources"])
    appendix_candidates: list[tuple[str, dict[str, Any]]] = []
    for item in normalize_event_list(report.get("items")):
        if isinstance(item, dict) and item.get("related_sources"):
            appendix_candidates.append(("资讯", item))
    for category, entries in catalyst_entries.items():
        for entry in entries:
            if entry.get("related_sources"):
                appendix_candidates.append((category, entry))
    for category, entry in appendix_candidates:
        new_lines = []
        for index, article in enumerate([entry, *entry["related_sources"]]):
            url = article.get("url")
            if not url or url_identity(url) in seen_urls:
                continue
            seen_urls.add(url_identity(url))
            source = article.get("source") or "来源未注明"
            label = f"主来源：{source}" if index == 0 else f"副来源：{source}｜{article.get('title') or '原文'}"
            new_lines.append(f"{label}｜{url}")
        if new_lines:
            appendix.extend([f"{category}｜{entry.get('title') or '原文'}", *new_lines])
    if appendix:
        lines.extend(["", "多来源原文", *appendix])

    risks = [str(tip).strip() for tip in (report.get("risk_tips") or []) if str(tip).strip()]
    if risks:
        lines.extend(["", "风险提示"])
        lines.extend(f"· {tip}" for tip in risks)
    return "\n".join(lines)


def write_preview(html: str) -> Path:
    path = DATA_DIR / "preview_daily_email.html"
    path.write_text(html, encoding="utf-8")
    return path
