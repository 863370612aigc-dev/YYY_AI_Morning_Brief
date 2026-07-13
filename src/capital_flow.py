from __future__ import annotations

import time
from typing import Any

import requests

from .utils import sanitize_error


# 东方财富公开行情接口，push2 偶发 502，用 delay 域名做备份。
PUSH_HOSTS = ["https://push2.eastmoney.com", "https://push2delay.eastmoney.com"]
PUSH_HIS = "https://push2his.eastmoney.com"
DATACENTER = "https://datacenter-web.eastmoney.com/api/data/v1/get"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://data.eastmoney.com/",
}

UP_COLOR = "#d5382e"
DOWN_COLOR = "#1d9d61"
FLAT_COLOR = "#5b6b84"

# 客户12大板块 -> 东财行业/概念板块名称关键词（按优先级）
SECTOR_BOARD_KEYWORDS: dict[str, list[str]] = {
    "人形机器人": ["人形机器人", "机器人概念", "减速器"],
    "CPO/光模块": ["CPO", "光模块", "光通信"],
    "MLCC": ["MLCC", "被动元件", "电子元件"],
    "PCB": ["PCB"],
    "AI芯片": ["AI芯片", "国产芯片", "半导体"],
    "服务器": ["AI服务器", "服务器", "高性能计算"],
    "存储": ["存储芯片", "存储"],
    "先进封装": ["先进封装", "Chiplet", "封测"],
    "光纤光缆": ["光纤", "光通信"],
    "电子布/玻纤": ["玻纤", "玻璃玻纤", "覆铜板"],
    "液冷": ["液冷"],
    "算力/智算中心": ["算力", "东数西算", "数据中心"],
}


def em_get_json(path: str, params: dict[str, str], timeout: int = 12) -> dict[str, Any] | None:
    """限流时东财会返回 200 + data:null，这也算失败，继续轮换备用 host。"""
    last_error: Exception | str | None = None
    for host in PUSH_HOSTS:
        for attempt in range(2):
            try:
                response = requests.get(f"{host}{path}", params=params, headers=REQUEST_HEADERS, timeout=timeout)
                response.raise_for_status()
                payload = response.json()
                if payload.get("data"):
                    return payload
                last_error = f"{host} returned empty data (throttled?)"
            except Exception as exc:
                last_error = exc
            time.sleep(0.8 + attempt)
    print(f"EastMoney fetch failed {path}: {sanitize_error(last_error or '')}")
    return None


