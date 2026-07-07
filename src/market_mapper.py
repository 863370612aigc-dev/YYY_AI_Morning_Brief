from __future__ import annotations

from typing import Any


def map_sectors(text: str, watchlist: dict[str, Any]) -> list[str]:
    sectors = watchlist.get("sectors", {})
    matched: list[str] = []
    lowered = text.lower()
    if not isinstance(sectors, dict):
        return matched

    for config in sectors.values():
        if not isinstance(config, dict):
            continue
        name = str(config.get("name") or "").strip()
        keywords = config.get("keywords") or []
        if not name or not isinstance(keywords, list):
            continue
        for keyword in keywords:
            if str(keyword).lower() in lowered:
                matched.append(name)
                break
    return matched
