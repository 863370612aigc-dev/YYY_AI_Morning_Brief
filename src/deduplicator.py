from __future__ import annotations

from datetime import datetime, timedelta

from .normalizer import NewsItem
from .utils import DATA_DIR, read_json, stable_hash, write_json


SEEN_PATH = DATA_DIR / "seen_items.json"


def dedupe_items(items: list[NewsItem], now: datetime) -> tuple[list[NewsItem], int]:
    seen_records = load_seen(now)
    seen_ids = {record["id"] for record in seen_records if isinstance(record, dict) and record.get("id")}
    batch_ids: set[str] = set()
    result: list[NewsItem] = []

    for item in items:
        item_ids = item_identity_set(item)
        if seen_ids.intersection(item_ids) or batch_ids.intersection(item_ids):
            continue
        batch_ids.update(item_ids)
        result.append(item)

    return result, len(items) - len(result)


def dedupe_current_batch(items: list[NewsItem]) -> tuple[list[NewsItem], int]:
    batch_ids: set[str] = set()
    result: list[NewsItem] = []
    for item in items:
        item_ids = item_identity_set(item)
        if batch_ids.intersection(item_ids):
            continue
        batch_ids.update(item_ids)
        result.append(item)
    return result, len(items) - len(result)


def mark_seen(items: list[NewsItem], now: datetime) -> None:
    records = load_seen(now)
    for item in items:
        primary_id = stable_hash(item.url or item.title)
        records.append(
            {
                "id": primary_id,
                "url": item.url,
                "title": item.title,
                "source": item.source,
                "sent_at": now.isoformat(),
            }
        )
        records.append(
            {
                "id": stable_hash(item.source, normalize_title(item.title)),
                "url": item.url,
                "title": item.title,
                "source": item.source,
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


def normalize_title(title: str) -> str:
    return "".join(char.lower() for char in title if char.isalnum() or "\u4e00" <= char <= "\u9fff")
