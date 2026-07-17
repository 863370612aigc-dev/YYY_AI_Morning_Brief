from __future__ import annotations

import re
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
    html = minify_html(html)
    text = html_to_text(html)
    return html, text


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


def write_preview(html: str) -> Path:
    path = DATA_DIR / "preview_daily_email.html"
    path.write_text(html, encoding="utf-8")
    return path
