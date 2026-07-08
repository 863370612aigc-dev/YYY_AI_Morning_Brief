from __future__ import annotations

from typing import Any

import requests

from .utils import sanitize_error


TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q={codes}"
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://gu.qq.com/",
}

# 腾讯行情字段下标（以 ~ 分隔）
FIELD_NAME = 1
FIELD_CODE = 2
FIELD_PRICE = 3
FIELD_PREV_CLOSE = 4
FIELD_TIMESTAMP = 30
FIELD_CHANGE = 31
FIELD_CHANGE_PCT = 32


def to_tencent_code(ticker: str) -> str:
    """把 300308.SZ / 688256.SH 转成腾讯行情代码 sz300308 / sh688256。"""
    ticker = (ticker or "").strip().upper()
    if "." not in ticker:
        return ""
    code, market = ticker.split(".", 1)
    if market == "SZ":
        return f"sz{code}"
    if market == "SH":
        return f"sh{code}"
    return ""


def fetch_cn_quotes(tickers: list[str]) -> tuple[dict[str, dict[str, Any]], str]:
    """批量拉取A股行情，返回 {原始ticker: 行情} 和错误说明（成功时为空）。"""
    code_map = {}
    for ticker in tickers:
        tencent_code = to_tencent_code(ticker)
        if tencent_code:
            code_map[tencent_code] = ticker
    if not code_map:
        return {}, "没有可识别的A股代码。"

    quotes: dict[str, dict[str, Any]] = {}
    codes = list(code_map)
    try:
        for start in range(0, len(codes), 60):
            chunk = codes[start : start + 60]
            response = requests.get(
                TENCENT_QUOTE_URL.format(codes=",".join(chunk)),
                headers=REQUEST_HEADERS,
                timeout=12,
            )
            response.raise_for_status()
            response.encoding = "gbk"
            for line in response.text.split(";"):
                quote = parse_quote_line(line)
                if not quote:
                    continue
                original = code_map.get(quote["tencent_code"])
                if original:
                    quotes[original] = quote
    except requests.RequestException as exc:
        return quotes, f"A股行情接口异常：{sanitize_error(exc)}"
    if not quotes:
        return quotes, "A股行情接口未返回有效数据。"
    return quotes, ""


def parse_quote_line(line: str) -> dict[str, Any] | None:
    line = line.strip()
    if not line.startswith("v_") or "=" not in line:
        return None
    key, _, raw = line.partition("=")
    fields = raw.strip().strip('"').split("~")
    if len(fields) <= FIELD_CHANGE_PCT:
        return None
    try:
        price = float(fields[FIELD_PRICE])
        change_pct = float(fields[FIELD_CHANGE_PCT])
        change = float(fields[FIELD_CHANGE])
    except ValueError:
        return None
    if price <= 0:
        return None
    direction = "up" if change_pct > 0.005 else "down" if change_pct < -0.005 else "flat"
    return {
        "tencent_code": key.replace("v_", "").strip(),
        "name": fields[FIELD_NAME],
        "code": fields[FIELD_CODE],
        "price": price,
        "change": change,
        "change_pct": change_pct,
        "change_pct_text": f"{change_pct:+.2f}%",
        "direction": direction,
        "status_color": status_color(direction),
        "as_of": format_quote_date(fields[FIELD_TIMESTAMP]),
    }


def status_color(direction: str) -> str:
    if direction == "up":
        return "#d5382e"
    if direction == "down":
        return "#1d9d61"
    return "#5b6b84"


def format_quote_date(raw: str) -> str:
    raw = (raw or "").strip()
    if len(raw) >= 8 and raw[:8].isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
    return ""


def build_cn_leaders_overview(stock_config: dict[str, Any]) -> dict[str, Any]:
    """按板块整理A股龙头股上一交易日表现。"""
    sectors_config = stock_config.get("sectors", {})
    if not isinstance(sectors_config, dict):
        sectors_config = {}

    wanted: list[dict[str, str]] = []
    for sector_key, sector in sectors_config.items():
        if not isinstance(sector, dict):
            continue
        for stock in sector.get("cn_stocks") or []:
            if isinstance(stock, dict) and stock.get("ticker"):
                wanted.append(
                    {
                        "sector_key": str(sector_key),
                        "sector": str(sector.get("name") or sector_key),
                        "name": str(stock.get("name") or ""),
                        "ticker": str(stock.get("ticker") or ""),
                    }
                )

    quotes, error = fetch_cn_quotes([stock["ticker"] for stock in wanted])
    sectors: list[dict[str, Any]] = []
    as_of = ""
    current: dict[str, Any] | None = None
    for stock in wanted:
        if current is None or current["key"] != stock["sector_key"]:
            current = {"key": stock["sector_key"], "name": stock["sector"], "stocks": []}
            sectors.append(current)
        quote = quotes.get(stock["ticker"])
        if quote:
            as_of = as_of or quote["as_of"]
            current["stocks"].append(
                {
                    "name": stock["name"] or quote["name"],
                    "code": quote["code"],
                    "pct": quote["change_pct_text"],
                    "direction": quote["direction"],
                    "color": quote["status_color"],
                }
            )
        else:
            current["stocks"].append(
                {
                    "name": stock["name"],
                    "code": stock["ticker"].split(".", 1)[0],
                    "pct": "--",
                    "direction": "unavailable",
                    "color": "#8a97ab",
                }
            )

    available = [
        stock
        for sector in sectors
        for stock in sector["stocks"]
        if stock["direction"] != "unavailable"
    ]
    up_count = sum(1 for stock in available if stock["direction"] == "up")
    down_count = sum(1 for stock in available if stock["direction"] == "down")

    return {
        "data_available": bool(available),
        "as_of": as_of,
        "sectors": sectors,
        "up_count": up_count,
        "down_count": down_count,
        "flat_count": len(available) - up_count - down_count,
        "notice": error or f"数据为上一交易日（{as_of}）收盘表现，来自公开行情接口。",
    }


