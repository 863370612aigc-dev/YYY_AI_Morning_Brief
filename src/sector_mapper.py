from __future__ import annotations

from typing import Any

from .normalizer import NewsItem
from .utils import keyword_in_text


def map_item_to_sectors(text: str, sector_config: dict[str, Any]) -> list[dict[str, str]]:
    sectors = sector_config.get("sectors", {})
    if not isinstance(sectors, dict):
        return []

    lowered = text.lower()
    matched: list[dict[str, str]] = []
    for key, config in sectors.items():
        if not isinstance(config, dict):
            continue
        aliases = config.get("aliases") or []
        if not isinstance(aliases, list):
            aliases = []
        for alias in aliases:
            token = str(alias).strip()
            if token and keyword_in_text(token, lowered):
                matched.append(
                    {
                        "key": str(key),
                        "name": str(config.get("name") or key),
                        "logic": str(config.get("logic") or ""),
                    }
                )
                break
    return matched


def build_sector_signals(items: list[NewsItem], sector_config: dict[str, Any]) -> list[dict[str, Any]]:
    sectors = sector_config.get("sectors", {})
    if not isinstance(sectors, dict):
        return []

    signals: list[dict[str, Any]] = []
    for key, config in sectors.items():
        if not isinstance(config, dict):
            continue
        sector_items = [item for item in items if key in item.sector_keys]
        if not sector_items:
            continue

        score_sum = sum(item.score for item in sector_items)
        if score_sum >= 180 or len(sector_items) >= 3:
            stance = "偏强"
        else:
            stance = "中性偏强"

        top_titles = "；".join(short_title(item) for item in sector_items[:2])
        reason = f"今日命中 {len(sector_items)} 条公开信息，重点包括：{top_titles}。"

        signals.append(
            {
                "key": str(key),
                "name": str(config.get("name") or key),
                "stance": stance,
                "reason": reason,
                "focus": str(config.get("logic") or "关注后续公开新闻、公告和政策变化。"),
                "item_count": len(sector_items),
                "score": score_sum,
                "items": [
                    {
                        "title": item.title,
                        "source": item.source,
                        "url": item.url,
                        "score": item.score,
                    }
                    for item in sector_items[:4]
                ],
            }
        )
    return sorted(signals, key=lambda value: (value.get("score", 0), value.get("item_count", 0)), reverse=True)


def pick_focus_directions(sector_signals: list[dict[str, Any]], limit: int = 5) -> list[dict[str, str]]:
    ranked = sorted(sector_signals, key=lambda value: (value.get("score", 0), value.get("item_count", 0)), reverse=True)
    selected = ranked[:limit]
    return [
        {
            "name": str(item.get("name") or ""),
            "focus": str(item.get("focus") or "关注公开信息变化。"),
        }
        for item in selected
    ]


def short_title(item: NewsItem, limit: int = 48) -> str:
    title = " ".join(item.title.split())
    if len(title) > limit:
        title = title[: limit - 1].rstrip() + "…"
    return f"{item.source}：{title}"
