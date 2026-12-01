from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests

from .catalyst_analyzer import group_catalysts
from .normalizer import NewsItem
from .deduplicator import normalize_title
from .sector_mapper import build_sector_signals, pick_focus_directions
from .utils import clean_text, parse_datetime, sanitize_error


DISCLAIMER = (
    "免责声明：本邮件内容仅基于公开信息、官方公告及合规数据源进行整理，用于行业研究和信息参考，"
    "不构成任何证券投资建议、买卖建议、收益承诺或决策依据。市场有风险，投资需谨慎。"
    "请结合上市公司公告、监管文件、财报和专业投研判断后自行决策。"
)

BEIJING = ZoneInfo("Asia/Shanghai")
TRACKING_QUERY_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid"}

# 只在标题明确提到相应事件时给出阅读问题。它不是新闻来源的陈述。
READING_QUESTIONS = (
    (r"(?:预计|计划).{0,16}(?:问世|量产|投产|交付|出货)", "这个时间表是谁给出的？原文提到哪些条件还要满足？"),
    (r"拟收购|完成.{0,25}收购|达成收购协议|同意收购", "交易到了签约还是交割阶段？原文披露了哪些交易条件？"),
    (r"中标|签订.{0,12}(?:订单|合同)", "公告确认了什么金额和交付期？哪些还要等正式合同？"),
    (r"成立.{0,18}委员会|设立.{0,18}委员会", "委员会获得了哪些具体职责？原文有没有宣布新的执行措施？"),
)


