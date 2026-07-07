from __future__ import annotations

from typing import Any


def build_us_market_overview(config: dict[str, Any]) -> dict[str, Any]:
    indices = normalize_entries(config.get("indices") or [])
    stocks = normalize_entries(config.get("stocks") or [])
    return {
        "data_available": False,
        "notice": "因数据源限制，当前未获取到完整美股行情，请以交易所或行情软件为准。",
        "indices": indices,
        "stocks": stocks,
        "commentary": "美股科技股和半导体指数对国内AI芯片、服务器、CPO、PCB、液冷等方向存在情绪映射作用；本阶段先保留观察池和接口，第二阶段接入行情数据。",
    }


def normalize_entries(entries: list[Any]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        normalized.append(
            {
                "name": str(entry.get("name") or ""),
                "ticker": str(entry.get("ticker") or ""),
                "sector": str(entry.get("sector") or ""),
                "change_pct": "",
                "status": "暂未接入行情",
            }
        )
    return normalized
