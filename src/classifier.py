from __future__ import annotations

from typing import Any

from .catalyst_analyzer import analyze_catalysts
from .normalizer import NewsItem
from .policy_tracker import analyze_policy
from .scoring import score_investment_relevance
from .sector_mapper import map_item_to_sectors
from .stock_mapper import map_item_to_stocks


def classify_items(
    items: list[NewsItem],
    keywords: dict[str, Any],
    sector_config: dict[str, Any],
    stock_config: dict[str, Any],
    policy_config: dict[str, Any],
    min_score: int,
    now,
) -> list[NewsItem]:
    classified: list[NewsItem] = []
    policy_keywords = policy_config.get("keywords") or keywords.get("policy_keywords", [])
    if not isinstance(policy_keywords, list):
        policy_keywords = []

    for item in items:
        text = f"{item.title} {item.summary_raw} {item.source} {item.category}"
        sector_matches = map_item_to_sectors(text, sector_config)
        item.sectors = [match["name"] for match in sector_matches]
        item.sector_keys = [match["key"] for match in sector_matches]
        item.sector_logics = [match["logic"] for match in sector_matches if match.get("logic")]
        item.matched_stocks = map_item_to_stocks(text, stock_config)

        is_policy, department, matched_policy_keywords = analyze_policy(item, policy_config)
        item.policy_department = department if is_policy else ""
        item.catalyst_types, item.event_type = analyze_catalysts(item)
        if is_policy and "政策催化" not in item.catalyst_types:
            item.catalyst_types.insert(0, "政策催化")

        item.score, item.tags = score_investment_relevance(item, now, [str(value) for value in policy_keywords])
        if matched_policy_keywords:
            for keyword in matched_policy_keywords[:3]:
                tag = f"政策关键词:{keyword}"
                if tag not in item.tags:
                    item.tags.append(tag)
        item.impact = build_impact(item)
        item.risk = build_risk(item)

        if item.score >= min_score:
            classified.append(item)

    return sorted(classified, key=lambda value: value.score, reverse=True)


def build_impact(item: NewsItem) -> str:
    sectors = "、".join(item.sectors[:3]) if item.sectors else "AI产业链"
    catalysts = "、".join(item.catalyst_types[:3]) if item.catalyst_types else "产业催化"
    stocks = "、".join(stock["name"] for stock in item.matched_stocks[:3]) if item.matched_stocks else ""
    if item.policy_department:
        return f"信息整理：{item.policy_department}相关公开信息可能影响{sectors}的政策预期或项目落地节奏。"
    if stocks:
        return f"信息整理：事件涉及{stocks}，可关注其对{sectors}的{catalysts}影响。"
    return f"信息整理：可关注该事件对{sectors}的{catalysts}影响。"


def build_risk(item: NewsItem) -> str:
    if "风险催化" in item.catalyst_types:
        return "需重点核验监管、出口管制、供需变化或信息真实性风险；本内容不构成投资建议。"
    return "需结合原文、后续公告、监管文件和行情数据继续核验；本内容不构成投资建议。"
