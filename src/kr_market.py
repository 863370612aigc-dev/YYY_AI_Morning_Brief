"""韩国股市行情：KOSPI/KOSDAQ 指数、市场宽度、涨跌幅前十、美元韩元。

数据源均为 Naver Finance 公开页面/接口（韩国散户和券商晨会通用口径）：
  - 指数实时快照：polling.finance.naver.com 的 index 接口
  - 涨跌家数（상한/상승/보합/하락/하한）：finance.naver.com/sise/sise_index.naver
  - 涨跌幅排行：finance.naver.com/sise/sise_rise|sise_fall.naver
汇率用 Yahoo（与美股模块同一套接口）。

任何单点失败都只降级该子模块，不影响邮件其余部分。
"""

from __future__ import annotations

import re
from typing import Any

import requests
from bs4 import BeautifulSoup

from .translator import translate_batch
from .utils import CONFIG_DIR, read_json, sanitize_error


def load_brand_names() -> dict[str, str]:
    """韩文公司名 -> 官网域名品牌名（由 scripts/build_kr_names.py 从 KRX 名录生成）。

    用途是给人工对照表没收录的中小盘股一个**确定性**的可读名字。
    机器翻译对纯韩语品牌名会直译成普通名词（기도산업→"祈祷业"、
    이노메트리→"计量学"），客户根本无法分辨对错、也搜不到；
    品牌名来自公司自己的官网域名，不会编造，因此排在机翻之前。
    """
    payload = read_json(CONFIG_DIR / "kr_company_names.json", {})
    names = payload.get("names") if isinstance(payload, dict) else None
    if not isinstance(names, dict):
        return {}
    return {str(key): str(value) for key, value in names.items() if key and value}


NAVER_INDEX_API = "https://polling.finance.naver.com/api/realtime/domestic/index/{code}"
NAVER_INDEX_PAGE = "https://finance.naver.com/sise/sise_index.naver?code={code}"
NAVER_RANK_URL = "https://finance.naver.com/sise/sise_{direction}.naver?sosok={sosok}"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://finance.naver.com/",
}

# Naver 涨跌幅排行表列位（无 thead，按固定下标取）
COL_RANK, COL_NAME, COL_PRICE, COL_CHANGE, COL_PCT, COL_VOLUME = 0, 1, 2, 3, 4, 5

SOSOK = {"KOSPI": "0", "KOSDAQ": "1"}
UP_COLOR, DOWN_COLOR, FLAT_COLOR = "#d5382e", "#1d9d61", "#5b6b84"


def to_number(raw: Any) -> float | None:
    """从 '1,482,000' / '+29.91%' / '상한가277' 里取出数值，取不到返回 None。"""
    text = str(raw or "")
    match = re.search(r"-?\d[\d,]*\.?\d*", text)
    if not match:
        return None
    try:
        return float(match.group().replace(",", ""))
    except ValueError:
        return None


def direction_of(pct: float | None) -> str:
    if pct is None:
        return "unavailable"
    if pct > 0.005:
        return "up"
    if pct < -0.005:
        return "down"
    return "flat"


def color_of(direction: str) -> str:
    return {"up": UP_COLOR, "down": DOWN_COLOR}.get(direction, FLAT_COLOR)


def format_krw(value: float | None) -> str:
    if value is None:
        return "--"
    return f"{value:,.0f}"


def format_eok(value_krw: float | None, unit: str = "韩元") -> str:
    """韩国通行口径：金额以“亿韩元”（억원）表示。

    unit 传空串可得到榜单里用的紧凑写法（单位在小节说明里统一交代），
    40 行榜单省下的字节直接决定邮件会不会被 Gmail 截断。
    """
    if not value_krw:
        return "--"
    eok = value_krw / 100_000_000
    if eok >= 10000:
        return f"{eok / 10000:.1f}万亿{unit}"
    if eok >= 100:
        return f"{eok:,.0f}亿{unit}"
    return f"{eok:.1f}亿{unit}"


