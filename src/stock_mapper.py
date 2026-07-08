from __future__ import annotations

from typing import Any

from .utils import keyword_in_text


def map_item_to_stocks(text: str, stock_config: dict[str, Any]) -> list[dict[str, str]]:
    sectors = stock_config.get("sectors", {})
    if not isinstance(sectors, dict):
        return []

    lowered = text.lower()
    matched: list[dict[str, str]] = []
    seen: set[str] = set()
    for sector_key, sector_config in sectors.items():
        if not isinstance(sector_config, dict):
            continue
        sector_name = str(sector_config.get("name") or sector_key)
        for market_key in ("cn_stocks", "us_stocks"):
            stocks = sector_config.get(market_key) or []
            if not isinstance(stocks, list):
                continue
            market = "CN" if market_key == "cn_stocks" else "US"
            for stock in stocks:
                if not isinstance(stock, dict):
                    continue
                name = str(stock.get("name") or "").strip()
                ticker = str(stock.get("ticker") or "").strip()
                aliases = [name, ticker]
                extra_aliases = stock.get("aliases") or []
                if isinstance(extra_aliases, list):
                    aliases.extend(str(alias) for alias in extra_aliases)
                if ticker and "." in ticker:
                    aliases.append(ticker.split(".", 1)[0])
                if not any(alias and keyword_in_text(alias, lowered) for alias in aliases):
                    continue
                identity = f"{market}:{ticker or name}"
                if identity in seen:
                    continue
                seen.add(identity)
                matched.append(
                    {
                        "name": name,
                        "ticker": ticker,
                        "sector": sector_name,
                        "sector_key": str(sector_key),
                        "market": market,
                    }
                )
    return matched
