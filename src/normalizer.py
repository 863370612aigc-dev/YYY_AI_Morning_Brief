from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class NewsItem:
    title: str
    url: str
    source: str
    published_at: str | None
    summary_raw: str
    category: str
    language: str
    collected_at: str
    translated: bool = False
    score: int = 0
    tags: list[str] = field(default_factory=list)
    sectors: list[str] = field(default_factory=list)
    sector_keys: list[str] = field(default_factory=list)
    sector_logics: list[str] = field(default_factory=list)
    matched_stocks: list[dict[str, str]] = field(default_factory=list)
    catalyst_types: list[str] = field(default_factory=list)
    event_type: str = ""
    policy_department: str = ""
    impact: str = ""
    risk: str = ""
    related_sources: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_item(raw: dict[str, Any], collected_at: datetime) -> NewsItem:
    title = " ".join(str(raw.get("title") or "").split())
    summary = " ".join(str(raw.get("summary_raw") or raw.get("summary") or "").split())
    return NewsItem(
        title=title,
        url=str(raw.get("url") or "").strip(),
        source=str(raw.get("source") or "Unknown").strip(),
        published_at=raw.get("published_at"),
        summary_raw=summary,
        category=str(raw.get("category") or "global_ai").strip(),
        language=detect_language(title + summary),
        collected_at=collected_at.isoformat(),
    )


def detect_language(text: str) -> str:
    cjk_count = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    return "zh" if cjk_count >= 2 else "en"
