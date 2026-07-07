from __future__ import annotations

import json
import os
from typing import Any

import requests

from .catalyst_analyzer import summarize_catalysts
from .china_ai50 import build_china_ai50_module
from .normalizer import NewsItem
from .sector_mapper import build_sector_signals, pick_focus_directions
from .utils import clean_text, sanitize_error


DISCLAIMER = (
    "免责声明：本邮件内容仅基于公开信息、官方公告及合规数据源进行整理，用于行业研究和信息参考，"
    "不构成任何证券投资建议、买卖建议、收益承诺或决策依据。市场有风险，投资需谨慎。"
    "请结合上市公司公告、监管文件、财报和专业投研判断后自行决策。"
)


def build_report(
    items: list[NewsItem],
    report_date: str,
    context: dict[str, Any] | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    context = context or {}
    if use_llm:
        llm_report = try_llm_report(items, report_date, context)
        if llm_report:
            return llm_report
    return build_rule_report(items, report_date, context)


def try_llm_report(items: list[NewsItem], report_date: str, context: dict[str, Any]) -> dict[str, Any] | None:
    api_key = os.getenv("LLM_API_KEY", "").strip()
    api_base = os.getenv("LLM_API_BASE", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "gpt-4.1-mini").strip()
    if not api_key or not model or not items:
        return None

    payload_items = [item_to_payload(item) for item in items[:30]]
    system_prompt = (
        "你是一个专业的 AI 产业链研究助理，负责将公开新闻、官方政策、上市公司公告、"
        "美股科技股走势和产业链信息整理成每日盘前情报。你的输出对象是关注 AI 产业链股票的客户，"
        "但你不能提供任何买入、卖出、目标价、荐股或收益承诺。你必须只基于输入材料总结，不编造事实；"
        "所有信息保留来源和链接；优先关注人形机器人、CPO/光模块、MLCC、PCB、AI芯片、服务器、"
        "存储、先进封装、光纤光缆、电子布/玻纤、液冷、算力/智算中心；识别政策催化、订单催化、"
        "业绩催化、价格催化、技术催化、海外映射催化和风险催化；用简洁中文输出；内容适合早上快速阅读；"
        "每条摘要控制在100-150字；不使用夸张用语；不写必涨、爆发、确定性机会、买入、卖出、推荐；"
        "可以写关注方向、潜在影响、风险提示；对不确定或来源不足的信息标注待验证；输出严格 JSON。"
    )
    user_prompt = {
        "report_date": report_date,
        "us_market": context.get("us_market", {}),
        "items": payload_items,
        "required_schema": {
            "one_line_conclusion": "今日一句话结论",
            "items": ["结构化资讯列表"],
            "risk_tips": ["风险提示"],
        },
    }
    try:
        response = requests.post(
            f"{api_base}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_prompt, ensure_ascii=False)},
                ],
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            },
            timeout=45,
        )
        response.raise_for_status()
        parsed = json.loads(response.json()["choices"][0]["message"]["content"])
        report = build_rule_report(items, report_date, context)
        conclusion = clean_text(str(parsed.get("one_line_conclusion") or ""), 260)
        if conclusion:
            report["one_line_conclusion"] = conclusion
        llm_items = parsed.get("items")
        if isinstance(llm_items, list) and llm_items:
            report["items"] = [normalize_report_item(item) for item in llm_items[:30] if isinstance(item, dict)]
            report["sections"] = group_report_items(report["items"])
        risk_tips = parsed.get("risk_tips")
        if isinstance(risk_tips, list) and risk_tips:
            report["risk_tips"] = [clean_text(str(value), 180) for value in risk_tips[:6]]
        return report
    except Exception as exc:
        print(f"LLM summary skipped: {sanitize_error(exc)}")
        return None


def build_rule_report(items: list[NewsItem], report_date: str, context: dict[str, Any]) -> dict[str, Any]:
    sector_signals = build_sector_signals(items, context.get("sector_config", {}))
    focus_directions = pick_focus_directions(sector_signals)
    report_items = [item_to_report_entry(item) for item in items]
    sections = group_report_items(report_items)
    catalysts = summarize_catalysts(items)
    china_ai50 = build_china_ai50_module(context.get("china_ai50_config", {}), items)
    one_line = build_one_line_conclusion(items, sector_signals, focus_directions)
    us_market = context.get("us_market", {})
    return {
        "report_date": report_date,
        "title": "AI产业链盘前情报",
        "subtitle": "美股科技走势｜AI产业链催化｜国内政策风向｜中国AI50",
        "one_line_conclusion": one_line,
        "recommendation_summary": build_recommendation_summary(items, sector_signals, focus_directions, us_market),
        "us_market": us_market,
        "sector_signals": sector_signals,
        "focus_directions": focus_directions,
        "catalysts": catalysts,
        "china_ai50": china_ai50,
        "items": report_items,
        "sections": sections,
        "risk_tips": build_risk_tips(items, us_market),
        "disclaimer": DISCLAIMER,
    }


