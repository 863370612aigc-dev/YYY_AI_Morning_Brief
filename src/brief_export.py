"""把当日报告导出成投研工作台能读的 brief.json。

工作台（YYY-Candle）是纯静态单文件，没有后端，只能读**同源**的东西 ——
所以融合方式就一条：这里把同一份数据多写一份到工作台仓库的 docs/brief.json，
与它的 index.html 同目录。同源意味着不涉及 CORS，也不需要代理或密钥。

字段契约见工作台仓库的 docs/brief.sample.json。要点：**所有字段都是可选的**，
工作台「有什么画什么」，缺一节就少一节。所以这边加字段不会撑坏那边，
那边改渲染也不会反过来要求这边同步 —— 两个项目可以各自演进。

这个模块只写文件，不碰 git。要让内容真的出现在线上，还需要把工作台仓库
提交并推送一次（Cloudflare Pages 会自动重新部署）——那是一次对外发布，
不该由每日邮件任务顺手替人做主，所以留给调用方显式执行。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# 邮件里的评级用中文词，直接透传给工作台，不在这里翻译成分数——
# 那属于展示口径，改了会让两边对不上账
_LEVEL_BY_RATING = {
    "强": "good",
    "偏强": "good",
    "中性": "",
    "偏弱": "warning",
    "弱": "warning",
}

# 技术信号 → 工作台的色带等级。只分「好/需要注意」两档，
# 再细的分级在邮件里，工作台这一页是导读不是全文
_TECH_GROUPS = [
    ("new_high", "20日新高", "good"),
    ("cross_up", "上穿20日线", "good"),
    ("streak_up", "连涨", "good"),
    ("new_low", "20日新低", "warning"),
    ("cross_down", "跌破20日线", "warning"),
    ("streak_down", "连跌", "warning"),
]


# 涨跌方向 → 工作台色带。只有「行情读数」这类本身就以涨跌为信息的条目才上色；
# 资讯类一律不给 level —— 一屏全是彩条等于没有重点，这条规矩沿用 _sections()
_LEVEL_BY_DIRECTION = {"up": "good", "down": "warning"}

# 各小节在工作台里的条数上限。邮件受体积预算约束（见 email_renderer.DISPLAY_TIERS），
# 网页没有这个约束，所以这里放得比邮件宽，只挡住「韩股涨跌幅榜 ×2市场 ×2方向」
# 那种四十行起步的情况 —— 那是榜单，不是导读。
_KR_MOVERS_PER_SIDE = 5
_NEWS_LIMITS = {"policy": 6, "domestic": 10, "overseas": 8}
_KR_NEWS_LIMIT = 6
_AI50_MOVERS_PER_SIDE = 3
_LEADERS_PER_SECTOR = 6
_FLOW_BOARDS_PER_SIDE = 4
_FLOW_STOCKS_PER_SIDE = 3
_FLOW_DRAGON_LIMIT = 4
_CATALYSTS_PER_BUCKET = 3


def _direction_level(direction: Any) -> str:
    return _LEVEL_BY_DIRECTION.get(str(direction or ""), "")


def _signed_level(text: Any) -> str:
    """`+18.4亿` / `-2.73%` → 色带。

    金额与涨跌幅在晨报那侧本来就是渲染好的文本（理由见 _sectors 的说明），
    符号位已经把方向写在第一个字符上，不必再解析回数字 —— 少一处口径，
    就少一处两边可能对不上的地方。
    """
    s = str(text or "").strip()
    if s.startswith("+"):
        return "good"
    if s.startswith("-"):
        return "warning"
    return ""


def _quote_text(row: dict[str, Any]) -> str:
    """`+2.30%（收 128.45）`。取不到行情时退回接口给的状态文案，不编造数字。"""
    pct = str(row.get("change_pct") or "").strip()
    close = str(row.get("last_close") or "").strip()
    if not pct:
        return str(row.get("status") or "行情暂不可用")
    return f"{pct}（收 {close}）" if close else pct


def _us_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """01 隔夜美股。指数在前，个股按涨跌幅从高到低——这是看盘时真正的扫描顺序。"""
    us = report.get("us_market") or {}
    if not isinstance(us, dict) or not us.get("data_available"):
        return None

    items: list[dict[str, Any]] = []
    for row in us.get("indices") or []:
        if isinstance(row, dict) and row.get("short"):
            items.append(
                {
                    "tag": str(row.get("short")),
                    "text": _quote_text(row),
                    "level": _direction_level(row.get("direction")),
                }
            )

    stocks = [row for row in (us.get("stocks") or []) if isinstance(row, dict) and row.get("short")]
    # change_value 是数字，缺失时按 0 垫底排到最后，不让 None 参与比较
    stocks.sort(key=lambda row: _as_float(row.get("change_value")), reverse=True)
    for row in stocks:
        sector = str(row.get("sector") or "").strip()
        items.append(
            {
                "tag": str(row.get("short")),
                "text": _quote_text(row) + (f" · {sector}" if sector else ""),
                "level": _direction_level(row.get("direction")),
            }
        )

    if not items:
        return None
    return {"id": "us", "title": "隔夜美股", "items": items}


def _kr_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """02 韩国股市：指数 + 汇率 + 涨跌幅榜。

    汇率不给色带：美元/韩元涨对韩股是利空，涨=绿、跌=红，与上面的指数正好相反，
    同一屏里两套配色只会让人读错。它的含义已经写在接口给的 note 里，用文字说。
    """
    kr = report.get("kr_market") or {}
    if not isinstance(kr, dict) or not kr.get("data_available"):
        return None

    session_label = str(kr.get("session_label") or "").strip()
    items: list[dict[str, Any]] = []

    for row in kr.get("indices") or []:
        if not isinstance(row, dict) or not row.get("short"):
            continue
        text = f"{row.get('pct') or '--'}（{session_label or '收盘'} {row.get('close') or '--'}）"
        breadth = row.get("breadth") or {}
        if breadth.get("up") is not None and breadth.get("down") is not None:
            text += f" · 涨 {breadth['up']} / 跌 {breadth['down']}"
        items.append(
            {
                "tag": str(row.get("short")),
                "text": text,
                "level": _direction_level(row.get("direction")),
            }
        )

    fx = kr.get("fx") or {}
    if isinstance(fx, dict) and fx.get("rate"):
        note = str(fx.get("note") or "").strip()
        items.append(
            {
                "tag": str(fx.get("name") or "美元/韩元"),
                "text": f"{fx['rate']}（{fx.get('pct') or '--'}）" + (f" · {note}" if note else ""),
                "level": "",
            }
        )

    for market in kr.get("markets") or []:
        if not isinstance(market, dict):
            continue
        short = str(market.get("short") or market.get("code") or "")
        for key, label in (("gainers", "涨幅"), ("losers", "跌幅")):
            for row in (market.get(key) or [])[:_KR_MOVERS_PER_SIDE]:
                if not isinstance(row, dict) or not row.get("name"):
                    continue
                limit = " · 涨跌停" if row.get("limit_hit") else ""
                items.append(
                    {
                        "tag": f"{short}{label}",
                        "text": f"{row['name']} {row.get('pct') or '--'}（{row.get('price') or '--'}）{limit}",
                        "level": _direction_level(row.get("direction")),
                    }
                )

    if not items:
        return None
    return {"id": "kr", "title": "韩国股市", "items": items}


def _event_links(story: dict[str, Any]) -> dict[str, Any]:
    """url 是主报道。跨来源事件附上其余原文，同一行即可切换来源。"""
    if not story.get("related_sources"):
        return {}
    return {"source": story.get("source", ""), "related_sources": story["related_sources"]}


def _news_items(rows: list[Any], limit: int, tag_key: str = "source") -> list[dict[str, Any]]:
    """资讯条目。一律不给 level —— 新闻本身没有涨跌方向，上色是编出来的语义。"""
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        out.append(
            {
                "tag": str(row.get(tag_key) or "").strip(),
                "text": title,
                "url": str(row.get("url") or "").strip(),
                "level": "",
                **_event_links(row),
            }
        )
        if len(out) >= limit:
            break
    return out


def _kr_news_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """韩国市场要闻。标题可能是机翻，翻译没成功时不能标「已译为中文」——
    这条纪律在邮件侧踩过坑（见 9de0827），这里跟着同一个字段走。"""
    kr_news = report.get("kr_news") or {}
    if not isinstance(kr_news, dict) or not kr_news.get("data_available"):
        return None
    items = _news_items(kr_news.get("items") or [], _KR_NEWS_LIMIT)
    if not items:
        return None
    title = "韩国市场要闻"
    if kr_news.get("all_translated"):
        title += "（已译为中文）"
    elif kr_news.get("any_translated"):
        title += "（部分已译为中文）"
    return {"id": "krnews", "title": title, "items": items}


def _news_sections(report: dict[str, Any]) -> list[dict[str, Any]]:
    """06 政策风向 / 07 国内产业要闻 / 08 海外AI要闻。

    工作台此前只拿到了来源名单（sources），一条标题都没有 —— 客户说的
    「没有新闻板块的信息」就是这里。
    """
    grouped = report.get("sections") or {}
    if not isinstance(grouped, dict):
        return []
    out: list[dict[str, Any]] = []
    for key, title in (("policy", "政策风向"), ("domestic", "国内产业要闻"), ("overseas", "海外AI要闻")):
        items = _news_items(grouped.get(key) or [], _NEWS_LIMITS[key])
        if items:
            out.append({"id": key, "title": title, "items": items})
    return out


def _ai50_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """03 中国AI50风向标：整体读数 + 涨跌家数 + 领涨领跌。

    板块强弱（sector_strength）故意不进这一节 —— 它已经通过 sector_matrix
    喂给了工作台的「板块作战地图」表格，那里还多了资金与消息两列。
    同一份数据在一页里出现两次，读的人会以为是两个口径。
    """
    ai50 = report.get("china_ai50") or {}
    if not isinstance(ai50, dict) or not ai50.get("data_available"):
        return None

    items: list[dict[str, Any]] = []
    avg = str(ai50.get("avg_pct_text") or "").strip()
    if avg:
        mood = str(ai50.get("mood") or "").strip()
        note = str(ai50.get("mood_note") or "").strip()
        items.append(
            {
                "tag": f"{ai50.get('stock_count') or 50}只均值",
                "text": avg + (f" · {mood}" if mood else "") + (f"（{note}）" if note else ""),
                "level": _signed_level(avg),
            }
        )

    up, down, flat = ai50.get("up_count"), ai50.get("down_count"), ai50.get("flat_count")
    if up is not None and down is not None:
        # 涨跌家数本身不指向单一方向（"30 涨 / 20 跌" 既不是好也不是坏），不给色带
        items.append({"tag": "涨跌家数", "text": f"{up} 涨 / {down} 跌 / {flat or 0} 平", "level": ""})

    for key, label in (("top_gainers", "领涨"), ("top_losers", "领跌")):
        for row in (ai50.get(key) or [])[:_AI50_MOVERS_PER_SIDE]:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            sector = str(row.get("sector") or "").strip()
            items.append(
                {
                    "tag": label,
                    "text": f"{row['name']} {row.get('pct') or '--'}" + (f" · {sector}" if sector else ""),
                    "level": _direction_level(row.get("direction")),
                }
            )

    if not items:
        return None
    return {"id": "ai50", "title": str(ai50.get("name") or "中国AI50风向标"), "items": items}


def _leaders_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """04 A股龙头股温度计：每个板块一行，行内是这个板块的龙头股当日涨跌。

    一股一行会铺出四五十条 —— 那是榜单不是导读（同 _KR_MOVERS_PER_SIDE 的取舍）。
    取不到行情的票不写进正文：一行「国电电力 --、华能国际 --」没有任何信息量。
    但也不能装作没有过，所以在行尾注明有几只暂无行情。
    """
    leaders = report.get("cn_leaders") or {}
    if not isinstance(leaders, dict) or not leaders.get("data_available"):
        return None

    items: list[dict[str, Any]] = []
    up, down, flat = leaders.get("up_count"), leaders.get("down_count"), leaders.get("flat_count")
    if up is not None and down is not None:
        items.append({"tag": "整体", "text": f"{up} 涨 / {down} 跌 / {flat or 0} 平", "level": ""})

    for sector in leaders.get("sectors") or []:
        if not isinstance(sector, dict):
            continue
        stocks = [row for row in (sector.get("stocks") or []) if isinstance(row, dict) and row.get("name")]
        live = [row for row in stocks if row.get("direction") != "unavailable"]
        if not live:
            continue
        shown = live[:_LEADERS_PER_SECTOR]
        text = "、".join(f"{row['name']} {row.get('pct') or '--'}" for row in shown)
        missing = len(stocks) - len(live)
        if missing:
            text += f"（另 {missing} 只暂无行情）"
        # 板块内涨跌互现时不给色带 —— 一行里既有涨的又有跌的，上色只能上错一半
        rising = sum(1 for row in live if row.get("direction") == "up")
        falling = sum(1 for row in live if row.get("direction") == "down")
        level = "good" if rising and not falling else "warning" if falling and not rising else ""
        items.append({"tag": str(sector.get("name") or ""), "text": text, "level": level})

    if not items:
        return None
    return {"id": "leaders", "title": "A股龙头股温度计", "items": items}


def _flow_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """05 大资金流向透视：市场总量 → 板块主线 → 关注池个股 → 龙虎榜 → 综合研判。

    顺序跟邮件一致（先事实后结论），这一节的条数也因此是全篇最多的 ——
    它在邮件里本来就是最长的一节，砍成三行就不是「补上这一节」而是换了个东西。
    """
    flow = report.get("capital_flow") or {}
    if not isinstance(flow, dict) or not flow.get("data_available"):
        return None

    items: list[dict[str, Any]] = []
    market = flow.get("market") or {}
    if isinstance(market, dict):
        # 主力资金这一行单独处理：persistence_text 已经把金额连同「连续几日 /
        # 较前一日扩大」一起说完了，再把 main_net_text 拼在前面就是同一个数字
        # 念两遍。邮件里这两者分处大数字与小字注解两个位置，看不出重复，
        # 挤成一行就看得出来了。色带仍取金额的符号 —— 结论句里没有符号位。
        main_net = str(market.get("main_net_text") or "").strip()
        persistence = str(market.get("persistence_text") or "").strip()
        # 标签已经写着「主力资金」，句首再来一遍是废话
        persistence = persistence.removeprefix("主力资金")
        if main_net and main_net != "--":
            items.append(
                {"tag": "主力资金", "text": persistence or main_net, "level": _signed_level(main_net)}
            )

        for key, note_key, label in (
            ("turnover_text", "turnover_note", "两市成交"),
            ("margin_text", "margin_note", "融资余额"),
        ):
            value = str(market.get(key) or "").strip()
            if not value or value == "--":
                continue
            note = str(market.get(note_key) or "").strip()
            items.append(
                {
                    "tag": label,
                    "text": value + (f" · {note}" if note else ""),
                    # 成交额与融资余额是余额口径，没有正负号，_signed_level 自然给空
                    "level": _signed_level(value),
                }
            )

    for key, label in (("top_inflows", "板块流入"), ("top_outflows", "板块流出")):
        for row in (flow.get(key) or [])[:_FLOW_BOARDS_PER_SIDE]:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            net = str(row.get("main_net_text") or "--")
            items.append(
                {
                    "tag": label,
                    "text": f"{row['name']} {net}（{row.get('pct_text') or '--'}）",
                    "level": _signed_level(net),
                }
            )

    for key, label in (("stock_inflows", "个股流入"), ("stock_outflows", "个股流出")):
        for row in (flow.get(key) or [])[:_FLOW_STOCKS_PER_SIDE]:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            net = str(row.get("main_net_text") or "--")
            note = str(row.get("note") or "").strip()
            items.append(
                {
                    "tag": label,
                    "text": f"{row['name']} {net}（{row.get('pct_text') or '--'}）" + (f" · {note}" if note else ""),
                    "level": _signed_level(net),
                }
            )

    for row in (flow.get("dragon_hits") or [])[:_FLOW_DRAGON_LIMIT]:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        net = str(row.get("net_text") or "--")
        reason = str(row.get("reason") or "").strip()
        items.append(
            {
                "tag": "龙虎榜",
                "text": f"{row['name']} {net}" + (f" · {reason}" if reason else ""),
                "level": _signed_level(net),
            }
        )

    for row in flow.get("summary") or []:
        if not isinstance(row, dict) or not row.get("text"):
            continue
        # 研判是成段的结论，本身就把方向写在句子里了，再上色是重复表态
        items.append({"tag": str(row.get("label") or "研判"), "text": str(row["text"]), "level": ""})

    if not items:
        return None
    return {"id": "flow", "title": "大资金流向透视", "items": items}


def _catalyst_section(report: dict[str, Any]) -> dict[str, Any] | None:
    """同一催化事件占一行，旧报告仅有标题时照常显示。"""
    buckets = report.get("catalyst_entries", report.get("catalysts")) or {}
    if not isinstance(buckets, dict):
        return None

    items: list[dict[str, Any]] = []
    for key, values in buckets.items():
        label = str(key or "").strip()
        for story in (values or [])[:_CATALYSTS_PER_BUCKET]:
            row = story if isinstance(story, dict) else {"title": story}
            text = str(row.get("title") or "").strip()
            if not text:
                continue
            # 「风险催化」跟盘前导读里的风险条目同一个规矩：只有风险给警示色带
            items.append({"tag": label, "text": text, "level": "warning" if "风险" in label else "",
                          "url": row.get("url", ""), **_event_links(row)})

    if not items:
        return None
    return {"id": "catalysts", "title": "今日催化剂图谱", "items": items}


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def workbench_code(ticker: str) -> str:
    """`300308.SZ` → `sz300308`。工作台按前缀区分市场，认不出来的返回空串。

    港股在工作台里是 `hk00700`，但本项目的关注池目前只有 A 股与美股，
    美股工作台还不支持 —— 所以这里只转 A 股，其余一律不给代码，
    让工作台把它当成「只有名字的一条提示」照常显示。
    """
    raw = str(ticker or "").strip().upper()
    if "." not in raw:
        return ""
    code, _, market = raw.partition(".")
    if not code.isdigit() or len(code) != 6:
        return ""
    if market == "SH":
        return "sh" + code
    if market == "SZ":
        return "sz" + code
    if market == "BJ":
        return "bj" + code
    return ""


def _name_to_code(*configs: dict[str, Any]) -> dict[str, str]:
    """从各份配置里收集 名称 → 工作台代码。技术信号只带名字，得靠这张表补代码。"""
    table: dict[str, str] = {}

    def take(entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        name = str(entry.get("name") or "").strip()
        code = workbench_code(entry.get("ticker", ""))
        if name and code:
            table.setdefault(name, code)

    for config in configs:
        if not isinstance(config, dict):
            continue
        for entry in config.get("stocks") or []:
            take(entry)
        for sector in (config.get("sectors") or {}).values():
            if not isinstance(sector, dict):
                continue
            for key in ("cn_stocks", "us_stocks"):
                for entry in sector.get(key) or []:
                    take(entry)
    return table


def _sections(report: dict[str, Any]) -> list[dict[str, Any]]:
    """按邮件的阅读顺序铺开，编号与 templates/daily_email.html 一一对应：

        盘前导读 → 01 美股 → 02 韩国（含韩国要闻）→ 03 中国AI50 → 04 A股龙头
        → 05 大资金流向 → 06/07/08 各类要闻 → 10 催化剂图谱 → 风险提示

    2026-08-27 之前这里只导出了导读与风险提示两节，邮件正文的十个小节一节都没进
    JSON —— 客户因此说工作台「没有邮件里那种美股和韩国的数据，也没有新闻」。
    韩国模块（kr_market / kr_news）更是 08-24 才加的，比这个导出模块晚了十一天，
    从诞生起就没被这里看见过。同一天补齐美股 / 韩国 / 三类要闻之后，客户又点出
    03 / 04 / 05 / 10 四节仍然只在邮件里 —— 那次只补了被点名的那几节，剩下的
    没跟着走完，于是复查了一遍：这四节现在也在这里了。

    09 龙头股新闻雷达（report["stock_radar"]）仍未导出：工作台已经有一个
    「晨报点名的标的」区块（payload 的 stocks，来自技术信号雷达），两者都是
    按个股聚合，并排放会变成两张互相打架的个股清单。要接的话得先决定它们
    合并还是并列，那是渲染侧的事，不该由导出层擅自定。

    仍然沿用通用的 sections 契约（每节就是一串 tag/text/url/level），因此工作台
    不用改一行渲染代码就能显示这些新内容 —— 两侧可以各自发布，不必同步上线。
    """
    sections: list[dict[str, Any]] = []

    briefing = [row for row in (report.get("briefing") or []) if isinstance(row, dict)]
    if "lead_stories" in report:
        guide = []
        for story in report["lead_stories"]:
            published = story["published_at"]
            when = f"{published} 北京时间" if published else "发布时间未核实"
            text = story["title"]
            if story["summary"]:
                text += " — " + story["summary"]
            if story.get("check"):
                text += "　读原文时可核对 · " + story["check"]
            guide.append({"tag": f"{story['source']} · {when}", "text": text, "url": story["url"], "level": "",
                          **_event_links(story)})
        sections.append({
            "id": "briefing", "title": "盘前要闻",
            "items": guide or [{"tag": "", "text": "本期暂无可列入导读的原文。", "level": ""}],
        })
    elif briefing:
        sections.append(
            {
                "id": "briefing",
                "title": "盘前导读",
                "items": [
                    {
                        "tag": str(row.get("label") or ""),
                        "text": str(row.get("text") or ""),
                        # 「风险」类条目给个警示色带，其余保持中性 ——
                        # 一屏全是彩条等于没有重点
                        "level": "warning" if "风险" in str(row.get("label") or "") else "",
                    }
                    for row in briefing
                    if row.get("text")
                ],
            }
        )

    for builder in (_us_section, _kr_section, _kr_news_section,
                    _ai50_section, _leaders_section, _flow_section):
        section = builder(report)
        if section:
            sections.append(section)
    sections.extend(_news_sections(report))
    catalysts = _catalyst_section(report)
    if catalysts:
        sections.append(catalysts)

    risks = [str(tip) for tip in (report.get("risk_tips") or []) if str(tip).strip()]
    if risks:
        sections.append(
            {
                "id": "risks",
                "title": "风险提示",
                "items": [{"tag": "风险", "text": tip, "level": "warning"} for tip in risks],
            }
        )
    return sections


def _sectors(report: dict[str, Any]) -> list[dict[str, Any]]:
    """板块作战地图。工作台要的是数字，这里给的却是渲染好的文本（"+3.21%"、
    "18.4亿"）——因为邮件那侧的口径与配色都建在这些文本上，重新解析回数字
    只会多出一处可能对不上的地方。工作台的 chg/flow 允许非数字，会自动留空。"""
    rows = []
    for row in report.get("sector_matrix") or []:
        if not isinstance(row, dict):
            continue
        rating = str(row.get("rating") or "")
        rows.append(
            {
                "name": str(row.get("name") or ""),
                "rating": rating,
                "chgText": str(row.get("pct_text") or ""),
                "flowText": str(row.get("flow_text") or ""),
                "level": _LEVEL_BY_RATING.get(rating, ""),
            }
        )
    return rows


def _stocks(report: dict[str, Any], code_table: dict[str, str]) -> list[dict[str, Any]]:
    """技术信号雷达点到的个股。带上工作台代码，那边就能一键跳评分卡或即时测算。"""
    tech = report.get("technicals") or {}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key, label, level in _TECH_GROUPS:
        for entry in tech.get(key) or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            if not name or name in seen:
                continue
            seen.add(name)
            note = str(entry.get("note") or "")
            out.append(
                {
                    "code": code_table.get(name, ""),
                    "name": name,
                    "text": f"{label}{('· ' + note) if note else ''}".strip(),
                    "level": level,
                }
            )
    return out


def build_brief_payload(
    report: dict[str, Any],
    *,
    generated_at: str,
    configs: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    code_table = _name_to_code(*configs)
    sources = sorted({
        str(article["source"]).strip()
        for item in (report.get("items") or [])
        if isinstance(item, dict)
        for article in [item, *(item.get("related_sources") or [])]
        if isinstance(article, dict) and str(article.get("source") or "").strip()
    })
    return {
        "date": str(report.get("report_date") or ""),
        "generatedAt": generated_at,
        "title": str(report.get("title") or "AI产业链盘前情报"),
        "headline": str(report.get("one_line_conclusion") or ""),
        "sections": _sections(report),
        "sectors": _sectors(report),
        "stocks": _stocks(report, code_table),
        "sources": sources,
    }


def write_brief_json(payload: dict[str, Any], target: str | Path) -> Path:
    """写到工作台仓库的 docs/brief.json。目标目录不存在就跳过并抛错 ——
    静默不写会让工作台那边一直显示「还没有今天的晨报」，而没人知道为什么。"""
    path = Path(target)
    if path.is_dir():
        path = path / "brief.json"
    if not path.parent.is_dir():
        raise FileNotFoundError(f"工作台目录不存在：{path.parent}")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
