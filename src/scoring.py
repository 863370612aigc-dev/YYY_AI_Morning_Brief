from __future__ import annotations

from datetime import datetime
from typing import Any

from .normalizer import NewsItem
from .utils import keyword_in_text, parse_datetime


# 消费数码/娱乐向内容对盘前决策价值低，命中即扣分。
FLUFF_KEYWORDS = [
    "游戏",
    "玩家",
    "Steam",
    "PlayStation",
    "Switch",
    "手柄",
    "键盘",
    "鼠标",
    "耳机",
    "显示器",
    "电视剧",
    "电影",
    "综艺",
    "网剧",
    "促销",
    "优惠",
    "秒杀",
    "折扣",
    "开箱",
    "上手体验",
    "Windows 11",
    "Windows 10",
    "Win11",
    "壁纸",
    "表情包",
]


def score_investment_relevance(
    item: NewsItem,
    now: datetime,
    policy_keywords: list[str],
    core_keywords: list[str] | None = None,
) -> tuple[int, list[str]]:
    tags: list[str] = []
    score = 0

    if item.sectors:
        score += min(30, 10 + len(item.sectors) * 8)
        tags.append("产业链相关")

    if item.sector_keys:
        score += 20
        tags.append("客户关注板块")

    if item.matched_stocks:
        score += min(25, len(item.matched_stocks) * 12)
        tags.append("龙头股相关")

    # 板块关键词没命中时，仍给 AI 泛相关内容一个基础分，
    # 避免 OpenAI/大模型等纯 AI 事件被一刀切过滤。
    if not item.sectors and core_keywords:
        text = f"{item.title} {item.summary_raw}".lower()
        matched_core = sum(1 for keyword in core_keywords if keyword_in_text(str(keyword), text))
        if matched_core:
            score += min(22, 10 + matched_core * 5)
            tags.append("AI相关")

    catalyst_score = 0
    if item.catalyst_types:
        catalyst_score += min(15, len(item.catalyst_types) * 4)
        tags.extend(item.catalyst_types[:3])
    if any(keyword_in_text(keyword, f"{item.title} {item.summary_raw}".lower()) for keyword in policy_keywords):
        catalyst_score = max(catalyst_score, 10)
        if "政策催化" not in tags:
            tags.append("政策催化")
    score += min(15, catalyst_score)

    # 官方政策源（部委、政府网）单独加基础分：
    # 政策标题往往不含产业链关键词，但对客户判断风向价值高。
    if item.category == "policy":
        score += 12
        tags.append("官方政策源")

    score += source_trust_score(item)
    score += timeliness_score(item, now)

    fluff_text = f"{item.title} {item.summary_raw}".lower()
    if any(keyword_in_text(keyword, fluff_text) for keyword in FLUFF_KEYWORDS):
        score -= 15
        tags.append("消费向")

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
        return 0
    if published.tzinfo is None:
        published = published.replace(tzinfo=now.tzinfo)
    else:
        published = published.astimezone(now.tzinfo)
    hours = (now - published).total_seconds() / 3600
    if hours < 0:
        return 0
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