def get_json_with_retry(url: str, params: dict[str, str], retries: int = 3, timeout: int = 20) -> dict[str, Any] | None:
    """push2his/datacenter 偶发超时或限流返回空体，指数退避重试。"""
    last_error: Exception | str | None = None
    for attempt in range(retries):
        try:
            response = requests.get(url, params=params, headers=REQUEST_HEADERS, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            if payload.get("data") or payload.get("result"):
                return payload
            last_error = "empty payload (throttled?)"
        except Exception as exc:
            last_error = exc
        time.sleep(1.0 + attempt * 1.5)
    print(f"EastMoney fetch failed {url}: {sanitize_error(last_error or '')}")
    return None


def to_yi(value: Any) -> float | None:
    try:
        return float(value) / 1e8
    except (TypeError, ValueError):
        return None


def fmt_yi(value: float, signed: bool = True) -> str:
    sign = "+" if signed and value > 0 else ""
    return f"{sign}{value:,.1f}亿"


def fmt_turnover(value_yuan: float) -> str:
    if abs(value_yuan) >= 1e12:
        return f"{value_yuan / 1e12:.2f}万亿"
    return f"{value_yuan / 1e8:,.0f}亿"


def flow_color(value: float | None) -> str:
    if value is None:
        return FLAT_COLOR
    if value > 0:
        return UP_COLOR
    if value < 0:
        return DOWN_COLOR
    return FLAT_COLOR


def streak_from_series(values: list[float]) -> int:
    """从序列尾部数连续同向天数，正数=连续流入，负数=连续流出。"""
    if not values:
        return 0
    last = values[-1]
    if last == 0:
        return 0
    direction = 1 if last > 0 else -1
    count = 0
    for value in reversed(values):
        if (value > 0) == (direction > 0) and value != 0:
            count += 1
        else:
            break
    return count * direction


def fetch_market_flow_history(limit: int = 10) -> list[dict[str, Any]]:
    """沪深两市合并主力资金净流入历史（元），含上证收盘/涨跌幅。"""
    payload = get_json_with_retry(
        f"{PUSH_HIS}/api/qt/stock/fflow/daykline/get",
        {
            "lmt": str(limit),
            "klt": "101",
            "secid": "1.000001",
            "secid2": "0.399001",
            "fields1": "f1,f2,f3,f7",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63",
        },
    )
    klines = (((payload or {}).get("data")) or {}).get("klines") or []

    rows: list[dict[str, Any]] = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 7:
            continue
        try:
            main_net = float(parts[1])
        except ValueError:
            continue
        row: dict[str, Any] = {"date": parts[0], "main_net": main_net}
        try:
            row["sh_close"] = float(parts[11])
            row["sh_pct"] = float(parts[12])
        except (IndexError, ValueError):
            pass
        rows.append(row)
    return rows


def fetch_turnover_history(limit: int = 8) -> list[dict[str, Any]]:
    """沪深两市合计成交额历史（元）：上证指数 + 深证成指口径。"""
    merged: dict[str, float] = {}
    for secid in ("1.000001", "0.399001"):
        payload = get_json_with_retry(
            f"{PUSH_HIS}/api/qt/stock/kline/get",
            {
                "secid": secid,
                "klt": "101",
                "fqt": "1",
                "lmt": str(limit),
                "end": "20500101",
                "fields1": "f1,f2,f3",
                "fields2": "f51,f57",
            },
        )
        klines = (((payload or {}).get("data")) or {}).get("klines") or []
        for line in klines:
            date, _, amount = str(line).partition(",")
            try:
                merged[date] = merged.get(date, 0.0) + float(amount)
            except ValueError:
                continue
    return [{"date": date, "amount": merged[date]} for date in sorted(merged)]


def fetch_board_flows(board_type: str, max_pages: int = 8) -> list[dict[str, Any]]:
    """行业(t:2)/概念(t:3)板块资金流：今日/5日/10日主力净额 + 当日涨跌幅。

    接口单页上限 100 条（pz 传更大也会被截断），概念板块约 450 个，必须分页抓全，
    否则 AI 链概念不在当日流入前 100 时会整体丢失。
    """
    page_size = 100
    boards: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for page in range(1, max_pages + 1):
        payload = em_get_json(
            "/api/qt/clist/get",
            {
                "pn": str(page),
                "pz": str(page_size),
                "po": "1",
                "np": "1",
                "fltt": "2",
                "invt": "2",
                "fid": "f62",
                "fs": f"m:90+t:{board_type}+f:!50",
                "fields": "f12,f14,f3,f6,f62,f184,f164,f174",
            },
        )
        rows = ((payload or {}).get("data") or {}).get("diff") or []
        if not rows:
            if page == 1 and payload:
                print(f"board flows t:{board_type} returned empty diff (throttled?)")
            break
        new_count = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("f14") or "")
            main_net = to_yi(row.get("f62"))
            if not name or main_net is None or name in seen_names:
                continue
            seen_names.add(name)
            new_count += 1
            boards.append(
                {
                    "name": name,
                    "pct": row.get("f3") if isinstance(row.get("f3"), (int, float)) else None,
                    "amount": row.get("f6") if isinstance(row.get("f6"), (int, float)) else None,
                    "main_net": main_net,
                    "main_net_pct": row.get("f184") if isinstance(row.get("f184"), (int, float)) else None,
                    "d5": to_yi(row.get("f164")),
                    "d10": to_yi(row.get("f174")),
                }
            )
        if len(rows) < page_size or new_count == 0:
            break
        time.sleep(0.4)
    return boards