def build_china_ai50_dashboard(config: dict[str, Any], items: list[Any] | None = None) -> dict[str, Any]:
    """中国AI50风向标：整体读数、涨跌分布、领涨领跌、板块强弱。"""
    stocks_config = [stock for stock in (config.get("stocks") or []) if isinstance(stock, dict)]
    quotes, error = fetch_cn_quotes([str(stock.get("ticker") or "") for stock in stocks_config])

    enriched: list[dict[str, Any]] = []
    for stock in stocks_config:
        ticker = str(stock.get("ticker") or "")
        quote = quotes.get(ticker)
        if not quote:
            continue
        enriched.append(
            {
                "name": str(stock.get("name") or quote["name"]),
                "ticker": ticker,
                "sector": str(stock.get("sector") or ""),
                "change_pct": quote["change_pct"],
                "pct": quote["change_pct_text"],
                "direction": quote["direction"],
                "color": quote["status_color"],
                "as_of": quote["as_of"],
            }
        )

    if not enriched:
        return {
            "name": str(config.get("name") or "中国AI 50风向标"),
            "description": str(config.get("description") or ""),
            "data_available": False,
            "notice": error or "A股行情接口暂不可用，今日不输出风向标读数。",
            "stock_count": len(stocks_config),
        }

    avg_pct = sum(stock["change_pct"] for stock in enriched) / len(enriched)
    up_count = sum(1 for stock in enriched if stock["direction"] == "up")
    down_count = sum(1 for stock in enriched if stock["direction"] == "down")
    ranked = sorted(enriched, key=lambda stock: stock["change_pct"], reverse=True)

    sector_totals: dict[str, list[float]] = {}
    for stock in enriched:
        sector_totals.setdefault(stock["sector"] or "其他", []).append(stock["change_pct"])
    sector_strength = sorted(
        (
            {
                "name": sector,
                "avg_pct": sum(values) / len(values),
                "pct": f"{sum(values) / len(values):+.2f}%",
                "count": len(values),
                "color": status_color(
                    "up" if sum(values) / len(values) > 0.005 else "down" if sum(values) / len(values) < -0.005 else "flat"
                ),
            }
            for sector, values in sector_totals.items()
        ),
        key=lambda entry: entry["avg_pct"],
        reverse=True,
    )

    if avg_pct >= 1.5:
        mood, mood_note = "偏暖", "板块整体走强，情绪积极"
    elif avg_pct >= 0.3:
        mood, mood_note = "温和偏暖", "整体小幅走强"
    elif avg_pct > -0.3:
        mood, mood_note = "中性", "涨跌互现，观望情绪为主"
    elif avg_pct > -1.5:
        mood, mood_note = "温和偏冷", "整体小幅回调"
    else:
        mood, mood_note = "偏冷", "板块整体回调，注意控制节奏"

    return {
        "name": str(config.get("name") or "中国AI 50风向标"),
        "description": str(config.get("description") or ""),
        "data_available": True,
        "as_of": enriched[0]["as_of"],
        "avg_pct": avg_pct,
        "avg_pct_text": f"{avg_pct:+.2f}%",
        "avg_color": status_color("up" if avg_pct > 0.005 else "down" if avg_pct < -0.005 else "flat"),
        "mood": mood,
        "mood_note": mood_note,
        "stock_count": len(enriched),
        "up_count": up_count,
        "down_count": down_count,
        "flat_count": len(enriched) - up_count - down_count,
        "top_gainers": ranked[:3],
        "top_losers": ranked[-3:][::-1],
        "sector_strength": sector_strength,
        "notice": f"数据为上一交易日（{enriched[0]['as_of']}）收盘表现，仅反映板块情绪，不构成投资建议。",
    }
