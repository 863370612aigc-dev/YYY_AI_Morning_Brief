from __future__ import annotations

from typing import Any

from .market_mapper import map_sectors
from .normalizer import NewsItem


def classify_items(
    items: list[NewsItem],
    keywords: dict[str, Any],
    watchlist: dict[str, Any],
    min_score: int,
) -> list[NewsItem]:
    classified: list[NewsItem] = []
    for item in items:
        score, tags = score_item(item, keywords)
        item.score = score
        item.tags = tags
        item.sectors = map_sectors(item.title + " " + item.summary_raw, watchlist)
        item.impact = build_impact(item)
        item.risk = "需结合原文、后续公告和监管文件继续核验；本内容不构成投资建议。"
        if item.score >= min_score:
            classified.append(item)
    return sorted(classified, key=lambda value: value.score, reverse=True)


def score_item(item: NewsItem, keywords: dict[str, Any]) -> tuple[int, list[str]]:
    text = f"{item.title} {item.summary_raw} {item.source} {item.category}".lower()
    tags: list[str] = []
    score = 0

    core_matches = count_matches(text, keywords.get("core_ai_keywords", []))
    policy_matches = count_matches(text, keywords.get("policy_keywords", []))
    market_matches = count_matches(text, keywords.get("market_keywords", []))

    if core_matches:
        tags.append("AI相关")
    if policy_matches or item.category == "policy":
        tags.append("政策监管")
    if market_matches or item.category == "filing":
        tags.append("市场观察")

    score += min(40, core_matches * 8)
    score += min(25, policy_matches * 8)
    score += min(25, market_matches * 8)
    score += source_trust_score(item)

    if item.category in {"global_ai", "ai_infrastructure"}:
        score += 20
    if item.category in {"policy", "filing"}:
        score += 8
    if not item.published_at:
        score -= 3

    return max(0, min(100, score)), tags or ["公开资讯"]


def count_matches(text: str, keywords: Any) -> int:
    if not isinstance(keywords, list):
        return 0
    count = 0
    for keyword in keywords:
        token = str(keyword).strip().lower()
        if token and token in text:
            count += 1
    return count


def source_trust_score(item: NewsItem) -> int:
    trusted_names = [
        "gov",
        "政府",
        "工业和信息化部",
        "国家",
        "证券交易所",
        "sec",
        "openai",
        "deepmind",
        "microsoft",
        "nvidia",
    ]
    text = f"{item.source} {item.url}".lower()
    return 10 if any(name.lower() in text for name in trusted_names) else 6


def build_impact(item: NewsItem) -> str:
    sectors = "、".join(item.sectors[:3]) if item.sectors else "AI产业链"
    if "政策监管" in item.tags:
        return f"信息整理：可能影响{sectors}的合规要求、产业支持或监管预期。"
    if "市场观察" in item.tags:
        return f"信息整理：可关注其对{sectors}供需、订单、资本开支或竞争格局的潜在影响。"
    return f"信息整理：可作为观察{sectors}技术进展、产品节奏和生态变化的参考。"
