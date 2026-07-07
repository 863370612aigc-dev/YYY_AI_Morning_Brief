from __future__ import annotations

import json
import os
from typing import Any

import requests

from .normalizer import NewsItem
from .utils import clean_text, sanitize_error


DISCLAIMER = (
    "免责声明：本邮件内容仅基于公开信息、官方公告及合规数据源进行整理，用于行业研究和信息参考，"
    "不构成任何证券投资建议、买卖建议、收益承诺或决策依据。市场有风险，投资需谨慎。"
)


def build_report(items: list[NewsItem], report_date: str, use_llm: bool = True) -> dict[str, Any]:
    if use_llm:
        llm_report = try_llm_report(items, report_date)
        if llm_report:
            return llm_report
    return build_rule_report(items, report_date)


def try_llm_report(items: list[NewsItem], report_date: str) -> dict[str, Any] | None:
    api_key = os.getenv("LLM_API_KEY", "").strip()
    api_base = os.getenv("LLM_API_BASE", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "gpt-4.1-mini").strip()
    if not api_key or not model or not items:
        return None

    payload_items = [
        {
            "title": item.title,
            "source": item.source,
            "url": item.url,
            "published_at": item.published_at,
            "summary_raw": item.summary_raw,
            "category": item.category,
            "score": item.score,
            "tags": item.tags,
            "sectors": item.sectors,
        }
        for item in items[:30]
    ]
    system_prompt = (
        "你是专业的 AI 行业研究助理。只基于输入材料生成中文日报，不编造事实，保留来源和链接。"
        "不要提供买入、卖出、目标价、荐股等投资建议。输出严格 JSON。"
    )
    user_prompt = {
        "report_date": report_date,
        "requirements": [
            "生成适合 HTML 邮件渲染的结构化内容",
            "每条摘要 80 到 150 字",
            "区分政策监管、全球 AI、中国 AI、资本市场观察、风险提示",
            "保留每条信息的来源和原文链接",
        ],
        "items": payload_items,
        "json_schema": {
            "overview": ["3 到 5 句中文总览"],
            "items": [
                {
                    "title": "标题",
                    "source": "来源",
                    "url": "原文链接",
                    "published_at": "时间或空",
                    "category": "分类",
                    "summary": "摘要",
                    "impact": "潜在影响，明确为信息整理",
                    "risk": "风险提示",
                    "tags": ["标签"],
                    "sectors": ["产业链方向"],
                    "score": 0,
                }
            ],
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
        content = response.json()["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return normalize_llm_report(parsed, items, report_date)
    except Exception as exc:
        print(f"LLM summary skipped: {sanitize_error(exc)}")
        return None


def normalize_llm_report(parsed: dict[str, Any], fallback_items: list[NewsItem], report_date: str) -> dict[str, Any]:
    report = build_rule_report(fallback_items, report_date)
    overview = parsed.get("overview")
    if isinstance(overview, list) and overview:
        report["overview"] = [clean_text(str(value), 180) for value in overview[:5]]

    llm_items = parsed.get("items")
    if isinstance(llm_items, list) and llm_items:
        report["items"] = [normalize_report_item(item) for item in llm_items[:30] if isinstance(item, dict)]
        report["sections"] = group_report_items(report["items"])
    risk_tips = parsed.get("risk_tips")
    if isinstance(risk_tips, list) and risk_tips:
        report["risk_tips"] = [clean_text(str(value), 180) for value in risk_tips[:6]]
    return report


def build_rule_report(items: list[NewsItem], report_date: str) -> dict[str, Any]:
    report_items = [item_to_report_entry(item) for item in items]
    if report_items:
        overview = [
            f"今日系统整理到 {len(report_items)} 条 AI 相关公开资讯，按相关度和来源可信度排序。",
            "内容覆盖全球 AI 公司动态、中国政策监管、产业链和资本市场相关观察。",
            "以下内容均保留来源链接，仅作公开信息整理，不构成投资建议。",
        ]
    else:
        overview = [
            "今日 AI 相关高可信公开资讯较少，系统未筛选到达到阈值的新内容。",
            "本邮件仍按计划发送，用于确认每日任务和发信链路正常。",
            "建议后续补充更稳定的 RSS、官方 API 或授权新闻源以提升覆盖率。",
        ]

    return {
        "report_date": report_date,
        "overview": overview,
        "items": report_items,
        "sections": group_report_items(report_items),
        "risk_tips": [
            "公开页面标题可能存在延迟或缺少发布时间，需以原文和官方公告为准。",
            "市场影响为信息整理角度，不代表买卖建议或收益判断。",
            "涉及政策、监管、上市公司公告的信息，应继续核验适用范围和后续文件。",
        ],
        "disclaimer": DISCLAIMER,
    }


def item_to_report_entry(item: NewsItem) -> dict[str, Any]:
    raw_summary = clean_text(item.summary_raw, 180)
    if raw_summary:
        summary = raw_summary
    else:
        summary = f"公开来源发布或展示了与“{item.title}”相关的信息，系统保留标题和来源链接，未抓取全文。"
    return {
        "title": item.title,
        "source": item.source,
        "url": item.url,
        "published_at": item.published_at or "未标注",
        "category": display_category(item.category, item.tags),
        "summary": clean_text(summary, 160),
        "impact": item.impact,
        "risk": item.risk,
        "tags": item.tags,
        "sectors": item.sectors,
        "score": item.score,
    }


def normalize_report_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": clean_text(str(item.get("title") or ""), 180),
        "source": clean_text(str(item.get("source") or ""), 80),
        "url": str(item.get("url") or "").strip(),
        "published_at": item.get("published_at") or "未标注",
        "category": clean_text(str(item.get("category") or "公开资讯"), 40),
        "summary": clean_text(str(item.get("summary") or ""), 180),
        "impact": clean_text(str(item.get("impact") or ""), 180),
        "risk": clean_text(str(item.get("risk") or "需继续核验，不构成投资建议。"), 160),
        "tags": item.get("tags") if isinstance(item.get("tags"), list) else [],
        "sectors": item.get("sectors") if isinstance(item.get("sectors"), list) else [],
        "score": int(item.get("score") or 0),
    }


def group_report_items(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    sections = {
        "top": items[:5],
        "policy": [],
        "global_ai": [],
        "china_ai": [],
        "market": [],
        "other": [],
    }
    for item in items:
        category = str(item.get("category") or "").lower()
        tags = " ".join(str(tag) for tag in item.get("tags", []))
        source = str(item.get("source") or "")
        if "policy" in category or "政策" in category or "政策监管" in tags:
            sections["policy"].append(item)
        elif "filing" in category or "market" in category or "市场观察" in tags:
            sections["market"].append(item)
        elif any(token in source for token in ["中国", "工业和信息化部", "国家", "上海", "深圳", "港交所"]):
            sections["china_ai"].append(item)
        elif "global" in category or "infrastructure" in category:
            sections["global_ai"].append(item)
        else:
            sections["other"].append(item)
    return sections


def display_category(category: str, tags: list[str]) -> str:
    if category == "policy" or "政策监管" in tags:
        return "政策监管"
    if category == "filing":
        return "公司公告"
    if category == "ai_infrastructure":
        return "算力基础设施"
    if category == "global_ai":
        return "全球 AI"
    return "公开资讯"