def build_report(
    items: list[NewsItem],
    report_date: str,
    context: dict[str, Any] | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    context = context or {}
    report = build_rule_report(items, report_date, context)
    if use_llm:
        enhance_report_with_llm(report, items)
    return report


def build_rule_report(items: list[NewsItem], report_date: str, context: dict[str, Any]) -> dict[str, Any]:
    sector_signals = build_sector_signals(items, context.get("sector_config", {}))
    focus_directions = pick_focus_directions(sector_signals)
    report_items = [item_to_report_entry(item) for item in items]
    lead_entries = [
        {**entry, "_published_at_source": item.published_at}
        for item, entry in zip(items, report_items)
    ]
    sections = group_report_items(report_items)
    grouped_catalysts = group_catalysts(items)
    catalyst_entries = {
        label: [{"title": item.title, "source": item.source, "url": item.url, "related_sources": item.related_sources}
                for item in members]
        for label, members in grouped_catalysts.items()
    }
    us_market = context.get("us_market", {})
    china_ai50 = context.get("china_ai50", {})
    cn_leaders = context.get("cn_leaders", {})
    capital_flow = context.get("capital_flow", {})
    technicals = context.get("technicals", {})
    events = context.get("events", {})
    kr_market = context.get("kr_market", {})
    kr_news = context.get("kr_news", {})
    sector_matrix = build_sector_matrix(china_ai50, capital_flow, sector_signals)

    return {
        "report_date": report_date,
        "date_display": context.get("date_display", report_date),
        # 渲染时按邮件体积预算覆盖（见 email_renderer.DISPLAY_TIERS），这里只作兜底
        "limits": {"policy": 5, "domestic": 8, "overseas": 6, "radar": 6, "kr_news": 6},
        "title": "AI产业链盘前情报",
        "subtitle": "美股走势 · 韩国股市 · A股龙头 · 大资金流向 · 政策风向 · 产业催化",
        "one_line_conclusion": build_one_line_conclusion(
            items, sector_signals, focus_directions, us_market, china_ai50, capital_flow
        ),
        "briefing": build_briefing(
            items, sections, sector_signals, us_market, china_ai50, capital_flow, sector_matrix
        ),
        "lead_stories": build_lead_stories(lead_entries),
        "us_market": us_market,
        "kr_market": kr_market,
        "kr_news": kr_news,
        "china_ai50": china_ai50,
        "cn_leaders": cn_leaders,
        "capital_flow": capital_flow,
        "sector_matrix": sector_matrix,
        "technicals": technicals,
        "events": events,
        "sector_signals": sector_signals,
        "focus_directions": focus_directions,
        "catalysts": {label: [row["title"] for row in rows] for label, rows in catalyst_entries.items()},
        "catalyst_entries": catalyst_entries,
        "items": report_items,
        "sections": sections,
        "stock_radar": build_stock_radar(report_items),
        "risk_tips": build_risk_tips(items, us_market),
        "disclaimer": DISCLAIMER,
    }


def build_sector_matrix(
    china_ai50: dict[str, Any],
    capital_flow: dict[str, Any],
    sector_signals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """板块作战地图：行情（AI50板块均值）× 资金（主力今日/5日）× 消息（当日命中数）→ 综合评级。"""
    strength_rows = china_ai50.get("sector_strength") or []
    if not strength_rows:
        return []
    capital_map = {row.get("sector"): row for row in capital_flow.get("sector_map") or []}
    news_map = {signal.get("name"): int(signal.get("item_count") or 0) for signal in sector_signals}

    matrix: list[dict[str, Any]] = []
    for row in strength_rows:
        name = str(row.get("name") or "")
        pct = row.get("avg_pct")
        capital = capital_map.get(name) or {}
        flow = capital.get("main_net")
        d5 = capital.get("d5")
        news_count = news_map.get(name, 0)

        score = 0.0
        if isinstance(pct, (int, float)):
            score += 1 if pct > 0.5 else -1 if pct < -0.5 else 0
        if isinstance(flow, (int, float)):
            score += 1 if flow > 0 else -1 if flow < 0 else 0
        if isinstance(d5, (int, float)):
            score += 0.5 if d5 > 0 else -0.5 if d5 < 0 else 0
        if news_count >= 2:
            score += 1
        elif news_count == 1:
            score += 0.5

        if score >= 2.5:
            rating, rating_color = "强", "#d5382e"
        elif score >= 1.5:
            rating, rating_color = "偏强", "#c96a3f"
        elif score > -1.5:
            rating, rating_color = "中性", "#5b6b84"
        elif score > -2.5:
            rating, rating_color = "偏弱", "#3f8f6f"
        else:
            rating, rating_color = "弱", "#1d9d61"

        matrix.append(
            {
                "name": name,
                "score": score,
                "pct_text": row.get("pct") or "--",
                "pct_color": row.get("color") or "#5b6b84",
                "flow_text": capital.get("main_net_text") or "--",
                "flow_color": capital.get("main_net_color") or "#8a97ab",
                "d5_text": capital.get("d5_text") or "--",
                "d5_color": capital.get("d5_color") or "#8a97ab",
                "news_text": f"{news_count} 条" if news_count else "--",
                "rating": rating,
                "rating_color": rating_color,
            }
        )
    matrix.sort(key=lambda entry: entry["score"], reverse=True)
    return matrix


def us_market_tone(us_market: dict[str, Any]) -> tuple[str, str]:
    """返回 (走势判断, 简短指数描述)。"""
    if not us_market.get("data_available"):
        return "待核验", ""
    indices = [item for item in us_market.get("indices", []) if item.get("change_pct")]
    index_text = "、".join(
        f"{item.get('short') or item.get('name')}{item.get('change_pct')}" for item in indices[:2]
    )
    up = sum(1 for item in indices if item.get("direction") == "up")
    down = sum(1 for item in indices if item.get("direction") == "down")
    if up and not down:
        return "集体走强", index_text
    if down and not up:
        return "集体回调", index_text
    return "涨跌分化", index_text


def build_one_line_conclusion(
    items: list[NewsItem],
    sector_signals: list[dict[str, Any]],
    focus_directions: list[dict[str, str]],
    us_market: dict[str, Any],
    china_ai50: dict[str, Any],
    capital_flow: dict[str, Any] | None = None,
) -> str:
    parts: list[str] = []
    tone, index_text = us_market_tone(us_market)
    if index_text:
        parts.append(f"隔夜美股科技{tone}（{index_text}）")
    elif tone == "待核验":
        parts.append("隔夜美股行情待复核")

    if china_ai50.get("data_available"):
        parts.append(f"A股AI链上一交易日{china_ai50.get('mood')}（AI50均值{china_ai50.get('avg_pct_text')}）")

    capital_flow = capital_flow or {}
    persistence = (capital_flow.get("market") or {}).get("persistence_text")
    if persistence:
        parts.append(f"资金面{persistence}")

    focus = "、".join(direction["name"] for direction in focus_directions[:3] if direction.get("name"))
    if focus:
        parts.append(f"今日盘前重点跟踪{focus}方向的消息催化")
    elif items:
        parts.append(f"今日筛选出 {len(items)} 条高相关情报，详见正文")
    else:
        parts.append("今日新增高相关公开信息较少，以持仓复核和政策跟踪为主")

    return "；".join(parts) + "。"


def build_briefing(
    items: list[NewsItem],
    sections: dict[str, list[dict[str, Any]]],
    sector_signals: list[dict[str, Any]],
    us_market: dict[str, Any],
    china_ai50: dict[str, Any],
    capital_flow: dict[str, Any] | None = None,
    sector_matrix: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """盘前导读：给忙碌客户的 60 秒速览。"""
    briefing: list[dict[str, str]] = []

    # 1. 隔夜美股
    if us_market.get("data_available"):
        tone, index_text = us_market_tone(us_market)
        stocks = [item for item in us_market.get("stocks", []) if item.get("direction") != "unavailable"]
        up = sum(1 for item in stocks if item.get("direction") == "up")
        down = sum(1 for item in stocks if item.get("direction") == "down")
        star = ""
        if stocks:
            best = max(stocks, key=lambda item: pct_value(item.get("change_pct")))
            worst = min(stocks, key=lambda item: pct_value(item.get("change_pct")))
            star = f"，最强 {best.get('name')} {best.get('change_pct')}、最弱 {worst.get('name')} {worst.get('change_pct')}"
        briefing.append(
            {
                "label": "隔夜美股",
                "text": f"科技板块{tone}：{index_text}；观察池 {up} 涨 {down} 跌{star}。",
            }
        )
    else:
        briefing.append({"label": "隔夜美股", "text": "公开行情接口暂未返回有效数据，请以行情软件为准。"})

    # 2. A股温度
    if china_ai50.get("data_available"):
        strongest = china_ai50.get("sector_strength") or []
        sector_note = ""
        if strongest:
            top = strongest[0]
            weak = strongest[-1]
            sector_note = f"；最强板块 {top['name']}（{top['pct']}），最弱 {weak['name']}（{weak['pct']}）"
        briefing.append(
            {
                "label": "A股温度",
                "text": (
                    f"中国AI50上一交易日均值 {china_ai50.get('avg_pct_text')}，{china_ai50.get('up_count')} 涨 "
                    f"{china_ai50.get('down_count')} 跌，整体{china_ai50.get('mood')}{sector_note}。"
                ),
            }
        )

    # 3. 大资金动向
    capital_flow = capital_flow or {}
    if capital_flow.get("data_available"):
        market = capital_flow.get("market") or {}
        flow_parts = []
        if market.get("persistence_text"):
            flow_parts.append(market["persistence_text"])
        top_inflows = capital_flow.get("top_inflows") or []
        if top_inflows:
            flow_parts.append(
                "增量方向：" + "、".join(board["name"] for board in top_inflows[:3])
            )
        resonant = [row["sector"] for row in capital_flow.get("sector_map") or [] if "共振" in row.get("tag", "")]
        if resonant:
            flow_parts.append(f"关注链条中 {'、'.join(resonant[:3])} 呈量价资金共振")
        if flow_parts:
            briefing.append({"label": "资金动向", "text": "；".join(flow_parts) + "（详见第4节）。"})

    # 3.5 作战地图速览
    sector_matrix = sector_matrix or []
    if sector_matrix:
        strong = [row["name"] for row in sector_matrix if row["rating"] in ("强", "偏强")]
        weak = [row["name"] for row in sector_matrix if row["rating"] in ("弱", "偏弱")]
        matrix_parts = []
        if strong:
            matrix_parts.append(f"综合评级偏强：{'、'.join(strong[:4])}")
        if weak:
            matrix_parts.append(f"偏弱回避：{'、'.join(weak[:4])}")
        if matrix_parts:
            briefing.append({"label": "作战地图", "text": "；".join(matrix_parts) + "（行情×资金×消息三维交叉，详见下方地图）。"})

    # 4. 政策要闻
    policy_items = sections.get("policy") or []
    if policy_items:
        top_policy = policy_items[0]
        briefing.append(
            {
                "label": "政策风向",
                "text": f"{top_policy.get('source')}：{short_text(top_policy.get('title'), 48)}（共 {len(policy_items)} 条政策类线索，详见第5节）。",
            }
        )
    else:
        briefing.append({"label": "政策风向", "text": "今日暂无新增高相关科技产业政策，持续跟踪“十五五”规划、人工智能+等主线的落地文件。"})

    # 5. 产业焦点
    domestic_items = sections.get("domestic") or []
    if domestic_items:
        titles = "；".join(short_text(entry.get("title"), 34) for entry in domestic_items[:2])
        briefing.append({"label": "产业焦点", "text": f"{titles}（国内要闻共 {len(domestic_items)} 条，详见第6节）。"})

    # 6. 海外风向
    overseas_items = sections.get("overseas") or []
    if overseas_items:
        titles = "；".join(short_text(entry.get("title"), 34) for entry in overseas_items[:2])
        briefing.append({"label": "海外风向", "text": f"{titles}（海外要闻共 {len(overseas_items)} 条，详见第7节）。"})

    # 6. 风险提示
    if any("风险催化" in item.catalyst_types for item in items):
        briefing.append({"label": "风险提示", "text": "今日情报中含监管、出口管制或供需变化类风险线索，建议优先核验原文后再做决策。"})

    return briefing


def pct_value(text: Any) -> float:
    try:
        return float(str(text or "0").replace("%", "").replace("+", ""))
    except ValueError:
        return 0.0


def short_text(value: Any, limit: int = 40) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


SUMMARY_BUDGET = 180
_SUMMARY_END = re.compile(r"(?:[。！？]+|[!?]+(?=\s|$))[”’」』）)]*")
_CUT_END = re.compile(r"(?:…+|\.{3,}|[,，、:：;；])(?:[\s”’」』）)\]]*)$")
_QUALIFYING_TAIL = re.compile(
    r"但|然而|澄清|否认|辟谣|前提|除非|取决于|预计|计划|拟|或将|可能|有望|据称|据报道|消息称|传闻|"
    r"尚|仍|未|仅|暂|并非|不|更正|驳斥|如果|若|待.{0,8}(?:确认|审批)|"
    r"\b(?:but|however|only|if|unless|pending|not|yet|denied|subject to)\b", re.I,
)


def reader_summary(value: str, title: str) -> str:
    """Keep source wording intact. Show only a complete excerpt or leave the article link."""
    text = clean_text(value)
    if len(text) > SUMMARY_BUDGET or _CUT_END.search(text):
        # The feed may already end mid-sentence. Do not split decimal numbers,
        # abbreviations or a sentence at a comma to squeeze it onto the card.
        ends = [m.end() for m in _SUMMARY_END.finditer(text) if m.end() <= SUMMARY_BUDGET]
        if not ends:
            return ""
        end = ends[-1]
        if _QUALIFYING_TAIL.search(text[end:]):
            return ""
        text = text[:end]
        pairs = (("（", "）"), ("(", ")"), ("“", "”"), ("「", "」"))
        if any(text.count(left) != text.count(right) for left, right in pairs):
            return ""
    if text.rstrip("。.!！?？").casefold() == title.rstrip("。.!！?？").casefold():
        return ""
    return text


def item_to_report_entry(item: NewsItem) -> dict[str, Any]:
    summary = reader_summary(item.summary_raw, item.title)
    if item.category == "policy" or item.policy_department:
        section = "policy"
    elif item.language == "zh":
        section = "domestic"
    else:
        section = "overseas"
    return {
        "title": clean_text(item.title),
        "source": item.source,
        "url": item.url,
        "related_sources": item.related_sources,
        "published_at": format_published(item.published_at),
        "category": display_category(item),
        "section": section,
        "summary": summary,
        "impact": item.impact,
        "risk": item.risk,
        "tags": item.tags,
        "sectors": item.sectors,
        "matched_stocks": item.matched_stocks,
        "event_type": item.event_type or "产业动态",
        "catalyst_types": item.catalyst_types,
        "policy_department": item.policy_department,
        "translated": item.translated,
        "score": item.score,
    }


def format_published(raw: str | None) -> str:
    parsed = parse_published(raw)
    return parsed.strftime("%Y-%m-%d %H:%M") if parsed else ""


def parse_published(raw: str | None) -> datetime | None:
    if not raw:
        return None
    parsed = parse_datetime(raw)
    if parsed is None or parsed.tzinfo is None:
        return None
    return parsed.astimezone(BEIJING)


def normalized_title(value: Any) -> str:
    return normalize_title(str(value or ""))


def canonical_story_url(raw: Any) -> str | None:
    try:
        parts = urlsplit(str(raw or "").strip())
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname or parts.username is not None:
            return None
        if any(char.isspace() for char in parts.netloc):
            return None
        query = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if not key.lower().startswith("utm_") and key.lower() not in TRACKING_QUERY_KEYS
        ]
        sina_fallback = parts.hostname == "finance.sina.com.cn" and parts.path.rstrip("/") == "/7x24"
        fragment = urlencode([(k, v) for k, v in parse_qsl(parts.fragment) if k == "id"]) if sina_fallback else ""
        path = parts.path if sina_fallback else (parts.path.rstrip("/") or "/")
        return urlunsplit(
            (
                parts.scheme.lower(),
                parts.netloc.lower(),
                path,
                urlencode(sorted(query)),
                fragment,
            )
        )
    except ValueError:
        return None


def build_lead_stories(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Select up to three source-backed stories without inventing report facts."""
    candidates: list[dict[str, Any]] = []
    for entry in entries:
        title = str(entry.get("title") or "").strip()
        source = str(entry.get("source") or "").strip()
        url = canonical_story_url(entry.get("url"))
        if not title or not source or source.casefold() == "unknown" or not url:
            continue
        published = parse_published(entry.get("_published_at_source", entry.get("published_at")))
        question = next((question for pattern, question in READING_QUESTIONS if re.search(pattern, title)), "")
        candidates.append({"entry": entry, "url": url, "published": published, "check": question,
                           "summary": reader_summary(entry.get("summary") or "", title)})

    stories: list[dict[str, Any]] = []
    used_sources: set[str] = set()
    used_sections: set[str] = set()
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    while candidates and len(stories) < 3:
        choice = max(candidates, key=lambda row: (
            row["published"] is not None,
            int(row["entry"].get("source") not in used_sources) + int(row["entry"].get("section") not in used_sections),
            int(row["entry"].get("score") or 0),
            bool(row["check"]),
            bool(row["summary"]),
            row["published"] or datetime.min.replace(tzinfo=BEIJING),
        ))
        candidates.remove(choice)
        entry = choice["entry"]
        url = choice["url"]
        title_key = normalized_title(entry.get("title"))
        if url in seen_urls or (len(title_key) >= 8 and title_key in seen_titles):
            continue
        seen_urls.add(url)
        if len(title_key) >= 8:
            seen_titles.add(title_key)
        used_sources.add(entry["source"])
        used_sections.add(entry.get("section", ""))
        published = choice["published"]
        title = str(entry.get("title") or "")
        story = {
            "title": title,
            "source": str(entry.get("source") or ""),
            "url": str(entry.get("url") or ""),
            "published_at": published.strftime("%Y-%m-%d %H:%M") if published else "",
            "summary": choice["summary"],
            "section": str(entry.get("section") or ""),
        }
        if choice["check"]:
            story["check"] = choice["check"]
        if entry.get("related_sources"):
            story["related_sources"] = entry["related_sources"]
        stories.append(story)
    return stories


def group_report_items(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    sections: dict[str, list[dict[str, Any]]] = {
        "policy": [],
        "domestic": [],
        "overseas": [],
        "sources": items,
    }
    for item in items:
        sections[item.get("section") or "domestic"].append(item)
    return sections


def build_stock_radar(report_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """龙头股新闻雷达：按个股聚合相关标题。"""
    radar: dict[str, dict[str, Any]] = {}
    for entry in report_items:
        for stock in entry.get("matched_stocks") or []:
            key = stock.get("ticker") or stock.get("name") or ""
            if not key:
                continue
            slot = radar.setdefault(
                key,
                {
                    "name": stock.get("name"),
                    "ticker": stock.get("ticker"),
                    "sector": stock.get("sector"),
                    "market": stock.get("market"),
                    "headlines": [],
                },
            )
            if len(slot["headlines"]) < 2:
                slot["headlines"].append(
                    {
                        "title": short_text(entry.get("title"), 42),
                        "url": entry.get("url"),
                        "source": entry.get("source"),
                        "related_sources": entry.get("related_sources") or [],
                    }
                )
    ranked = sorted(radar.values(), key=lambda slot: len(slot["headlines"]), reverse=True)
    return ranked[:8]


def build_risk_tips(items: list[NewsItem], us_market: dict[str, Any] | None = None) -> list[str]:
    us_market = us_market or {}
    tips = [
        "本邮件仅做公开信息整理和产业链映射，不构成交易指令、价格判断或收益预测。",
        "行情为公开接口最近交易日数据，盘前请结合实时行情、公司公告复核后再做判断。",
        "政策、订单、扩产、客户验证等信息需持续核验适用范围、落地节奏和业绩传导。",
    ]
    if any("风险催化" in item.catalyst_types for item in items):
        tips.insert(0, "今日存在监管、出口管制、供需变化或信息真实性相关风险线索，请优先核验原文。")
    if not us_market.get("data_available"):
        tips.append("美股行情接口今日不可用，请勿把缺失数据当作情绪判断依据。")
    return tips


def display_category(item: NewsItem) -> str:
    if item.category == "policy" or item.policy_department:
        return "政策风向"
    if item.matched_stocks:
        return "龙头股动态"
    if item.category in {"global_ai", "ai_infrastructure"}:
        return "海外AI"
    if item.category == "market":
        return "市场资讯"
    return "产业新闻"


def enhance_report_with_llm(report: dict[str, Any], items: list[NewsItem]) -> None:
    """有 LLM 配置时，用 LLM 优化核心结论和导读；失败静默回退规则版。"""
    api_key = os.getenv("LLM_API_KEY", "").strip()
    api_base = os.getenv("LLM_API_BASE", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "").strip()
    if not api_key or not model or not items:
        return

    system_prompt = (
        "你是专业的AI产业链盘前研究助理。基于输入的结构化情报，输出简体中文 JSON："
        '{"one_line_conclusion": "两句话内的盘前核心结论", "briefing_extra": "一条补充观察（可为空字符串）"}。'
        "只基于输入总结，不编造；不给买卖建议、目标价或收益承诺；语言专业克制。"
    )
    payload = {
        "one_line_conclusion": report.get("one_line_conclusion"),
        "us_market_tone": us_market_tone(report.get("us_market", {})),
        "china_ai50": {
            key: report.get("china_ai50", {}).get(key)
            for key in ("avg_pct_text", "mood", "up_count", "down_count")
        },
        "top_items": [
            {"title": item.title, "source": item.source, "sectors": item.sectors, "catalysts": item.catalyst_types}
            for item in items[:15]
        ],
    }
    try:
        response = requests.post(
            f"{api_base}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                ],
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            },
            timeout=45,
        )
        response.raise_for_status()
        parsed = json.loads(response.json()["choices"][0]["message"]["content"])
        conclusion = clean_text(str(parsed.get("one_line_conclusion") or ""), 220)
        if conclusion:
            report["one_line_conclusion"] = conclusion
        extra = clean_text(str(parsed.get("briefing_extra") or ""), 160)
        if extra:
            report["briefing"].append({"label": "补充观察", "text": extra})
    except Exception as exc:
        print(f"LLM enhancement skipped: {sanitize_error(exc)}")
