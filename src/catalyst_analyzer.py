from __future__ import annotations

from .normalizer import NewsItem
from .utils import keyword_in_text


CATALYST_KEYWORDS: dict[str, list[str]] = {
    "政策催化": ["政策", "规划", "指导意见", "通知", "补贴", "基金", "重大项目", "新质生产力", "十五五"],
    "订单催化": ["订单", "中标", "招投标", "采购", "客户", "验证", "供应"],
    "业绩催化": ["财报", "业绩", "营收", "利润", "预告", "指引", "增长"],
    "价格催化": ["涨价", "价格", "报价", "供需", "稼动率", "库存"],
    "产品催化": ["发布", "新品", "产品", "模型", "芯片", "服务器", "平台"],
    "扩产催化": ["扩产", "产能", "投产", "建设", "工厂", "产线"],
    "技术突破": ["突破", "性能", "架构", "工艺", "封装", "CoWoS", "HBM"],
    "海外映射": ["NVIDIA", "AMD", "Broadcom", "Microsoft", "Google", "Meta", "Amazon", "Tesla", "TSMC", "ASML", "Micron"],
    "风险催化": ["监管", "出口管制", "制裁", "禁令", "调查", "下调", "风险"],
}


def analyze_catalysts(item: NewsItem) -> tuple[list[str], str]:
    text = f"{item.title} {item.summary_raw}".lower()
    matched: list[str] = []
    for catalyst, keywords in CATALYST_KEYWORDS.items():
        for keyword in keywords:
            if keyword_in_text(keyword, text):
                matched.append(catalyst)
                break
    if not matched:
        matched = ["产业催化"]
    return matched, infer_event_type(matched)


def infer_event_type(catalysts: list[str]) -> str:
    priority = [
        "订单催化",
        "政策催化",
        "业绩催化",
        "价格催化",
        "扩产催化",
        "技术突破",
        "海外映射",
        "风险催化",
        "产品催化",
        "产业催化",
    ]
    for item in priority:
        if item in catalysts:
            return item
    return catalysts[0] if catalysts else "产业催化"


def group_catalysts(items: list[NewsItem]) -> dict[str, list[NewsItem]]:
    """每条资讯只归入优先级最高的一个催化桶，避免同一标题反复出现。"""
    buckets: dict[str, list[NewsItem]] = {
        "政策催化": [],
        "风险催化": [],
        "订单/业绩催化": [],
        "价格/供需催化": [],
        "技术/产品催化": [],
        "海外映射": [],
    }

    def primary_bucket(item: NewsItem) -> str | None:
        catalysts = set(item.catalyst_types)
        if item.policy_department or item.category == "policy":
            return "政策催化"
        if "风险催化" in catalysts:
            return "风险催化"
        if catalysts & {"订单催化", "业绩催化", "扩产催化"}:
            return "订单/业绩催化"
        if "价格催化" in catalysts:
            return "价格/供需催化"
        if catalysts & {"技术突破", "产品催化"}:
            return "技术/产品催化"
        if "海外映射" in catalysts or item.category in {"global_ai", "ai_infrastructure"}:
            return "海外映射"
        return None

    for item in items:
        key = primary_bucket(item)
        if key and len(buckets[key]) < 3:
            buckets[key].append(item)

    return {key: values for key, values in buckets.items() if values}


def summarize_catalysts(items: list[NewsItem]) -> dict[str, list[str]]:
    """Title-only form retained for consumers of earlier reports."""
    return {label: [item.title for item in entries] for label, entries in group_catalysts(items).items()}
