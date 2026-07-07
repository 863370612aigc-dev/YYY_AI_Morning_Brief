from __future__ import annotations

from typing import Any

from .normalizer import NewsItem


def build_china_ai50_module(config: dict[str, Any], items: list[NewsItem]) -> dict[str, Any]:
    stocks = config.get("stocks") or []
    if not isinstance(stocks, list):
        stocks = []
    stock_names = {str(stock.get("name") or "") for stock in stocks if isinstance(stock, dict)}
    related_items = []
    for item in items:
        for stock in item.matched_stocks:
            if stock.get("name") in stock_names:
                related_items.append(item)
                break
    sectors = sorted({stock.get("sector", "") for stock in stocks if isinstance(stock, dict) and stock.get("sector")})
    return {
        "name": str(config.get("name") or "中国AI 50风向标"),
        "description": str(config.get("description") or ""),
        "data_notice": str(
            config.get("data_notice")
            or "当前未接入A股实时行情数据源，中国AI 50仅展示相关新闻和产业链映射，涨跌幅数据暂不输出。"
        ),
        "stock_count": len(stocks),
        "related_news_count": len(related_items),
        "sectors": sectors[:12],
        "related_items": related_items[:5],
    }
