from __future__ import annotations

import time
from datetime import datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup

from .normalizer import NewsItem, normalize_item
from .utils import clean_text, is_recent, normalize_url, parse_datetime, sanitize_error


USER_AGENT = (
    "AI-Morning-Brief-MVP/1.0 "
    "(public RSS/page title collection; contact: configured by repository owner)"
)


def flatten_sources(config: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for group_name, entries in config.items():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if not entry.get("url") or not entry.get("name"):
                continue
            normalized = dict(entry)
            normalized["group"] = group_name
            sources.append(normalized)
    return sources


def collect_sources(
    sources: list[dict[str, Any]],
    now: datetime,
    max_items: int,
    window_hours: int,
) -> tuple[list[NewsItem], list[str]]:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    collected: list[NewsItem] = []
    errors: list[str] = []

    # 关键约束：必须完整遍历所有数据源（中文政策源在后面时尤其重要），
    # 单源用 max_items 限流，全局上限只作为最后的安全阀。
    for source in sources:
        try:
            per_source_cap = int(source.get("max_items") or 12)
            raw_items = collect_one_source(session, source, now, window_hours)
            added = 0
            for raw in raw_items:
                if added >= per_source_cap:
                    break
                item = normalize_item(raw, now)
                if item.title and item.url:
                    collected.append(item)
                    added += 1
        except Exception as exc:
            errors.append(f"{source.get('name', 'Unknown')}: {sanitize_error(exc)}")
        if len(collected) >= max_items:
            break

    return collected, errors


def collect_one_source(
    session: requests.Session,
    source: dict[str, Any],
    now: datetime,
    window_hours: int,
) -> list[dict[str, Any]]:
    if source.get("type") == "sina_7x24":
        return parse_sina_feed(session, source, now, window_hours)
    url = str(source["url"])
    content, final_url = fetch_url(session, url)
    feed = feedparser.parse(content)
    if feed.entries:
        return parse_feed_entries(feed.entries, source, now, window_hours)
    discovered = discover_feed_url(content, final_url)
    if discovered and discovered != final_url:
        feed_content, _ = fetch_url(session, discovered)
        discovered_feed = feedparser.parse(feed_content)
        if discovered_feed.entries:
            return parse_feed_entries(discovered_feed.entries, source, now, window_hours)
    return parse_public_page(content, final_url, source)


def fetch_url(session: requests.Session, url: str) -> tuple[bytes, str]:
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = session.get(url, timeout=15, allow_redirects=True)
            response.raise_for_status()
            if not response.encoding or response.encoding.lower() == "iso-8859-1":
                response.encoding = response.apparent_encoding
            return response.text.encode("utf-8", errors="ignore"), response.url
        except requests.RequestException as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(1.5)
    raise RuntimeError(last_error or f"Failed to fetch {url}")


def parse_feed_entries(
    entries: list[Any],
    source: dict[str, Any],
    now: datetime,
    window_hours: int,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in entries[:40]:
        published_dt = parse_datetime(
            getattr(entry, "published_parsed", None)
            or getattr(entry, "updated_parsed", None)
            or entry.get("published")
            or entry.get("updated")
        )
        if not is_recent(published_dt, now, window_hours):
            continue
        url = normalize_url(entry.get("link") or "")
        title = clean_text(entry.get("title") or "", 180)
        summary = clean_text(entry.get("summary") or entry.get("description") or "", 320)
        if not title or not url:
            continue
        items.append(
            {
                "title": title,
                "url": url,
                "source": source["name"],
                "published_at": published_dt.isoformat() if published_dt else None,
                "summary_raw": summary,
                "category": source.get("category", "global_ai"),
            }
        )
    return items


def parse_public_page(
    content: bytes,
    final_url: str,
    source: dict[str, Any],
) -> list[dict[str, Any]]:
    soup = BeautifulSoup(content, "html.parser")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for link in soup.find_all("a", href=True):
        title = clean_text(link.get_text(" ", strip=True), 160)
        title = title.replace("(opens in a new window)", "").strip()
        if should_skip_page_title(title):
            continue
        href = normalize_url(urljoin(final_url, link["href"]))
        if href.rstrip("/") == final_url.rstrip("/"):
            continue
        if href in seen or not href.startswith(("http://", "https://")):
            continue
        if should_skip_page_url(href):
            continue
        seen.add(href)
        items.append(
            {
                "title": title,
                "url": href,
                "source": source["name"],
                "published_at": None,
                "summary_raw": "",
                "category": source.get("category", "global_ai"),
            }
        )
        if len(items) >= 12:
            break

    return items


def parse_sina_feed(
    session: requests.Session,
    source: dict[str, Any],
    now: datetime,
    window_hours: int,
) -> list[dict[str, Any]]:
    """新浪财经7x24快讯 JSON 接口（zhibo_id=152 全球财经）。"""
    import json as json_module
    from zoneinfo import ZoneInfo

    items: list[dict[str, Any]] = []
    for page in (1, 2):
        response = session.get(
            "https://zhibo.sina.com.cn/api/zhibo/feed",
            params={"page": str(page), "page_size": "30", "zhibo_id": "152", "tag_id": "0", "dire": "f", "dpc": "1"},
            timeout=12,
        )
        response.raise_for_status()
        feed = (((response.json().get("result") or {}).get("data")) or {}).get("feed") or {}
        for entry in feed.get("list") or []:
            if not isinstance(entry, dict):
                continue
            text = clean_text(str(entry.get("rich_text") or ""), 400)
            if len(text) < 10:
                continue
            published = None
            try:
                published = datetime.strptime(
                    str(entry.get("create_time") or ""), "%Y-%m-%d %H:%M:%S"
                ).replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            except ValueError:
                pass
            if not is_recent(published, now, window_hours):
                continue
            # 快讯常见格式：【标题】正文
            if text.startswith("【") and "】" in text:
                title, _, summary = text.partition("】")
                title = title.lstrip("【")
            else:
                title, summary = text[:60], text
            url = ""
            try:
                ext = json_module.loads(str(entry.get("ext") or "{}"))
                url = normalize_url(str(ext.get("docurl") or ""))
            except (ValueError, TypeError):
                pass
            if not url:
                url = f"https://finance.sina.com.cn/7x24/#id={entry.get('id')}"
            items.append(
                {
                    "title": clean_text(title, 120),
                    "url": url,
                    "source": source["name"],
                    "published_at": published.isoformat() if published else None,
                    "summary_raw": clean_text(summary, 320),
                    "category": source.get("category", "market"),
                }
            )
    return items


def discover_feed_url(content: bytes, final_url: str) -> str | None:
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup.find_all("link", href=True):
        rel = " ".join(tag.get("rel") or []).lower()
        tag_type = str(tag.get("type") or "").lower()
        if "alternate" not in rel:
            continue
        if "rss" in tag_type or "atom" in tag_type or "xml" in tag_type:
            return normalize_url(urljoin(final_url, tag["href"]))
    return None


def should_skip_page_title(title: str) -> bool:
    lowered = title.lower()
    generic_titles = {
        "research",
        "business",
        "developers",
        "engineering",
        "security",
        "global affairs",
        "ai adoption",
        "applied ai",
        "explore models",
        "skip to main content",
        "read more",
        "learn more",
        "home",
        "about",
        "contact",
        "products",
        "solutions",
        "support",
        "downloads",
        "documentation",
    }
    static_terms = (
        "specifications",
        "specification",
        "datasheet",
        "data sheet",
        "product brief",
        "product selector",
        "drivers and support",
        "download center",
        "support center",
        "documentation",
        "accelerator cards",
        "app store",
        "developer resources",
        "accessibility",
        "cookie",
        "privacy policy",
        "terms of use",
        "trademark",
        "sitemap",
        "无障碍",
        "网站地图",
        "使用条款",
        "隐私政策",
        "版权所有",
        "联系我们",
        "关于我们",
        "网上办事",
        "互动交流",
        "政府信息公开指南",
        "icp备",
        "公网安备",
        "客户端小程序",
        "微博、微信",
        "网站声明",
        "主办单位",
        "党课",
        "党员大会",
        "军衔",
        "会见",
        "现场会",
        "学习教育",
    )
    cjk_count = sum(1 for char in title if "一" <= char <= "鿿")
    min_length = 8 if cjk_count >= 4 else 12
    if len(title) < min_length or len(title) > 160:
        return True
    if lowered in generic_titles:
        return True
    if any(term in lowered for term in static_terms):
        return True
    if lowered.startswith(("skip to", "menu", "search", "subscribe", "sign in", "log in")):
        return True
    return False


def should_skip_page_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    static_path_parts = (
        "/products/",
        "/support/",
        "/download",
        "/drivers",
        "/documentation",
        "/solutions/",
        "/developer/resources",
        "/resources/developer",
        "/specifications",
        "/resources/product",
        "/privacy",
        "/terms",
        "/contact",
        "/login",
        "/search",
        "/site-notifications",
        "/accessibility",
        "/legal",
        "/sitemap",
        "/cookie",
    )
    return any(part in path for part in static_path_parts)
