from __future__ import annotations

import time
from typing import Any

import requests

from .cn_market_data import to_tencent_code
from .utils import sanitize_error


KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    )
}


def fetch_daily_closes(tencent_code: str, days: int = 30) -> list[tuple[str, float]]:
    """腾讯前复权日K，返回 [(日期, 收盘价)]。"""
    try:
        response = requests.get(
            KLINE_URL,
            params={"param": f"{tencent_code},day,,,{days},qfq"},
            headers=REQUEST_HEADERS,
            timeout=10,
        )
        response.raise_for_status()
        payload = (response.json().get("data") or {}).get(tencent_code) or {}
        klines = payload.get("qfqday") or payload.get("day") or []
        closes: list[tuple[str, float]] = []
        for row in klines:
            if isinstance(row, list) and len(row) >= 3:
                try:
                    closes.append((str(row[0]), float(row[2])))
                except ValueError:
                    continue
        return closes
    except Exception as exc:
        print(f"kline failed {tencent_code}: {sanitize_error(exc)}")
        return []


def build_technical_signals(stocks: list[dict[str, Any]]) -> dict[str, Any]:
    """关注池技术信号：20日新高/新低、上穿/跌破20日线、连涨/连跌≥3日。"""
    groups: dict[str, list[dict[str, str]]] = {
        "new_high": [],
        "new_low": [],
        "cross_up": [],
        "cross_down": [],
        "streak_up": [],
        "streak_down": [],
    }
    as_of = ""
    checked = 0

    for stock in stocks:
        if not isinstance(stock, dict):
            continue
        tencent_code = to_tencent_code(str(stock.get("ticker") or ""))
        if not tencent_code:
            continue
        closes = fetch_daily_closes(tencent_code)
        time.sleep(0.2)
        if len(closes) < 22:
            continue
        checked += 1
        as_of = as_of or closes[-1][0]
        values = [close for _, close in closes]
        latest = values[-1]
        prev = values[-2]
        window = values[-20:]
        ma20 = sum(window) / 20
        ma20_prev = sum(values[-21:-1]) / 20
        entry = {"name": str(stock.get("name") or ""), "sector": str(stock.get("sector") or "")}

        if latest >= max(window):
            groups["new_high"].append(entry)
        elif latest <= min(window):
            groups["new_low"].append(entry)

        if prev < ma20_prev and latest > ma20:
            groups["cross_up"].append(entry)
        elif prev > ma20_prev and latest < ma20:
            groups["cross_down"].append(entry)

        streak = 0
        for earlier, later in zip(reversed(values[:-1]), reversed(values)):
            if later > earlier:
                if streak >= 0:
                    streak += 1
                else:
                    break
            elif later < earlier:
                if streak <= 0:
                    streak -= 1
                else:
                    break
            else:
                break
        if streak >= 3:
            groups["streak_up"].append({**entry, "note": f"连涨{streak}日"})
        elif streak <= -3:
            groups["streak_down"].append({**entry, "note": f"连跌{abs(streak)}日"})

    return {
        "data_available": checked > 0,
        "as_of": as_of,
        "checked": checked,
        **groups,
        "has_signals": any(groups.values()),
    }
