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
    core_keywords = keywords.get("core_ai_keywords") or []
    if not isinstance(core_keywords, list):
        core_keywords = []

    for item in items:
        # 只用标题+摘要做匹配；带上来源会让“NVIDIA 官方博客”这类
        # 源名把所有条目都误判成相关个股/板块。
        text = f"{item.title} {item.summary_raw}"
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

        item.score, item.tags = score_investment_relevance(
            item,
            now,
            [str(value) for value in policy_keywords],
            [str(value) for value in core_keywords],
        )
        if matched_policy_keywords:
            for keyword in matched_policy_keywords[:3]:
                tag = f"政策关键词:{keyword}"
                if tag not in item.tags:
                    item.tags.append(tag)
        # 板块合并放在打分之后：只被“顺带提及”某龙头股的文章
        # 不应靠合并板块抬高相关性得分。
        merge_stock_sectors(item)
        item.impact = build_impact(item)
        item.risk = build_risk(item)

        if item.score >= min_score:
            classified.append(item)

    return sorted(classified, key=lambda value: value.score, reverse=True)


def merge_stock_sectors(item: NewsItem) -> None:
    """命中龙头股时，把该股所属板块并入条目板块，保证归类和评分一致。"""
    for stock in item.matched_stocks:
        sector_key = str(stock.get("sector_key") or "")
        sector_name = str(stock.get("sector") or "")
        if sector_key and sector_key not in item.sector_keys:
            item.sector_keys.append(sector_key)
            if sector_name:
                item.sectors.append(sector_name)


def select_balanced(items: list[NewsItem], max_total: int) -> list[NewsItem]:
    """按 政策/国内/海外 三个池子配额选取，避免单一类型刷屏。"""
    policy_pool: list[NewsItem] = []
    domestic_pool: list[NewsItem] = []
    overseas_pool: list[NewsItem] = []
    for item in items:
        if item.category == "policy" or item.policy_department:
            policy_pool.append(item)
        elif item.language == "zh":
            domestic_pool.append(item)
        else:
            overseas_pool.append(item)

    quota_policy = max(4, round(max_total * 0.2))
    quota_domestic = max(8, round(max_total * 0.45))
    quota_overseas = max(6, round(max_total * 0.35))

    selected = (
        policy_pool[:quota_policy]
        + domestic_pool[:quota_domestic]
        + overseas_pool[:quota_overseas]
    )
    if len(selected) < max_total:
        chosen = {id(item) for item in selected}
        leftovers = [item for item in items if id(item) not in chosen]
        selected.extend(leftovers[: max_total - len(selected)])
    return sorted(selected[:max_total], key=lambda item: item.score, reverse=True)


def build_impact(item: NewsItem) -> str:
    sectors = "、".join(item.sectors[:3]) if item.sectors else "AI产业链"
    catalysts = "、".join(item.catalyst_types[:3]) if item.catalyst_types else "产业催化"
    stocks = "、".join(stock["name"] for stock in item.matched_stocks[:3]) if item.matched_stocks else ""
    if item.policy_department:
        return f"{item.policy_department}相关公开信息可能影响{sectors}的政策预期与项目落地节奏，建议关注后续实施细则。"
    if stocks:
        return f"事件涉及{stocks}，或对{sectors}板块形成{catalysts}方向的传导，可结合原文评估实际力度。"
    return f"可关注该事件对{sectors}的{catalysts}影响，留意后续跟进报道。"


def build_risk(item: NewsItem) -> str:
    if "风险催化" in item.catalyst_types:
        return "需重点核验监管、出口管制、供需变化或信息真实性风险；本内容不构成投资建议。"
    return "需结合原文、后续公告、监管文件和行情数据继续核验；本内容不构成投资建议。"
