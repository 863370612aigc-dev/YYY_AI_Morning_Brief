from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .utils import DATA_DIR, TEMPLATE_DIR


WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]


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
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = environment.get_template("daily_email.html")
    html = template.render(
        report=report,
        generated_at=generated_at,
        date_display=format_date_cn(report.get("report_date", "")),
    )
    text = html_to_text(html)
    return html, text


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text("\n", strip=True)


def write_preview(html: str) -> Path:
    path = DATA_DIR / "preview_daily_email.html"
    path.write_text(html, encoding="utf-8")
    return path