def fetch_sina_index_history(limit: int = 7) -> list[dict[str, Any]]:
    """新浪指数日K备用源：上证收盘价 + 沪深合计成交量（用于量能环比）。"""
    merged: dict[str, dict[str, float]] = {}
    for symbol in ("sh000001", "sz399001"):
        try:
            response = requests.get(
                "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
                params={"symbol": symbol, "scale": "240", "ma": "no", "datalen": str(limit)},
                headers=REQUEST_HEADERS,
                timeout=10,
            )
            response.raise_for_status()
            for row in response.json() or []:
                if not isinstance(row, dict):
                    continue
                date = str(row.get("day") or "")
                slot = merged.setdefault(date, {"volume": 0.0})
                try:
                    slot["volume"] += float(row.get("volume") or 0)
                except ValueError:
                    pass
                if symbol == "sh000001":
                    try:
                        slot["sh_close"] = float(row.get("close") or 0)
                    except ValueError:
                        pass
        except Exception as exc:
            print(f"sina kline failed {symbol}: {sanitize_error(exc)}")
    return [{"date": date, **values} for date, values in sorted(merged.items())]


def fetch_stock_flows(stocks: list[dict[str, str]]) -> list[dict[str, Any]]:
    """关注池个股：涨跌幅/量比/成交额/主力净流入/净占比。"""
    secid_map: dict[str, dict[str, str]] = {}
    for stock in stocks:
        ticker = str(stock.get("ticker") or "")
        if "." not in ticker:
            continue
        code, market = ticker.split(".", 1)
        prefix = "1" if market.upper() == "SH" else "0" if market.upper() == "SZ" else ""
        if prefix:
            secid_map[f"{prefix}.{code}"] = stock

    results: list[dict[str, Any]] = []
    secids = list(secid_map)
    for start in range(0, len(secids), 60):
        chunk = secids[start : start + 60]
        payload = em_get_json(
            "/api/qt/ulist.np/get",
            {
                "fltt": "2",
                "invt": "2",
                "np": "1",
                "secids": ",".join(chunk),
                "fields": "f12,f13,f14,f2,f3,f5,f6,f10,f62,f184",
            },
        )
        rows = ((payload or {}).get("data") or {}).get("diff") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            secid = f"{row.get('f13')}.{row.get('f12')}"
            base = secid_map.get(secid, {})
            main_net = to_yi(row.get("f62"))
            if main_net is None:
                continue
            results.append(
                {
                    "name": str(base.get("name") or row.get("f14") or ""),
                    "code": str(row.get("f12") or ""),
                    "sector": str(base.get("sector") or ""),
                    "pct": row.get("f3") if isinstance(row.get("f3"), (int, float)) else None,
                    "volume_ratio": row.get("f10") if isinstance(row.get("f10"), (int, float)) else None,
                    "amount": row.get("f6") if isinstance(row.get("f6"), (int, float)) else None,
                    "main_net": main_net,
                    "main_net_pct": row.get("f184") if isinstance(row.get("f184"), (int, float)) else None,
                }
            )
    return results


def fetch_margin_summary(limit: int = 6) -> list[dict[str, Any]]:
    """沪深两市融资余额/融资净买入历史（东财口径，T+1 披露）。"""
    payload = get_json_with_retry(
        DATACENTER,
        {
            "reportName": "RPTA_RZRQ_LSHJ",
            "columns": "ALL",
            "source": "WEB",
            "client": "WEB",
            "sortColumns": "dim_date",
            "sortTypes": "-1",
            "pageSize": str(limit),
            "pageNumber": "1",
        },
    )
    rows = (((payload or {}).get("result")) or {}).get("data") or []

    results: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        balance = row.get("RZYE")
        if not isinstance(balance, (int, float)):
            continue
        results.append(
            {
                "date": str(row.get("DIM_DATE") or "")[:10],
                "rzye": float(balance),
                "rzjme": float(row.get("RZJME")) if isinstance(row.get("RZJME"), (int, float)) else None,
            }
        )
    results.sort(key=lambda item: item["date"])
    return results


