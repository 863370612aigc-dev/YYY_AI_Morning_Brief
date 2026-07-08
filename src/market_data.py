from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests


YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    )
}


def build_us_market_overview(config: dict[str, Any]) -> dict[str, Any]:
    session = requests.Session()
    session.headers.update(REQUEST_HEADERS)

    indices = enrich_entries(session, config.get("indices") or [])
    stocks = enrich_entries(session, config.get("stocks") or [])
    available = [item for item in indices + stocks if item.get("direction") != "unavailable"]
    unavailable = [item for item in indices + stocks if item.get("direction") == "unavailable"]
    data_available = bool(available)

    return {
        "data_available": data_available,
        "notice": build_notice(data_available, available, unavailable),
        "indices": indices,
        "stocks": stocks,
        "commentary": build_commentary(indices, stocks, data_available),
    }


def enrich_entries(session: requests.Session, entries: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        base = normalize_entry(entry)
        quote_data = fetch_quote(session, base["ticker"])
        normalized.append({**base, **quote_data})
    return normalized


def normalize_entry(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(entry.get("name") or ""),
        "short": str(entry.get("short") or entry.get("name") or ""),
        "ticker": str(entry.get("ticker") or ""),
        "sector": str(entry.get("sector") or ""),
    }


def fetch_quote(session: requests.Session, ticker: str) -> dict[str, Any]:
    if not ticker:
        return unavailable_quote()

    try:
        response = session.get(
            YAHOO_CHART_URL.format(symbol=quote(ticker, safe="")),
            params={"range": "5d", "interval": "1d"},
            timeout=12,
        )
        response.raise_for_status()
        payload = response.json()
        result = (payload.get("chart", {}).get("result") or [None])[0]
        if not isinstance(result, dict):
            return unavailable_quote()

        current, previous, as_of = extract_closes(result)
        if current is None or previous is None or previous == 0:
            return unavailable_quote()

        change = current - previous
        change_pct_value = change / previous * 100
        direction = classify_direction(change_pct_value)
        return {
            "last_close": format_price(current),
            "previous_close": format_price(previous),
            "change_pct": format_pct(change_pct_value),
            "change_value": round(change, 4),
            "status": build_status(direction, change_pct_value),
            "direction": direction,
            "status_color": status_color(direction),
            "as_of": as_of or "",
        }
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
        return unavailable_quote()


def extract_closes(result: dict[str, Any]) -> tuple[float | None, float | None, str]:
    timestamps = result.get("timestamp") or []
    quotes = result.get("indicators", {}).get("quote") or []
    close_values = quotes[0].get("close") if quotes and isinstance(quotes[0], dict) else []
    paired: list[tuple[int | None, float]] = []

    for timestamp, close in zip(timestamps, close_values):
        if isinstance(close, (int, float)) and close > 0:
            paired.append((timestamp if isinstance(timestamp, int) else None, float(close)))

    if len(paired) >= 2:
        previous_timestamp, previous = paired[-2]
        current_timestamp, current = paired[-1]
        as_of_timestamp = current_timestamp or previous_timestamp
        return current, previous, format_date(as_of_timestamp)

    meta = result.get("meta", {}) if isinstance(result.get("meta"), dict) else {}
    current = numeric_or_none(meta.get("regularMarketPrice"))
    previous = numeric_or_none(meta.get("previousClose"))
    as_of = format_date(meta.get("regularMarketTime"))
    return current, previous, as_of


def numeric_or_none(value: Any) -> float | None:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return None


def classify_direction(change_pct: float) -> str:
    if change_pct > 0.05:
        return "up"
    if change_pct < -0.05:
        return "down"
    return "flat"


def build_status(direction: str, change_pct: float) -> str:
    if direction == "up":
        return f"上涨 {format_pct(change_pct)}"
    if direction == "down":
        return f"下跌 {format_pct(change_pct)}"
    return f"持平 {format_pct(change_pct)}"


def unavailable_quote() -> dict[str, Any]:
    return {
        "last_close": "",
        "previous_close": "",
        "change_pct": "",
        "change_value": "",
        "status": "行情暂不可用",
        "direction": "unavailable",
        "status_color": "#64748b",
        "as_of": "",
    }


def format_pct(value: float) -> str:
    return f"{value:+.2f}%"


def format_price(value: float) -> str:
    return f"{value:,.2f}"


def format_date(timestamp: Any) -> str:
    if not isinstance(timestamp, int):
        return ""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()


def status_color(direction: str) -> str:
    if direction == "up":
        return "#d5382e"
    if direction == "down":
        return "#1d9d61"
    return "#5b6b84"


def build_notice(data_available: bool, available: list[dict[str, Any]], unavailable: list[dict[str, Any]]) -> str:
    if not data_available:
        return "本次公开行情接口暂未返回有效数据，请以交易所或行情软件为准。"
    suffix = f"；{len(unavailable)} 个标的暂未返回有效数据" if unavailable else ""
    return f"已获取 {len(available)} 个美股科技观察标的的最近交易日涨跌幅{suffix}，盘前请以交易所或行情软件为准。"


def build_commentary(indices: list[dict[str, Any]], stocks: list[dict[str, Any]], data_available: bool) -> str:
    if not data_available:
        return "美股科技股和半导体指数对国内AI芯片、服务器、CPO、PCB、液冷等方向存在情绪映射作用；当前行情接口不可用时，仅保留观察池供盘前核验。"

    index_text = "；".join(
        f"{item.get('short') or item['name']} {item['change_pct']}"
        for item in indices
        if item.get("change_pct")
    )
    available_stocks = [item for item in stocks if item.get("direction") != "unavailable"]
    up_count = sum(1 for item in available_stocks if item.get("direction") == "up")
    down_count = sum(1 for item in available_stocks if item.get("direction") == "down")
    flat_count = sum(1 for item in available_stocks if item.get("direction") == "flat")
    hardware_keywords = ("AI芯片", "CPO", "存储", "半导体", "服务器")
    hardware = [
        item
        for item in available_stocks
        if any(keyword in str(item.get("sector", "")) for keyword in hardware_keywords)
    ]
    hardware_up = sum(1 for item in hardware if item.get("direction") == "up")
    hardware_down = sum(1 for item in hardware if item.get("direction") == "down")
    market_parts = []
    if index_text:
        market_parts.append(f"指数侧：{index_text}")
    market_parts.append(f"观察池个股 {up_count} 涨、{down_count} 跌、{flat_count} 平")
    if hardware:
        market_parts.append(f"AI硬件映射标的 {hardware_up} 涨、{hardware_down} 跌")
    return "；".join(market_parts) + "。该模块用于盘前情绪映射，不替代实时行情和公司公告核验。"
