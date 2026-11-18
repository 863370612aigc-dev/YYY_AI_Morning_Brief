from __future__ import annotations

import hashlib
import html
import json
import os
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urlsplit
from zoneinfo import ZoneInfo

import yaml
from bs4 import BeautifulSoup
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
TEMPLATE_DIR = PROJECT_ROOT / "templates"


def load_environment() -> None:
    # override=True：本地 .env 优先于 shell 里可能残留的旧环境变量
    # （例如系统里遗留的过期 SMTP_PASSWORD 会静默覆盖 .env，导致登录失败）。
    # GitHub Actions 无 .env 文件，此调用为空操作，Secrets 注入的环境变量照常生效。
    load_dotenv(PROJECT_ROOT / ".env", override=True)


def ensure_data_files() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for path in (DATA_DIR / "seen_items.json", DATA_DIR / "run_logs.json"):
        if not path.exists():
            write_json(path, [])


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def now_in_timezone(timezone_name: str) -> datetime:
    return datetime.now(ZoneInfo(timezone_name))


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file) or {}
    if not isinstance(data, dict):
        return {}
    return data


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return default


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")


def append_run_log(entry: dict[str, Any]) -> None:
    path = DATA_DIR / "run_logs.json"
    logs = read_json(path, [])
    if not isinstance(logs, list):
        logs = []
    logs.append(entry)
    write_json(path, logs[-120:])


def strip_html(value: str) -> str:
    soup = BeautifulSoup(value or "", "html.parser")
    text = soup.get_text(" ", strip=True)
    return " ".join(html.unescape(text).split())


def clean_text(value: str, limit: int | None = None) -> str:
    text = strip_html(value)
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if hasattr(value, "tm_year"):
        return datetime(*value[:6], tzinfo=ZoneInfo("UTC"))
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = parsedate_to_datetime(text)
        return parsed
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_recent(dt: datetime | None, now: datetime, hours: int) -> bool:
    if dt is None:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=now.tzinfo)
    else:
        dt = dt.astimezone(now.tzinfo)
    return timedelta(0) <= now - dt <= timedelta(hours=hours)


def normalize_url(url: str) -> str:
    clean_url, _ = urldefrag((url or "").strip())
    return clean_url


def http_url(value: Any) -> str:
    """Return the original clickable URL, preserving the article path, query and fragment."""
    url = str(value or "").strip()
    if not url or any(char.isspace() or ord(char) < 32 for char in url):
        return ""
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            _ = parts.port  # Reject invalid ports along with malformed bracketed hosts.
            return url
    except ValueError:
        pass
    return ""


def keyword_in_text(keyword: str, text_lower: str) -> bool:
    """英文短关键词按词边界匹配，避免 MU 命中 community、AI 命中 email 这类误报。"""
    token = str(keyword or "").strip().lower()
    if not token:
        return False
    if token.isascii() and len(token) <= 4:
        pattern = rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])"
        return re.search(pattern, text_lower) is not None
    return token in text_lower


def stable_hash(*parts: str) -> str:
    joined = "|".join(part.strip().lower() for part in parts if part)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]


def sanitize_error(error: Exception | str) -> str:
    text = str(error)
    for key_name in ("SMTP_PASSWORD", "LLM_API_KEY"):
        secret = os.getenv(key_name)
        if secret:
            text = text.replace(secret, "***")
    return clean_text(text, 500)