def build_one_line_conclusion(
    items: list[NewsItem],
    sector_signals: list[dict[str, Any]],
    focus_directions: list[dict[str, str]],
) -> str:
    if not items:
        return "今日AI产业链新增高相关公开信息较少，盘前情绪暂按中性观察；继续关注算力基础设施、人形机器人、AI芯片、CPO/光模块和液冷等方向。"
    strong_count = sum(1 for signal in sector_signals if signal.get("stance") in {"偏强", "中性偏强"})
    mood = "偏强" if strong_count >= 3 else "中性偏强" if strong_count else "中性"
    focus = "、".join(item["name"] for item in focus_directions[:5] if item.get("name"))
    return f"今日AI产业链情绪{mood}。系统筛选到 {len(items)} 条高相关公开信息，重点关注方向：{focus or '算力基础设施、AI芯片、CPO/光模块'}；所有内容仅作公开信息整理，不构成投资建议。"


def build_recommendation_summary(
    items: list[NewsItem],
    sector_signals: list[dict[str, Any]],
    focus_directions: list[dict[str, str]],
    us_market: dict[str, Any],
) -> list[dict[str, str]]:
    return [
        {
            "label": "情绪判断",
            "text": build_market_read(us_market),
        },
        {
            "label": "优先跟踪",
            "text": build_priority_read(sector_signals, focus_directions),
        },
        {
            "label": "重点线索",
            "text": build_news_read(items),
        },
        {
            "label": "风险核验",
            "text": build_risk_read(items, us_market),
        },
    ]


def build_market_read(us_market: dict[str, Any]) -> str:
    if not us_market.get("data_available"):
        return "公开行情接口暂未返回有效美股数据，今日盘前先以已筛选新闻、公告和政策线索为主，行情以交易所或行情软件复核。"

    indices = [item for item in us_market.get("indices", []) if item.get("change_pct")]
    stocks = [item for item in us_market.get("stocks", []) if item.get("direction") != "unavailable"]
    index_text = "；".join(f"{item.get('name')} {item.get('change_pct')}" for item in indices[:3])
    up_count = sum(1 for item in stocks if item.get("direction") == "up")
    down_count = sum(1 for item in stocks if item.get("direction") == "down")
    flat_count = sum(1 for item in stocks if item.get("direction") == "flat")
    base = f"隔夜美股科技映射：{index_text or '主要指数数据待复核'}；AI观察池个股 {up_count} 涨、{down_count} 跌、{flat_count} 平。"
    return base + "若半导体和云厂商同步走强，可作为国内AI硬件情绪参考；若分化扩大，优先核验个股公告和订单真实性。"


def build_priority_read(
    sector_signals: list[dict[str, Any]],
    focus_directions: list[dict[str, str]],
) -> str:
    if sector_signals:
        sectors = "、".join(
            f"{signal.get('name')}({signal.get('item_count', 0)}条)"
            for signal in sector_signals[:5]
            if signal.get("name")
        )
        return f"今日优先看真实新闻命中的方向：{sectors}。未命中的板块不再单独展开，避免把长期产业逻辑误读成今日催化。"

    fallback = "、".join(direction.get("name", "") for direction in focus_directions[:5] if direction.get("name"))
    return f"今日新增信息与重点板块的直接命中较少，先跟踪{fallback or '算力基础设施、AI芯片、CPO/光模块'}，等待更明确的公告、政策或订单线索。"


def build_news_read(items: list[NewsItem]) -> str:
    if not items:
        return "系统未筛选到新的高相关公开资讯，今日邮件以观察池、风险提示和后续跟踪方向为主。"
    titles = "；".join(short_news(item) for item in items[:3])
    return f"优先阅读前 {min(len(items), 3)} 条高相关来源：{titles}。后文保留原文链接，便于二次核验。"


def build_risk_read(items: list[NewsItem], us_market: dict[str, Any]) -> str:
    risk_parts = ["所有结论仅做公开信息整理，不构成交易指令或收益判断"]
    if any("风险催化" in item.catalyst_types for item in items):
        risk_parts.append("今日含监管、出口管制、供需变化或信息真实性风险线索，需优先查看原文")
    if not us_market.get("data_available"):
        risk_parts.append("行情数据暂不可用时，不把美股映射作为单独判断依据")
    else:
        risk_parts.append("行情为最近交易日公开接口数据，盘前仍需结合实时盘前行情复核")
    return "；".join(risk_parts) + "。"