def fetch_dragon_tiger(trade_date: str) -> list[dict[str, Any]]:
    """指定交易日龙虎榜全部上榜记录。"""
    if not trade_date:
        return []
    payload = get_json_with_retry(
        DATACENTER,
        {
            "reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
            "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE,EXPLANATION,BILLBOARD_NET_AMT,BILLBOARD_BUY_AMT",
            "filter": f"(TRADE_DATE='{trade_date}')",
            "source": "WEB",
            "client": "WEB",
            "pageSize": "300",
            "pageNumber": "1",
            "sortColumns": "BILLBOARD_NET_AMT",
            "sortTypes": "-1",
        },
    )
    rows = (((payload or {}).get("result")) or {}).get("data") or []
    return [row for row in rows if isinstance(row, dict)]


def resonance_tag(pct: float | None, main_net: float | None, d5: float | None) -> tuple[str, str]:
    """量价资金关系判定：返回 (标签, 颜色)。"""
    if pct is None or main_net is None:
        return "数据不全", FLAT_COLOR
    if pct > 0 and main_net > 0:
        if d5 is not None and d5 > 0:
            return "量价资金共振·5日持续", UP_COLOR
        return "量价资金共振", UP_COLOR
    if pct > 0 and main_net < 0:
        return "涨但主力流出·警惕兑现", "#b45309"
    if pct < 0 and main_net > 0:
        return "回调中资金逆势承接", "#2b4a80"
    if pct < 0 and main_net < 0:
        return "资金撤离·弱势", DOWN_COLOR
    return "观望", FLAT_COLOR


