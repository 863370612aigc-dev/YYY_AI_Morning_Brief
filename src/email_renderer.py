from __future__ import annotations

from email.utils import formatdate
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .utils import DATA_DIR, TEMPLATE_DIR


def build_subject(report_date: str) -> str:
    return f"【AI日报】{report_date}｜全球AI资讯、国内政策与市场影响摘要"


def render_email(report: dict[str, Any]) -> tuple[str, str]:
    environment = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = environment.get_template("daily_email.html")
    html = template.render(report=report, generated_at=formatdate(localtime=True))
    text = html_to_text(html)
    return html, text


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text("\n", strip=True)


def write_preview(html: str) -> Path:
    path = DATA_DIR / "preview_daily_email.html"
    path.write_text(html, encoding="utf-8")
    return path