def short_news(item: NewsItem, limit: int = 44) -> str:
    title = " ".join(item.title.split())
    if len(title) > limit:
        title = title[: limit - 1].rstrip() + "…"
    return f"{item.source}：{title}"


def item_to_payload(item: NewsItem) -> dict[str, Any]:
    return {
        "title": item.title,
        "source": item.source,
        "url": item.url,
        "published_at": item.published_at,
        "summary_raw": item.summary_raw,
        "category": item.category,
        "score": item.score,
        "tags": item.tags,
        "sectors": item.sectors,
        "matched_stocks": item.matched_stocks,
        "catalyst_types": item.catalyst_types,
        "event_type": item.event_type,
        "policy_department": item.policy_department,
    }


def item_to_report_entry(item: NewsItem) -> dict[str, Any]:
    summary = clean_text(item.summary_raw, 180)
    if not summary:
        summary = f"公开来源发布或展示了与“{item.title}”相关的信息，系统保留标题和来源链接，未抓取全文。"
    return {
        "title": item.title,
        "source": item.source,
        "url": item.url,
        "published_at": item.published_at or "未标注",
        "category": display_category(item),
        "summary": clean_text(summary, 180),
        "impact": item.impact,
        "risk": item.risk,
        "tags": item.tags,
        "sectors": item.sectors,
        "matched_stocks": item.matched_stocks,
        "event_type": item.event_type or "产业催化",
        "catalyst_types": item.catalyst_types,
        "policy_department": item.policy_department,
        "score": item.score,
    }


def normalize_report_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": clean_text(str(item.get("title") or ""), 180),
        "source": clean_text(str(item.get("source") or ""), 80),
        "url": str(item.get("url") or "").strip(),
        "published_at": item.get("published_at") or "未标注",
        "category": clean_text(str(item.get("category") or "公开信息"), 40),
        "summary": clean_text(str(item.get("summary") or ""), 200),
        "impact": clean_text(str(item.get("impact") or ""), 180),
        "risk": clean_text(str(item.get("risk") or "需继续核验，不构成投资建议。"), 160),
        "tags": item.get("tags") if isinstance(item.get("tags"), list) else [],
        "sectors": item.get("sectors") if isinstance(item.get("sectors"), list) else [],
        "matched_stocks": item.get("matched_stocks") if isinstance(item.get("matched_stocks"), list) else [],
        "event_type": clean_text(str(item.get("event_type") or "产业催化"), 40),
        "catalyst_types": item.get("catalyst_types") if isinstance(item.get("catalyst_types"), list) else [],
        "policy_department": clean_text(str(item.get("policy_department") or ""), 80),
        "score": int(item.get("score") or 0),
    }


def group_report_items(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    sections = {
        "policy": [],
        "domestic_industry": [],
        "stock_tracking": [],
        "sources": items,
    }
    for item in items:
        if item.get("policy_department") or "政策" in str(item.get("category")):
            sections["policy"].append(item)
        if any(stock.get("market") == "CN" for stock in item.get("matched_stocks", [])):
            sections["domestic_industry"].append(item)
        elif any("中国" in str(item.get("source", "")) or "上海" in str(item.get("source", "")) for _ in [0]):
            sections["domestic_industry"].append(item)
        if item.get("matched_stocks"):
            sections["stock_tracking"].append(item)
    return sections


def build_risk_tips(items: list[NewsItem], us_market: dict[str, Any] | None = None) -> list[str]:
    us_market = us_market or {}
    market_tip = (
        "美股行情为公开接口最近交易日数据，请以交易所、行情软件或公司公告为准。"
        if us_market.get("data_available")
        else "美股行情接口暂未返回有效数据时，本邮件仅保留观察池和产业链映射，请以交易所、行情软件或公司公告为准。"
    )
    tips = [
        "本邮件仅做公开信息整理和产业链映射，不构成交易指令、价格判断或收益预测。",
        market_tip,
        "政策、订单、扩产、客户验证等信息需继续核验适用范围、落地节奏和业绩传导。"
    ]
    if any("风险催化" in item.catalyst_types for item in items):
        tips.insert(0, "今日存在监管、出口管制、供需变化或信息真实性相关风险线索，需优先核验原文。")
    return tips


def display_category(item: NewsItem) -> str:
    if item.policy_department:
        return "政策/产业风向"
    if item.matched_stocks:
        return "龙头股追踪"
    if item.category == "filing":
        return "公司公告"
    if item.category == "ai_infrastructure":
        return "AI基础设施"
    if item.category == "global_ai":
        return "海外映射"
    return "产业链新闻"