def build_capital_flow_module(
    stock_config: dict[str, Any],
    ai50_config: dict[str, Any],
) -> dict[str, Any]:
    """聚合主力资金/量能/两融/板块/龙虎榜五个渠道，输出资金面透视。"""
    market_flow = fetch_market_flow_history()
    turnover = fetch_turnover_history()
    industry_boards = fetch_board_flows("2")
    concept_boards = fetch_board_flows("3")
    margin = fetch_margin_summary()

    # 关注池个股 = AI50 + 龙头股（去重）
    pool: dict[str, dict[str, str]] = {}
    for stock in ai50_config.get("stocks") or []:
        if isinstance(stock, dict) and stock.get("ticker"):
            pool[str(stock["ticker"])] = {
                "name": str(stock.get("name") or ""),
                "ticker": str(stock["ticker"]),
                "sector": str(stock.get("sector") or ""),
            }
    for sector in (stock_config.get("sectors") or {}).values():
        if not isinstance(sector, dict):
            continue
        for stock in sector.get("cn_stocks") or []:
            if isinstance(stock, dict) and stock.get("ticker"):
                pool.setdefault(
                    str(stock["ticker"]),
                    {
                        "name": str(stock.get("name") or ""),
                        "ticker": str(stock["ticker"]),
                        "sector": str(sector.get("name") or ""),
                    },
                )
    stock_flows = fetch_stock_flows(list(pool.values()))

    if not market_flow and not industry_boards and not stock_flows:
        return {
            "data_available": False,
            "notice": "资金面公开接口今日暂不可用，本节暂停输出，其余板块不受影响。",
        }

    sina_history = fetch_sina_index_history()

    # ---- 主力资金：历史接口失败时降级为“行业板块加总”口径 ----
    flow_fallback = False
    fallback_d5_sum: float | None = None
    if not market_flow and industry_boards:
        flow_fallback = True
        today_sum_yi = sum(board["main_net"] for board in industry_boards)
        fallback_d5_sum = sum(board["d5"] for board in industry_boards if board["d5"] is not None)
        fallback_date = sina_history[-1]["date"] if sina_history else ""
        market_flow = [{"date": fallback_date, "main_net": today_sum_yi * 1e8}]

    as_of = market_flow[-1]["date"] if market_flow else (turnover[-1]["date"] if turnover else "")
    dragon = fetch_dragon_tiger(as_of)

    # ---- 市场总量 ----
    main_net_series = [row["main_net"] for row in market_flow]
    latest_main_net = main_net_series[-1] if main_net_series else None
    streak = streak_from_series(main_net_series) if not flow_fallback else 0
    prev_main_net = main_net_series[-2] if len(main_net_series) >= 2 else None

    persistence_text = ""
    if latest_main_net is not None:
        direction = "净流入" if latest_main_net > 0 else "净流出"
        persistence_text = f"主力资金{direction} {fmt_yi(abs(latest_main_net) / 1e8, signed=False)}"
        if flow_fallback and fallback_d5_sum is not None:
            d5_direction = "净流入" if fallback_d5_sum > 0 else "净流出"
            persistence_text += f"，近5日累计{d5_direction} {fmt_yi(abs(fallback_d5_sum), signed=False)}"
        if abs(streak) >= 2:
            persistence_text = f"主力资金连续 {abs(streak)} 日{direction}，最新一日{fmt_yi(latest_main_net / 1e8)}"
        if prev_main_net is not None and latest_main_net * prev_main_net > 0:
            change = abs(latest_main_net) - abs(prev_main_net)
            persistence_text += "，较前一日" + ("扩大" if change > 0 else "收窄")

    # ---- 量能：历史接口失败时用板块成交额加总 + 新浪成交量环比 ----
    turnover_latest = turnover[-1]["amount"] if turnover else None
    turnover_prev = turnover[-2]["amount"] if len(turnover) >= 2 else None
    turnover_change_pct = None
    if turnover_latest and turnover_prev:
        turnover_change_pct = (turnover_latest - turnover_prev) / turnover_prev * 100
    turnover_avg5 = None
    if len(turnover) >= 6:
        window = [row["amount"] for row in turnover[-6:-1]]
        turnover_avg5 = sum(window) / len(window)

    if turnover_latest is None and industry_boards:
        board_amounts = [board["amount"] for board in industry_boards if board["amount"]]
        if board_amounts:
            turnover_latest = float(sum(board_amounts))
    if turnover_change_pct is None and len(sina_history) >= 2:
        volume_latest = sina_history[-1].get("volume")
        volume_prev = sina_history[-2].get("volume")
        if volume_latest and volume_prev:
            turnover_change_pct = (volume_latest - volume_prev) / volume_prev * 100
    if turnover_avg5 is None and len(sina_history) >= 6 and turnover_latest:
        volumes = [row.get("volume") for row in sina_history[-6:-1] if row.get("volume")]
        volume_latest = sina_history[-1].get("volume")
        if volumes and volume_latest:
            # 用量能相对5日均的比值近似判断高低
            turnover_avg5 = turnover_latest * (sum(volumes) / len(volumes)) / volume_latest

    sh_pct = market_flow[-1].get("sh_pct") if market_flow else None
    if sh_pct is None and len(sina_history) >= 2:
        close_latest = sina_history[-1].get("sh_close")
        close_prev = sina_history[-2].get("sh_close")
        if close_latest and close_prev:
            sh_pct = (close_latest - close_prev) / close_prev * 100

    margin_latest = margin[-1] if margin else None
    margin_prev = margin[-2] if len(margin) >= 2 else None
    margin_change = None
    if margin_latest and margin_prev:
        margin_change = margin_latest["rzye"] - margin_prev["rzye"]
    margin_streak = streak_from_series(
        [row["rzye"] - prev["rzye"] for prev, row in zip(margin, margin[1:])]
    ) if len(margin) >= 2 else 0

    # ---- 全市场板块主线 ----
    boards_ranked = sorted(industry_boards, key=lambda board: board["main_net"], reverse=True)
    top_inflows = [board for board in boards_ranked[:5] if board["main_net"] > 0]
    negative_boards = [board for board in boards_ranked if board["main_net"] < 0]
    top_outflows = sorted(negative_boards, key=lambda board: board["main_net"])[:5]

    # ---- 客户12板块资金地图 ----
    all_boards = concept_boards + industry_boards
    sector_map: list[dict[str, Any]] = []
    for sector_name, keywords in SECTOR_BOARD_KEYWORDS.items():
        matched = None
        for keyword in keywords:
            matched = next((board for board in all_boards if keyword in board["name"]), None)
            if matched:
                break
        if not matched:
            continue
        tag, tag_color = resonance_tag(matched["pct"], matched["main_net"], matched["d5"])
        sector_map.append(
            {
                "sector": sector_name,
                "board": matched["name"],
                "pct": matched["pct"],
                "pct_text": f"{matched['pct']:+.2f}%" if matched["pct"] is not None else "--",
                "pct_color": flow_color(matched["pct"]),
                "main_net": matched["main_net"],
                "main_net_text": fmt_yi(matched["main_net"]),
                "main_net_color": flow_color(matched["main_net"]),
                "d5": matched["d5"],
                "d5_text": fmt_yi(matched["d5"]) if matched["d5"] is not None else "--",
                "d5_color": flow_color(matched["d5"]),
                "tag": tag,
                "tag_color": tag_color,
            }
        )
    sector_map.sort(key=lambda row: row["main_net"], reverse=True)

    # ---- 关注池个股资金 TOP ----
    flows_ranked = sorted(stock_flows, key=lambda stock: stock["main_net"], reverse=True)
    stock_inflows = [decorate_stock_flow(stock) for stock in flows_ranked[:4] if stock["main_net"] > 0]
    stock_outflows = [decorate_stock_flow(stock) for stock in flows_ranked[::-1][:4] if stock["main_net"] < 0]

    # ---- 龙虎榜（仅关注池个股） ----
    pool_codes = {ticker.split(".", 1)[0] for ticker in pool}
    dragon_hits = []
    for row in dragon:
        code = str(row.get("SECURITY_CODE") or "")
        if code not in pool_codes:
            continue
        net = row.get("BILLBOARD_NET_AMT")
        net_value = float(net) / 1e8 if isinstance(net, (int, float)) else None
        dragon_hits.append(
            {
                "name": str(row.get("SECURITY_NAME_ABBR") or ""),
                "code": code,
                "net_text": fmt_yi(net_value) if net_value is not None else "--",
                "net_color": flow_color(net_value),
                "reason": str(row.get("EXPLANATION") or "")[:40],
            }
        )
    seen_codes: set[str] = set()
    dragon_hits = [hit for hit in dragon_hits if not (hit["code"] in seen_codes or seen_codes.add(hit["code"]))][:6]

    # ---- 近5日主力资金条形数据（降级口径下无逐日序列，不渲染） ----
    recent_flows = []
    recent = market_flow[-5:] if not flow_fallback and len(market_flow) >= 3 else []
    max_abs = max((abs(row["main_net"]) for row in recent), default=1.0) or 1.0
    for row in recent:
        value_yi = row["main_net"] / 1e8
        recent_flows.append(
            {
                "date": row["date"][5:],
                "value_text": fmt_yi(value_yi),
                "color": flow_color(row["main_net"]),
                "width": max(6, round(abs(row["main_net"]) / max_abs * 100)),
            }
        )

    summary = build_flow_summary(
        latest_main_net,
        streak,
        prev_main_net,
        sh_pct,
        turnover_latest,
        turnover_change_pct,
        turnover_avg5,
        margin_latest,
        margin_change,
        margin_streak,
        top_inflows,
        top_outflows,
        sector_map,
        stock_flows,
        dragon_hits,
    )

    return {
        "data_available": True,
        "as_of": as_of,
        "market": {
            "main_net_text": fmt_yi(latest_main_net / 1e8) if latest_main_net is not None else "--",
            "main_net_color": flow_color(latest_main_net),
            "persistence_text": persistence_text,
            "turnover_text": fmt_turnover(turnover_latest) if turnover_latest else "--",
            "turnover_note": build_turnover_note(turnover_change_pct, turnover_avg5, turnover_latest),
            "margin_text": fmt_turnover(margin_latest["rzye"]) if margin_latest else "--",
            "margin_note": build_margin_note(margin_latest, margin_change, margin_streak),
            "recent_flows": recent_flows,
        },
        "top_inflows": [decorate_board(board) for board in top_inflows],
        "top_outflows": [decorate_board(board) for board in top_outflows],
        "sector_map": sector_map,
        "stock_inflows": stock_inflows,
        "stock_outflows": stock_outflows,
        "dragon_hits": dragon_hits,
        "summary": summary,
        "notice": (
            f"数据截至 {as_of}（两融为 T+1 披露，日期以栏内标注为准）。主力/大单口径来自公开行情接口的大单统计，"
            + ("市场总量为行业板块加总口径；" if flow_fallback else "")
            + "存在拆单干扰，仅作盘前参考，不构成买卖依据。"
        ),
    }