def fetch_index(session: requests.Session, code: str) -> dict[str, Any]:
    """指数快照：收盘价、涨跌、振幅、成交额、市场状态。"""
    response = session.get(NAVER_INDEX_API.format(code=code), timeout=12)
    response.raise_for_status()
    datas = response.json().get("datas") or []
    if not datas:
        raise RuntimeError(f"{code} 指数接口未返回数据")
    data = datas[0]

    close = to_number(data.get("closePriceRaw"))
    pct = to_number(data.get("fluctuationsRatioRaw"))
    change = to_number(data.get("compareToPreviousClosePriceRaw"))
    # 接口只给绝对值，方向以涨跌幅为准
    if change is not None and pct is not None and pct < 0:
        change = -abs(change)
    direction = direction_of(pct)
    traded_at = str(data.get("localTradedAt") or "")

    return {
        "code": code,
        "close": format_krw(close),
        "close_value": close,
        "change": f"{change:+,.2f}" if change is not None else "--",
        "pct": f"{pct:+.2f}%" if pct is not None else "--",
        "pct_value": pct,
        "direction": direction,
        "color": color_of(direction),
        "open": format_krw(to_number(data.get("openPriceRaw"))),
        "high": format_krw(to_number(data.get("highPriceRaw"))),
        "low": format_krw(to_number(data.get("lowPriceRaw"))),
        "turnover": format_eok(to_number(data.get("accumulatedTradingValueRaw"))),
        "market_status": str(data.get("marketStatus") or ""),
        "traded_at": traded_at,
        "as_of": traded_at[:10],
        "as_of_time": traded_at[11:16],
    }


def fetch_breadth(session: requests.Session, code: str) -> dict[str, Any]:
    """涨跌家数：상한(涨停)/상승(上涨)/보합(平)/하락(下跌)/하한(跌停)。"""
    response = session.get(NAVER_INDEX_PAGE.format(code=code), timeout=12)
    response.raise_for_status()
    response.encoding = "euc-kr"
    soup = BeautifulSoup(response.text, "html.parser")

    blob = ""
    for cell in soup.find_all("td"):
        text = cell.get_text("", strip=True)
        if "상승종목수" in text and "하락종목수" in text:
            blob = text
            break
    if not blob:
        raise RuntimeError(f"{code} 涨跌家数未解析到")

    def grab(label: str) -> int:
        match = re.search(rf"{label}\s*([\d,]+)", blob)
        return int(match.group(1).replace(",", "")) if match else 0

    up, down = grab("상승종목수"), grab("하락종목수")
    total = up + down + grab("보합종목수")
    return {
        "limit_up": grab("상한종목수"),
        "up": up,
        "flat": grab("보합종목수"),
        "down": down,
        "limit_down": grab("하한종목수"),
        "total": total,
        "up_ratio": round(up / total * 100, 1) if total else 0.0,
    }


