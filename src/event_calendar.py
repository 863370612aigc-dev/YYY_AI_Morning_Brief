from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .capital_flow import DATACENTER, get_json_with_retry


REPORT_TYPE_NAMES = {"1": "一季报", "2": "中报", "3": "三季报", "4": "年报"}


def build_event_calendar(
    stocks: list[dict[str, Any]],
    today: str,
    days_ahead: int = 14,
) -> dict[str, Any]:
    """关注池未来两周事件：财报预约披露 + 限售解禁。"""
    code_names: dict[str, str] = {}
    for stock in stocks:
        if not isinstance(stock, dict):
            continue
        ticker = str(stock.get("ticker") or "")
        if "." in ticker:
            code_names[ticker.split(".", 1)[0]] = str(stock.get("name") or "")
    if not code_names:
        return {"earnings": [], "lifts": []}

    try:
        start = datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        return {"earnings": [], "lifts": []}
    end = start + timedelta(days=days_ahead)
    in_list = ",".join(f'"{code}"' for code in code_names)

    return {
        "earnings": fetch_earnings(in_list, code_names, start, end),
        "lifts": fetch_lifts(in_list, code_names, start, end),
    }


def fetch_earnings(
    in_list: str,
    code_names: dict[str, str],
    start: datetime,
    end: datetime,
) -> list[dict[str, str]]:
    payload = get_json_with_retry(
        DATACENTER,
        {
            "reportName": "RPT_PUBLIC_BS_APPOIN",
            "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_TYPE,REPORT_YEAR,"
            "FIRST_APPOINT_DATE,FIRST_CHANGE_DATE,SECOND_CHANGE_DATE,THIRD_CHANGE_DATE,ACTUAL_PUBLISH_DATE",
            "filter": f'(SECURITY_CODE in ({in_list}))(REPORT_YEAR="{start.year}")',
            "source": "WEB",
            "client": "WEB",
            "pageSize": "300",
            "pageNumber": "1",
        },
    )
    rows = (((payload or {}).get("result")) or {}).get("data") or []
    events: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("ACTUAL_PUBLISH_DATE"):
            continue
        raw_date = (
            row.get("THIRD_CHANGE_DATE")
            or row.get("SECOND_CHANGE_DATE")
            or row.get("FIRST_CHANGE_DATE")
            or row.get("FIRST_APPOINT_DATE")
        )
        date = parse_em_date(raw_date)
        if not date or not (start <= date <= end):
            continue
        code = str(row.get("SECURITY_CODE") or "")
        events.append(
            {
                "name": code_names.get(code) or str(row.get("SECURITY_NAME_ABBR") or ""),
                "code": code,
                "date": date.strftime("%m月%d日"),
                "sort_key": date.strftime("%Y-%m-%d"),
                "label": REPORT_TYPE_NAMES.get(str(row.get("REPORT_TYPE")), "定期报告") + "披露",
            }
        )
    events.sort(key=lambda event: event["sort_key"])
    return events[:8]


def fetch_lifts(
    in_list: str,
    code_names: dict[str, str],
    start: datetime,
    end: datetime,
) -> list[dict[str, str]]:
    payload = get_json_with_retry(
        DATACENTER,
        {
            "reportName": "RPT_LIFT_STAGE",
            "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,FREE_DATE,LIFT_MARKET_CAP,FREE_RATIO,FREE_SHARES_TYPE",
            "filter": (
                f"(SECURITY_CODE in ({in_list}))"
                f"(FREE_DATE>='{start.strftime('%Y-%m-%d')}')(FREE_DATE<='{end.strftime('%Y-%m-%d')}')"
            ),
            "source": "WEB",
            "client": "WEB",
            "pageSize": "100",
            "pageNumber": "1",
            "sortColumns": "FREE_DATE",
            "sortTypes": "1",
        },
    )
    rows = (((payload or {}).get("result")) or {}).get("data") or []
    events: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        date = parse_em_date(row.get("FREE_DATE"))
        if not date:
            continue
        code = str(row.get("SECURITY_CODE") or "")
        cap_wan = row.get("LIFT_MARKET_CAP")
        if isinstance(cap_wan, (int, float)):
            cap_text = f"{cap_wan / 10000:.1f}亿" if cap_wan >= 10000 else f"{cap_wan:,.0f}万"
        else:
            cap_text = "--"
        ratio = row.get("FREE_RATIO")
        ratio_text = f"，占比{ratio:.1f}%" if isinstance(ratio, (int, float)) and ratio >= 0.1 else ""
        events.append(
            {
                "name": code_names.get(code) or str(row.get("SECURITY_NAME_ABBR") or ""),
                "code": code,
                "date": date.strftime("%m月%d日"),
                "label": f"解禁{cap_text}{ratio_text}",
            }
        )
    return events[:8]


def parse_em_date(raw: Any) -> datetime | None:
    text = str(raw or "")[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