def decorate_board(board: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": board["name"],
        "pct_text": f"{board['pct']:+.2f}%" if board["pct"] is not None else "--",
        "pct_color": flow_color(board["pct"]),
        "main_net_text": fmt_yi(board["main_net"]),
        "main_net_color": flow_color(board["main_net"]),
        "d5_text": fmt_yi(board["d5"]) if board["d5"] is not None else "--",
        "d5_same_direction": bool(
            board["d5"] is not None and board["main_net"] * board["d5"] > 0
        ),
    }


def decorate_stock_flow(stock: dict[str, Any]) -> dict[str, Any]:
    notes = []
    if isinstance(stock.get("volume_ratio"), (int, float)) and stock["volume_ratio"] >= 1.5:
        notes.append(f"量比{stock['volume_ratio']:.1f} 放量")
    if isinstance(stock.get("main_net_pct"), (int, float)) and abs(stock["main_net_pct"]) >= 8:
        notes.append(f"净占比{stock['main_net_pct']:+.1f}%")
    return {
        "name": stock["name"],
        "code": stock["code"],
        "sector": stock["sector"],
        "pct_text": f"{stock['pct']:+.2f}%" if stock["pct"] is not None else "--",
        "pct_color": flow_color(stock["pct"]),
        "main_net_text": fmt_yi(stock["main_net"]),
        "main_net_color": flow_color(stock["main_net"]),
        "note": "，".join(notes),
    }