def fetch_movers(
    session: requests.Session,
    market: str,
    direction: str,
    names_map: dict[str, str],
    brand_map: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """抓取某市场的涨幅榜或跌幅榜（Naver 已按涨跌幅排序，取首页 50 条）。"""
    response = session.get(
        NAVER_RANK_URL.format(direction="rise" if direction == "up" else "fall", sosok=SOSOK[market]),
        timeout=15,
    )
    response.raise_for_status()
    response.encoding = "euc-kr"
    soup = BeautifulSoup(response.text, "html.parser")

    rows: list[dict[str, Any]] = []
    for tr in soup.select("table.type_2 tr"):
        link = tr.find("a", class_="tltle")
        cells = tr.find_all("td")
        if not link or len(cells) <= COL_VOLUME:
            continue
        texts = [cell.get_text(strip=True) for cell in cells]

        pct = to_number(texts[COL_PCT])
        price = to_number(texts[COL_PRICE])
        volume = to_number(texts[COL_VOLUME])
        if pct is None or price is None or price <= 0:
            continue

        # 取不到 6 位代码的行无法回查原股，公司名又可能是机翻，直接丢弃
        code_match = re.search(r"code=(\w{6})", link.get("href") or "")
        if not code_match:
            continue
        name_kr = link.get_text(strip=True)
        raw_change = texts[COL_CHANGE]
        turnover = price * volume if volume else 0.0

        rows.append(
            {
                "market": market,
                "rank": to_number(texts[COL_RANK]) or 0,
                "name_kr": name_kr,
                # 取名优先级：人工中文对照表 > KRX 官网品牌名 > 机翻(后续补) > 韩文原名
                "name": names_map.get(name_kr) or (brand_map or {}).get(name_kr) or name_kr,
                # name_source 决定小节说明怎么写，不能笼统说成"机器翻译"
                "name_source": (
                    "curated" if name_kr in names_map
                    else "brand" if name_kr in (brand_map or {})
                    else "raw"
                ),
                "translated": name_kr in names_map or name_kr in (brand_map or {}),
                "machine_translated": False,
                "code": code_match.group(1),
                "price": format_krw(price),
                "price_value": price,
                "change": raw_change,
                "pct": f"{pct:+.2f}%",
                "pct_value": pct,
                "direction": direction,
                "color": color_of(direction),
                "volume_value": volume or 0.0,
                "turnover_value": turnover,
                "turnover": format_eok(turnover, unit=""),
                # 상한가/하한가 = 触及涨跌停（韩股日内限幅 ±30%）
                "limit_hit": raw_change.startswith(("상한가", "하한가")),
            }
        )
    return rows


def is_preferred_share(name: str) -> bool:
    """优先股（우선주）与普通股是同一家公司，流动性低，占着榜单名额没有信息量。

    韩股优先股命名规则：普通股名后缀 우 / 우B / 우C（如 삼성전자우、삼성물산우B）。
    """
    return bool(re.search(r"우[A-Z]?$", name or ""))


def is_fund_product(name: str, prefixes: list[str], keywords: list[str]) -> bool:
    """ETF / ETN / 杠杆反向 / SPAC 不是个股，不应出现在涨跌幅榜里。"""
    upper = name.upper()
    if any(keyword.upper() in upper for keyword in keywords):
        return True
    # 品牌名只按词首匹配，避免误伤名字里恰好含这些字母的公司
    head = re.split(r"[\s\d]", upper, maxsplit=1)[0]
    return any(head == prefix.upper() or upper.startswith(prefix.upper() + " ") for prefix in prefixes)


def select_movers(rows: list[dict[str, Any]], movers_config: dict[str, Any]) -> list[dict[str, Any]]:
    """按成交额和股价过滤掉低价仙股与基金类产品，保证榜单对看盘有意义。"""
    top_n = int(movers_config.get("top_n") or 10)
    min_turnover = float(movers_config.get("min_turnover_krw") or 0)
    min_price = float(movers_config.get("min_price_krw") or 0)
    prefixes = [str(value) for value in movers_config.get("exclude_name_prefixes") or []]
    keywords = [str(value) for value in movers_config.get("exclude_name_keywords") or []]

    exclude_preferred = movers_config.get("exclude_preferred", True)
    stocks = [
        row
        for row in rows
        if not is_fund_product(row["name_kr"], prefixes, keywords)
        and not (exclude_preferred and is_preferred_share(row["name_kr"]))
    ]
    is_up = stocks[0]["direction"] == "up" if stocks else True

    qualified = [
        row
        for row in stocks
        if row["turnover_value"] >= min_turnover and row["price_value"] >= min_price
    ]
    selected = qualified[:top_n]

    if len(selected) < top_n and movers_config.get("relax_if_short", True):
        # 过滤太狠时按成交额补齐，避免出现空榜
        chosen = {id(row) for row in selected}
        backfill = sorted(
            (row for row in stocks if id(row) not in chosen),
            key=lambda row: row["turnover_value"],
            reverse=True,
        )
        selected = selected + backfill[: top_n - len(selected)]
        selected.sort(key=lambda row: row["pct_value"], reverse=is_up)

    for index, row in enumerate(selected, start=1):
        row["display_rank"] = index
    return selected


def translate_unmapped_names(markets: list[dict[str, Any]]) -> str:
    """人工对照表没收录的公司名，机器翻译成中文；翻不好的退回英文罗马音。

    客户读不懂韩文，所以榜单里不能留韩文原名。但纯韩语品牌名容易被当成普通名词
    直译（스피어→"矛"、마키나락스→"机械放松"），这种错名比韩文更糟——查都查不到。
    因此对这类结果改用 ko→en 的罗马音（Sphere、Machinalax），至少可读可搜。
    每行都带 6 位代码，任何情况下都能回查原股。
    """
    rows = [
        row
        for market in markets
        for key in ("gainers", "losers")
        for row in market.get(key) or []
        if not row["translated"]
    ]
    if not rows:
        return ""

    # 同一只股票可能同时出现在两个市场榜单里，按韩文名去重后再翻译
    unique_names = list({row["name_kr"] for row in rows})
    zh_results, warning = translate_batch(unique_names, source_lang="ko")
    # translate_batch 失败时返回空串（不会回吐韩文原名），所以这里拿到的一定是真译文
    zh_map = {name: text for name, text in zip(unique_names, zh_results) if text}

    # 只剩一个汉字的多半是把品牌名当普通名词直译（스피어→"矛"），改取英文罗马音
    suspect = [
        name
        for name in unique_names
        if name not in zh_map or len(zh_map[name].strip()) <= 1
    ]
    if suspect:
        en_results, _ = translate_batch(suspect, source_lang="ko", target_lang="en")
        for name, english in zip(suspect, en_results):
            if english:
                zh_map[name] = english

    for row in rows:
        candidate = (zh_map.get(row["name_kr"]) or "").strip()
        # 再兜一道：任何仍含谚文的结果都不算翻译成功
        if candidate and not has_hangul(candidate):
            row["name"] = candidate
            row["machine_translated"] = True
            row["name_source"] = "machine"
    return warning


def has_hangul(text: str) -> bool:
    return any("가" <= char <= "힣" for char in text)


def looks_stale(markets: list[dict[str, Any]]) -> bool:
    """开盘前若接口尚未刷新，榜单会全是 0%。此时宁可不展示，也不给出假榜单。"""
    pcts = [
        abs(row["pct_value"])
        for market in markets
        for key in ("gainers", "losers")
        for row in market.get(key) or []
    ]
    return bool(pcts) and max(pcts) < 1.0


def fetch_usdkrw(session: requests.Session, config: dict[str, Any]) -> dict[str, Any]:
    ticker = str(config.get("ticker") or "KRW=X")
    response = session.get(
        YAHOO_CHART_URL.format(symbol=ticker),
        params={"range": "5d", "interval": "1d"},
        timeout=12,
    )
    response.raise_for_status()
    result = (response.json().get("chart", {}).get("result") or [None])[0]
    if not isinstance(result, dict):
        raise RuntimeError("汇率接口未返回数据")

    closes = [
        value
        for value in (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
        if isinstance(value, (int, float)) and value > 0
    ]
    if len(closes) < 2:
        raise RuntimeError("汇率数据点不足")

    current, previous = closes[-1], closes[-2]
    pct = (current - previous) / previous * 100
    direction = direction_of(pct)
    return {
        "name": str(config.get("name") or "美元/韩元"),
        "rate": f"{current:,.1f}",
        "pct": f"{pct:+.2f}%",
        "direction": direction,
        # 韩元贬值（美元/韩元上行）通常对应外资流出压力，颜色语义与股票相反
        "color": DOWN_COLOR if direction == "up" else UP_COLOR if direction == "down" else FLAT_COLOR,
        "note": "韩元走弱，外资流入承压" if direction == "up" else "韩元走强，利于外资流入" if direction == "down" else "汇率基本持平",
    }


def build_kr_market_overview(config: dict[str, Any]) -> dict[str, Any]:
    """组装韩国股市模块。任何子模块失败都降级为提示文案，不抛异常。"""
    session = requests.Session()
    session.headers.update(REQUEST_HEADERS)

    names_map = {
        str(key): str(value)
        for key, value in (config.get("company_names") or {}).items()
        if key and value
    }
    movers_config = config.get("movers") or {}
    brand_map = load_brand_names()
    notes: list[str] = []

    indices: list[dict[str, Any]] = []
    breadth_by_market: dict[str, dict[str, Any]] = {}
    market_status = ""
    as_of = ""

    for entry in config.get("indices") or []:
        if not isinstance(entry, dict) or not entry.get("code"):
            continue
        code = str(entry["code"])
        try:
            snapshot = fetch_index(session, code)
            snapshot["name"] = str(entry.get("name") or code)
            snapshot["short"] = str(entry.get("short") or code)
            market_status = market_status or snapshot["market_status"]
            as_of = as_of or snapshot["as_of"]
            try:
                snapshot["breadth"] = fetch_breadth(session, code)
                breadth_by_market[code] = snapshot["breadth"]
            except Exception as exc:
                snapshot["breadth"] = {}
                notes.append(f"{code} 涨跌家数获取失败：{sanitize_error(exc)}")
            indices.append(snapshot)
        except Exception as exc:
            notes.append(f"{code} 指数获取失败：{sanitize_error(exc)}")

    markets: list[dict[str, Any]] = []
    for entry in config.get("indices") or []:
        if not isinstance(entry, dict) or str(entry.get("code")) not in SOSOK:
            continue
        code = str(entry["code"])
        block: dict[str, Any] = {"code": code, "short": str(entry.get("short") or code)}
        for direction, key in (("up", "gainers"), ("down", "losers")):
            try:
                block[key] = select_movers(
                    fetch_movers(session, code, direction, names_map, brand_map), movers_config
                )
            except Exception as exc:
                block[key] = []
                notes.append(f"{code} {'涨幅' if direction == 'up' else '跌幅'}榜获取失败：{sanitize_error(exc)}")
        block["breadth"] = breadth_by_market.get(code, {})
        if block["gainers"] or block["losers"]:
            markets.append(block)

    if looks_stale(markets):
        notes.append("涨跌幅榜数据疑似尚未刷新（全部标的涨跌幅接近 0），本次不展示榜单。")
        markets = []

    translate_warning = translate_unmapped_names(markets)
    if translate_warning:
        notes.append(translate_warning)

    try:
        fx = fetch_usdkrw(session, config.get("fx") or {})
    except Exception as exc:
        fx = {}
        notes.append(f"美元/韩元汇率获取失败：{sanitize_error(exc)}")

    data_available = bool(indices or markets)
    intraday = market_status.upper() == "OPEN"
    session_label = "盘中快照" if intraday else "收盘"

    return {
        "name": str(config.get("name") or "韩国股市"),
        "description": str(config.get("description") or ""),
        "data_available": data_available,
        "intraday": intraday,
        "session_label": session_label,
        "as_of": as_of,
        "indices": indices,
        "markets": markets,
        "fx": fx,
        "commentary": build_commentary(indices, markets, fx),
        "notice": build_notice(data_available, as_of, session_label, notes, movers_config, markets),
        "notes": notes,
    }


def build_commentary(
    indices: list[dict[str, Any]],
    markets: list[dict[str, Any]],
    fx: dict[str, Any],
) -> str:
    if not indices:
        return "韩国行情接口暂不可用，本次不输出韩股读数。"

    parts = [
        "；".join(
            f"{index['short']} {index['pct']}（{index['close']}）"
            for index in indices
            if index.get("pct") and index["pct"] != "--"
        )
    ]

    breadth_bits = [
        f"{index['short']} {index['breadth']['up']} 涨 / {index['breadth']['down']} 跌"
        + (f"，涨停 {index['breadth']['limit_up']} 家" if index["breadth"].get("limit_up") else "")
        for index in indices
        if index.get("breadth")
    ]
    if breadth_bits:
        parts.append("市场宽度：" + "；".join(breadth_bits))

    limit_total = sum(
        1 for market in markets for row in market.get("gainers") or [] if row.get("limit_hit")
    )
    if limit_total:
        parts.append(f"入选涨幅榜中 {limit_total} 只触及涨停（韩股日内限幅 ±30%）")

    if fx.get("rate"):
        parts.append(f"美元/韩元 {fx['rate']}（{fx['pct']}），{fx['note']}")

    return "；".join(part for part in parts if part) + "。韩股与A股在半导体、二次电池、面板等环节高度联动，可作为国内相关板块的情绪与景气前瞻。"


def build_notice(
    data_available: bool,
    as_of: str,
    session_label: str,
    notes: list[str],
    movers_config: dict[str, Any],
    markets: list[dict[str, Any]] | None = None,
) -> str:
    if not data_available:
        return "韩国行情接口本次未返回有效数据，请以韩国交易所或行情软件为准。"
    threshold = format_eok(float(movers_config.get("min_turnover_krw") or 0))
    all_rows = [
        row
        for market in markets or []
        for key in ("gainers", "losers")
        for row in market.get(key) or []
    ]
    machine = sum(1 for row in all_rows if row.get("name_source") == "machine")
    brand = sum(1 for row in all_rows if row.get("name_source") == "brand")
    # 翻译接口全挂时会退回韩文原名，这种情况必须如实说明，不能仍称"已翻译"
    untranslated = sum(1 for row in all_rows if has_hangul(str(row.get("name") or "")))
    text = (
        f"数据为韩国交易所 {as_of} {session_label}，来自公开行情接口；"
        f"涨跌幅榜已剔除 ETF/ETN 等基金类产品，以及成交额低于 {threshold} 的低流动性标的；"
        "金额单位为亿韩元。"
    )
    if brand:
        text += (
            f"其中 {brand} 只个股不在人工中文名对照表内，显示的是韩国交易所名录登记的"
            "官网品牌名（拉丁字母，非中文）。"
        )
    if machine:
        text += (
            f"另有 {machine} 只个股既无中文名也无品牌名，公司名为机器翻译"
            "（可能音译或直译失真）。"
        )
    if brand or machine:
        text += "以上均请以每行后面的 6 位韩股代码为准。"
    if untranslated:
        text += (
            f"另有 {untranslated} 只个股因翻译接口不可用仍显示韩文原名，"
            "请以 6 位韩股代码核对。"
        )
    if notes:
        text += f"（{len(notes)} 项子数据未取到）"
    return text
