"""韩国股市要闻：抓取韩国主流财经媒体 RSS，按盘面影响力排序后译成中文。

刻意不走主采集管线：主管线的关键词打分是围绕"中国AI产业链"设计的，
韩国宏观/个股新闻会被直接过滤掉。这里用独立的韩股口径打分。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import feedparser
import requests

from .translator import translate_batch
from .utils import clean_text, is_recent, normalize_url, parse_datetime, sanitize_error


REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    )
}

# (展示标签, 排序权重, 打标签特异度)
#
# 两个权重要分开：排序权重反映"这条对盘面多重要"，特异度反映"命中这个词
# 有多能说明文章主题"。반도체 / AI 这类词几乎出现在所有韩国科技稿里，
# 属于背景噪音；세액공제 / 인수 这类事件词才真正定性，所以特异度更高。
TOPIC_LABELS = {
    "macro": ("宏观资金", 6, 6),
    "semi": ("半导体", 6, 4),
    "ai": ("AI算力", 5, 3),
    "corp": ("公司事件", 4, 6),
    "policy": ("政策监管", 4, 7),
    "sector": ("板块题材", 3, 3),
}
TOPIC_COLORS = {
    "macro": "#1a56db",
    "semi": "#b4231a",
    "ai": "#8a4bd3",
    "corp": "#0f7b6c",
    "policy": "#9a6b15",
    "sector": "#5b6b84",
}


def build_kr_news(config: dict[str, Any], now: datetime) -> dict[str, Any]:
    """返回韩股要闻模块。全部失败时降级为空列表，不抛异常。"""
    news_config = config.get("news") or {}
    max_items = int(news_config.get("max_items") or 6)
    per_feed_cap = int(news_config.get("per_feed_cap") or 25)
    window_hours = int(news_config.get("window_hours") or 30)

    priority = normalize_priority(news_config.get("priority_keywords") or {})
    noise = [str(word).lower() for word in news_config.get("noise_keywords") or []]

    collected: list[dict[str, Any]] = []
    notes: list[str] = []
    session = requests.Session()
    session.headers.update(REQUEST_HEADERS)

    for feed in news_config.get("feeds") or []:
        if not isinstance(feed, dict) or not feed.get("url"):
            continue
        try:
            collected.extend(
                fetch_feed(session, feed, now, window_hours, per_feed_cap, priority, noise)
            )
        except Exception as exc:
            notes.append(f"{feed.get('name', '未知源')}：{sanitize_error(exc)}")

    ranked = rank_and_dedupe(collected, max_items)
    warnings = translate_entries(ranked)
    notes.extend(warnings)

    translated_count = sum(1 for item in ranked if item.get("title_translated"))
    return {
        "data_available": bool(ranked),
        "items": ranked,
        # 模板据此决定要不要写"已译为中文"——翻译没成功就不能这么标
        "all_translated": bool(ranked) and translated_count == len(ranked),
        "any_translated": translated_count > 0,
        "translated_count": translated_count,
        "notes": notes,
        "notice": build_notice(ranked, notes, translated_count),
    }


def normalize_priority(raw: dict[str, Any]) -> dict[str, list[str]]:
    priority: dict[str, list[str]] = {}
    for topic, words in raw.items():
        if isinstance(words, list):
            priority[str(topic)] = [str(word).lower() for word in words if word]
    return priority


def fetch_feed(
    session: requests.Session,
    feed: dict[str, Any],
    now: datetime,
    window_hours: int,
    per_feed_cap: int,
    priority: dict[str, list[str]],
    noise: list[str],
) -> list[dict[str, Any]]:
    response = session.get(str(feed["url"]), timeout=15)
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    if not parsed.entries:
        raise RuntimeError("RSS 未返回条目")

    source_name = str(feed.get("name") or "韩国媒体")
    weight = int(feed.get("weight") or 1)
    items: list[dict[str, Any]] = []

    for entry in parsed.entries[:per_feed_cap]:
        title = clean_text(entry.get("title") or "", 160)
        url = normalize_url(entry.get("link") or "")
        if not title or not url:
            continue

        published = parse_datetime(
            getattr(entry, "published_parsed", None)
            or getattr(entry, "updated_parsed", None)
            or entry.get("published")
            or entry.get("updated")
        )
        if not is_recent(published, now, window_hours):
            continue

        summary = clean_text(entry.get("summary") or entry.get("description") or "", 150)
        haystack = f"{title} {summary}".lower()
        if any(word in haystack for word in noise):
            continue

        # 按"命中词数 × 主题权重"定主题：只按权重挑会让所有沾边 AI/반도체 的稿子
        # 都被打成半导体，标签就失去了区分度。
        hits = {
            topic: sum(1 for word in words if word in haystack)
            for topic, words in priority.items()
        }
        topics = [topic for topic, count in hits.items() if count]
        if not topics:
            continue

        score = weight + sum(TOPIC_LABELS.get(topic, ("", 1, 1))[1] for topic in topics)
        primary = max(topics, key=lambda topic: hits[topic] * TOPIC_LABELS.get(topic, ("", 1, 1))[2])

        items.append(
            {
                "title_kr": title,
                "title": title,
                "summary_kr": summary,
                "summary": summary,
                "url": url,
                "source": source_name,
                "published": published.strftime("%m-%d %H:%M") if published else "",
                "published_sort": published.timestamp() if published else 0.0,
                "topics": topics,
                "topic": primary,
                "topic_label": TOPIC_LABELS.get(primary, ("其他", 1, 1))[0],
                "topic_color": TOPIC_COLORS.get(primary, "#5b6b84"),
                "score": score,
            }
        )
    return items


def rank_and_dedupe(items: list[dict[str, Any]], max_items: int) -> list[dict[str, Any]]:
    """按打分排序，去掉标题高度重合的转载稿，并限制单一来源的占比。"""
    items.sort(key=lambda item: (item["score"], item["published_sort"]), reverse=True)

    selected: list[dict[str, Any]] = []
    signatures: list[set[str]] = []
    per_source: dict[str, int] = {}
    # 单源不超过三分之一，保证一屏要闻至少来自三家媒体
    source_cap = max(2, max_items // 3)

    for item in items:
        if per_source.get(item["source"], 0) >= source_cap:
            continue
        tokens = {token for token in item["title_kr"].split() if len(token) >= 2}
        if any(overlap_ratio(tokens, existing) >= 0.6 for existing in signatures):
            continue
        selected.append(item)
        signatures.append(tokens)
        per_source[item["source"]] = per_source.get(item["source"], 0) + 1
        if len(selected) >= max_items:
            break
    return selected


def overlap_ratio(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def translate_entries(items: list[dict[str, Any]]) -> list[str]:
    """标题和摘要一起送翻译，命中缓存后实际请求量很小。"""
    if not items:
        return []

    pending: list[tuple[dict[str, Any], str]] = []
    texts: list[str] = []
    for item in items:
        for field, source_field in (("title", "title_kr"), ("summary", "summary_kr")):
            value = item.get(source_field) or ""
            if value:
                pending.append((item, field))
                texts.append(value)

    translated, warning = translate_batch(texts, source_lang="ko")
    # translate_batch 失败位置返回空串，不会回吐韩文，所以非空即为真译文
    for (item, field), result in zip(pending, translated):
        result = clean_text(result, 150)
        if result:
            item[field] = result

    for item in items:
        item["title_translated"] = item["title"] != item["title_kr"]

    untranslated = sum(1 for item in items if not item["title_translated"])
    warnings = [warning] if warning else []
    if untranslated:
        warnings.append(f"{untranslated} 条韩文标题未能翻译，已保留原文。")
    return warnings


def build_notice(items: list[dict[str, Any]], notes: list[str], translated_count: int = 0) -> str:
    """不写条数：实际展示条数由邮件体积预算在渲染时决定，写死会对不上。"""
    if not items:
        return "本次未取到符合条件的韩国股市要闻，请以韩国媒体原文为准。"
    sources = sorted({item["source"] for item in items})
    text = f"来源：{'、'.join(sources)}。"
    failed = len(items) - translated_count
    if translated_count and not failed:
        text += "标题与摘要由机器翻译自韩文原文，点击标题可查看原文核验。"
    elif failed:
        # 如实说明：谎称已翻译比不翻译更糟
        text += (
            f"本次翻译接口不可用，{failed} 条保留韩文原文"
            f"{f'（{translated_count} 条已译出）' if translated_count else ''}，"
            "点击标题可查看原文。"
        )
    if notes:
        text += f"（{len(notes)} 项来源或翻译告警）"
    return text