def build_turnover_note(change_pct: float | None, avg5: float | None, latest: float | None) -> str:
    parts = []
    if change_pct is not None:
        parts.append(f"较前一日{'放量' if change_pct > 0 else '缩量'} {abs(change_pct):.1f}%")
    if avg5 and latest:
        parts.append("高于5日均值" if latest > avg5 else "低于5日均值")
    return "，".join(parts) or "量能数据待更新"


def build_margin_note(latest: dict[str, Any] | None, change: float | None, streak: int) -> str:
    if not latest:
        return "两融数据待更新"
    parts = [f"截至 {latest['date']}"]
    if change is not None:
        parts.append(f"单日{'+' if change > 0 else ''}{change / 1e8:,.0f}亿")
    if abs(streak) >= 2:
        parts.append(f"连续 {abs(streak)} 日{'增加' if streak > 0 else '减少'}")
    return "，".join(parts)


def build_flow_summary(
    latest_main_net: float | None,
    streak: int,
    prev_main_net: float | None,
    sh_pct: float | None,
    turnover_latest: float | None,
    turnover_change_pct: float | None,
    turnover_avg5: float | None,
    margin_latest: dict[str, Any] | None,
    margin_change: float | None,
    margin_streak: int,
    top_inflows: list[dict[str, Any]],
    top_outflows: list[dict[str, Any]],
    sector_map: list[dict[str, Any]],
    stock_flows: list[dict[str, Any]],
    dragon_hits: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """规则生成的资金面专业总结（五个维度）。"""
    summary: list[dict[str, str]] = []

    # 1. 量能与方向（价格趋势 × 成交量）
    if turnover_latest and latest_main_net is not None:
        volume_up = bool(turnover_change_pct and turnover_change_pct > 0)
        price_up = bool(sh_pct and sh_pct > 0)
        if volume_up and price_up:
            structure = "量增价涨，资金承接积极"
        elif volume_up and not price_up:
            structure = "量增价跌，抛压仍在释放，关注承接力度"
        elif not volume_up and price_up:
            structure = "量缩价涨，上行动能有限，谨慎追高"
        else:
            structure = "量缩价跌，杀跌动能趋弱，等待放量确认方向"
        direction = "净流入" if latest_main_net > 0 else "净流出"
        text = (
            f"两市成交 {fmt_turnover(turnover_latest)}"
            + (f"（较前日{'+' if turnover_change_pct > 0 else ''}{turnover_change_pct:.1f}%）" if turnover_change_pct is not None else "")
            + f"，主力全日{direction} {abs(latest_main_net) / 1e8:,.0f}亿"
        )
        if abs(streak) >= 2:
            text += f"，已连续 {abs(streak)} 日{direction}"
        text += f"；{structure}。"
        summary.append({"label": "量能与方向", "text": text})

    # 2. 杠杆资金（资金持续性）
    if margin_latest:
        text = f"融资余额 {fmt_turnover(margin_latest['rzye'])}（{margin_latest['date']}）"
        if margin_change is not None:
            text += f"，单日{'+' if margin_change > 0 else ''}{margin_change / 1e8:,.0f}亿"
        if abs(margin_streak) >= 2:
            mood = "杠杆资金持续加仓，风险偏好偏暖" if margin_streak > 0 else "杠杆资金连续离场，风险偏好收缩"
            text += f"，连续 {abs(margin_streak)} 日{'增加' if margin_streak > 0 else '减少'}；{mood}"
        text += "。"
        summary.append({"label": "杠杆资金", "text": text})

    # 3. 板块主线（板块联动）
    if top_inflows:
        inflow_names = "、".join(f"{board['name']}({fmt_yi(board['main_net'])})" for board in top_inflows[:3])
        outflow_names = "、".join(f"{board['name']}({fmt_yi(board['main_net'])})" for board in top_outflows[:3])
        text = f"增量资金集中于：{inflow_names}；流出集中于：{outflow_names}。"
        persistent = [board["name"] for board in top_inflows[:5] if board.get("d5") and board["d5"] > 0 and board["main_net"] > 0]
        if persistent:
            text += f"其中 {'、'.join(persistent[:3])} 今日与5日累计同向流入，主线持续性较好。"
        summary.append({"label": "板块主线", "text": text})

    # 4. 客户板块共振与背离（基本面联动交由正文消息面对照）
    if sector_map:
        resonant = [row for row in sector_map if "共振" in row["tag"]]
        warning = [row for row in sector_map if "警惕" in row["tag"]]
        absorb = [row for row in sector_map if "承接" in row["tag"]]
        holding = [
            row
            for row in sector_map
            if row.get("main_net") is not None and row["main_net"] < 0 and row.get("d5") and row["d5"] > 0
        ]
        parts = []
        if resonant:
            parts.append(f"量价资金共振：{'、'.join(row['sector'] for row in resonant[:4])}")
        if absorb:
            parts.append(f"回调中获资金承接：{'、'.join(row['sector'] for row in absorb[:3])}")
        if holding:
            parts.append(
                f"今日流出但5日累计仍为净流入（中线主线未破坏）：{'、'.join(row['sector'] for row in holding[:3])}"
            )
        if warning:
            parts.append(f"上涨但主力流出（警惕兑现）：{'、'.join(row['sector'] for row in warning[:3])}")
        if not parts and all(row.get("main_net") is not None and row["main_net"] < 0 for row in sector_map):
            parts.append("客户关注链条今日全线资金净流出，短线以防守观察为主，等待缩量企稳或资金回补信号")
        if parts:
            summary.append({"label": "关注链条信号", "text": "；".join(parts) + "。请与本邮件消息面板块对照，资金与催化同向的方向优先跟踪。"})

    # 5. 个股与席位（大资金痕迹）
    big_moves = [stock for stock in stock_flows if abs(stock["main_net"]) >= 5e8]
    if big_moves or dragon_hits:
        parts = []
        big_in = [stock for stock in sorted(big_moves, key=lambda s: s["main_net"], reverse=True) if stock["main_net"] > 0][:3]
        big_out = [stock for stock in sorted(big_moves, key=lambda s: s["main_net"]) if stock["main_net"] < 0][:3]
        if big_in:
            parts.append("大额净流入：" + "、".join(f"{stock['name']}({fmt_yi(stock['main_net'])})" for stock in big_in))
        if big_out:
            parts.append("大额净流出：" + "、".join(f"{stock['name']}({fmt_yi(stock['main_net'])})" for stock in big_out))
        if dragon_hits:
            parts.append("龙虎榜上榜：" + "、".join(f"{hit['name']}({hit['net_text']})" for hit in dragon_hits[:4]))
        summary.append({"label": "个股资金痕迹", "text": "；".join(parts) + "。"})

    return summary
