from __future__ import annotations

from typing import Any

from .normalizer import NewsItem


def analyze_policy(item: NewsItem, policy_config: dict[str, Any]) -> tuple[bool, str, list[str]]:
    text = f"{item.title} {item.summary_raw} {item.source} {item.category}".lower()
    keywords = policy_config.get("keywords") or []
    if not isinstance(keywords, list):
        keywords = []
    matched = [str(keyword) for keyword in keywords if str(keyword).lower() in text]
    is_policy = item.category == "policy" or bool(matched) or is_policy_source(item.source, policy_config)
    department = infer_department(item.source, item.title)
    return is_policy, department, matched


def is_policy_source(source: str, policy_config: dict[str, Any]) -> bool:
    preferred = policy_config.get("preferred_sources") or []
    if not isinstance(preferred, list):
        preferred = []
    return any(str(name) and str(name) in source for name in preferred)


def infer_department(source: str, title: str) -> str:
    text = source + " " + title
    departments = [
        "中国政府网",
        "国家发展改革委",
        "工业和信息化部",
        "科学技术部",
        "国家互联网信息办公室",
        "财政部",
        "证监会",
        "上海证券交易所",
        "深圳证券交易所",
        "新华社",
        "人民日报",
    ]
    for department in departments:
        if department in text:
            return department
    return source or "未标注"
