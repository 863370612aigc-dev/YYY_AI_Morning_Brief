from __future__ import annotations

from datetime import datetime
from typing import Any

from .normalizer import NewsItem
from .utils import parse_datetime


def score_investment_relevance(item: NewsItem, now: datetime, policy_keywords: list[str]) -> tuple[int, list[str]]:
    tags: list[str] = []
    score = 0

    if item.sectors:
        score += min(30, 10 + len(item.sectors) * 8)
        tags.append("产业链相关")

    if item.sector_keys:
        score += 20
        tags.append("客户关注板块")

    if item.matched_stocks:
        score += min(15, len(item.matched_stocks) * 8)
        tags.append("龙头股相关")

    catalyst_score = 0
    if item.catalyst_types:
        catalyst_score += min(15, len(item.catalyst_types) * 4)
        tags.extend(item.catalyst_types[:3])
    if any(keyword.lower() in f"{item.title} {item.summary_raw}".lower() for keyword in policy_keywords):
        catalyst_score = max(catalyst_score, 10)
        if "政策催化" not in tags:
            tags.append("政策催化")
    score += min(15, catalyst_score)

    score += source_trust_score(item)
    score += timeliness_score(item, now)

    return max(0, min(100, score)), dedupe_tags(tags) or ["公开信息"]


def source_trust_score(item: NewsItem) -> int:
    text = f"{item.source} {item.url}".lower()
    top_sources = [
        "gov",
        "政府",
        "工业和信息化部",
        "国家发展改革委",
        "证券交易所",
        "sse",
        "szse",
        "hkex",
        "openai",
        "deepmind",
        "microsoft",
        "nvidia",
        "amd",
        "broadcom",
        "tsmc",
        "asml",
        "micron",
    ]
    return 10 if any(source.lower() in text for source in top_sources) else 6


def timeliness_score(item: NewsItem, now: datetime) -> int:
    published = parse_datetime(item.published_at)
    if not published:
        return 4
    if published.tzinfo is None:
        published = published.replace(tzinfo=now.tzinfo)
    else:
        published = published.astimezone(now.tzinfo)
    hours = max(0.0, (now - published).total_seconds() / 3600)
    if hours <= 24:
        return 10
    if hours <= 72:
        return 7
    return 4


def dedupe_tags(tags: list[str]) -> list[str]:
    result: list[str] = []
    for tag in tags:
        if tag not in result:
            result.append(tag)
    return result
