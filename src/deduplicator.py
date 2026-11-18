from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from .news_events import event_keys
from .normalizer import NewsItem
from .utils import DATA_DIR, read_json, stable_hash, write_json


SEEN_PATH = DATA_DIR / "seen_items.json"


def dedupe_items(items: list[NewsItem], now: datetime) -> tuple[list[NewsItem], int]:
    seen_records = load_seen(now)
    # Keep the historical URL/title identities and support old id-only records.
    # This stays an O(n) index over the retained seven-day log; event merging is
    # only applied to otherwise-unseen items in the current batch.
    seen_ids = {
        str(record.get("id"))
        for record in seen_records
        if isinstance(record, dict) and record.get("id")
    }
    return _dedupe_batch(items, seen_ids)


def dedupe_current_batch(items: list[NewsItem]) -> tuple[list[NewsItem], int]:
    return _dedupe_batch(items, set())


def _dedupe_batch(items: list[NewsItem], seen_ids: set[str]) -> tuple[list[NewsItem], int]:
    # Items arrive ranked. Keep the first copy, index only its own event keys so
    # that a loosely related third story cannot bridge two distinct events.
    by_event: dict[tuple[str, ...], list[int]] = {}
    result: list[NewsItem] = []
    for item in items:
        if seen_ids.intersection(item_identity_set(item)):
            continue
        keys = event_keys(item)
        source = item.source.casefold()
        matches = {i for key in keys for i in by_event.get(key, ()) if result[i].source.casefold() != source}
        if len(matches) == 1:
            index = matches.pop()
            result[index] = _merge_items(result[index], item)
        else:
            for key in keys:
                by_event.setdefault(key, []).append(len(result))
            result.append(item)
        seen_ids.update(_all_identity_set(item))
    return result, len(items) - len(result)


def mark_seen(items: list[NewsItem], now: datetime) -> None:
    records = load_seen(now)
    for item in items:
        for source, title, url in _reporting_sources(item):
            records.append(
                {
                    "id": stable_hash(url or title),
                    "url": url,
                    "title": title,
                    "source": source,
                    "sent_at": now.isoformat(),
                }
            )
            records.append(
                {
                    "id": stable_hash(source, normalize_title(title)),
                    "url": url,
                    "title": title,
                    "source": source,
                    "sent_at": now.isoformat(),
                }
            )
    write_json(SEEN_PATH, records[-1000:])


def load_seen(now: datetime) -> list[dict[str, str]]:
    raw = read_json(SEEN_PATH, [])
    if not isinstance(raw, list):
        raw = []
    cutoff = now - timedelta(days=7)
    kept: list[dict[str, str]] = []
    for record in raw:
        if not isinstance(record, dict):
            continue
        sent_at = str(record.get("sent_at") or "")
        try:
            sent_dt = datetime.fromisoformat(sent_at)
        except ValueError:
            kept.append(record)
            continue
        if sent_dt.tzinfo is None:
            sent_dt = sent_dt.replace(tzinfo=now.tzinfo)
        if sent_dt >= cutoff:
            kept.append(record)
    return kept


def item_identity_set(item: NewsItem) -> set[str]:
    return {
        stable_hash(item.url or item.title),
        stable_hash(item.source, normalize_title(item.title)),
    }


def _reporting_sources(item: NewsItem) -> list[tuple[str, str, str]]:
    sources = [(item.source, item.title, item.url)]
    for related in item.related_sources:
        if not isinstance(related, dict):
            continue
        source = str(related.get("source") or "").strip()
        title = str(related.get("title") or "").strip()
        url = str(related.get("url") or "").strip()
        if source and title and url:
            sources.append((source, title, url))
    return sources


def _all_identity_set(item: NewsItem) -> set[str]:
    identities: set[str] = set()
    for source, title, url in _reporting_sources(item):
        identities.add(stable_hash(url or title))
        identities.add(stable_hash(source, normalize_title(title)))
    return identities


def _merge_items(primary: NewsItem, secondary: NewsItem) -> NewsItem:
    related = list(primary.related_sources)
    existing_keys = {
        (entry.get("source"), entry.get("title"), entry.get("url"))
        for entry in related
        if isinstance(entry, dict)
    }
    primary_key = (primary.source, primary.title, primary.url)
    for source, title, url in _reporting_sources(secondary):
        key = (source, title, url)
        if key != primary_key and key not in existing_keys:
            related.append({"source": source, "title": title, "url": url})
            existing_keys.add(key)
    return replace(primary, related_sources=related)


def normalize_title(title: str) -> str:
    return "".join(char.lower() for char in title if char.isalnum() or "\u4e00" <= char <= "\u9fff")
