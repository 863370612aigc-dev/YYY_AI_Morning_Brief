from __future__ import annotations

import time
from typing import Any

import requests

from .normalizer import NewsItem, detect_language
from .utils import clean_text, sanitize_error


EDGE_AUTH_URL = "https://edge.microsoft.com/translate/auth"
EDGE_TRANSLATE_URL = "https://api-edge.cognitive.microsofttranslator.com/translate"
GOOGLE_GTX_URL = "https://translate.googleapis.com/translate_a/single"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    )
}

_cache: dict[str, str] = {}
_edge_token: str | None = None
_edge_disabled = False


def translate_items_to_chinese(items: list[NewsItem]) -> list[str]:
    """把英文资讯的标题和摘要就地翻译为中文，返回过程告警列表。"""
    warnings: list[str] = []
    pending: list[tuple[NewsItem, str, str]] = []
    texts: list[str] = []
    for item in items:
        if item.language != "en":
            continue
        for field in ("title", "summary_raw"):
            value = getattr(item, field)
            if value and detect_language(value) == "en":
                pending.append((item, field, value))
                texts.append(value)

    if not texts:
        return warnings

    translated, warning = translate_batch(texts)
    if warning:
        warnings.append(warning)

    changed_items: set[int] = set()
    for (item, field, original), result in zip(pending, translated):
        result = clean_text(result, 400)
        if result and result != original and detect_language(result) == "zh":
            setattr(item, field, result)
            changed_items.add(id(item))
    for item in items:
        if id(item) in changed_items:
            item.translated = True
    return warnings


def translate_batch(
    texts: list[str], source_lang: str = "en", target_lang: str = "zh"
) -> tuple[list[str], str]:
    """按缓存去重后批量翻译，失败逐级降级：Edge -> Google -> 原文。

    source_lang 需要显式传入（英文资讯 en、韩股要闻 ko）：Edge 接口按 from 参数
    直译，源语言标错会得到乱七八糟的结果。
    target_lang 默认中文；韩股公司名在中译失败时会改取 en 罗马音。
    """
    results = list(texts)
    todo_indexes = []
    todo_texts = []
    for index, text in enumerate(texts):
        cached = _cache.get(f"{source_lang}>{target_lang}:{text}")
        if cached is not None:
            results[index] = cached
        else:
            todo_indexes.append(index)
            todo_texts.append(text)

    if not todo_texts:
        return results, ""

    warning = ""
    translated = try_edge_translate(todo_texts, source_lang, target_lang)
    if translated is None:
        translated, warning = try_google_translate(todo_texts, source_lang, target_lang)

    if translated:
        for index, text, result in zip(todo_indexes, todo_texts, translated):
            if result:
                _cache[f"{source_lang}>{target_lang}:{text}"] = result
                results[index] = result
    return results, warning


# Edge 与 Google 的语言代码写法不同，统一在这里映射
EDGE_TARGETS = {"zh": "zh-Hans", "en": "en"}
GOOGLE_TARGETS = {"zh": "zh-CN", "en": "en"}


def try_edge_translate(
    texts: list[str], source_lang: str = "en", target_lang: str = "zh"
) -> list[str] | None:
    global _edge_token, _edge_disabled
    if _edge_disabled:
        return None
    params = {
        "from": source_lang,
        "to": EDGE_TARGETS.get(target_lang, "zh-Hans"),
        "api-version": "3.0",
    }
    try:
        translated: list[str] = []
        for start in range(0, len(texts), 25):
            chunk = texts[start : start + 25]
            token = get_edge_token()
            response = requests.post(
                EDGE_TRANSLATE_URL,
                params=params,
                headers={
                    **REQUEST_HEADERS,
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=[{"Text": text[:1000]} for text in chunk],
                timeout=20,
            )
            if response.status_code == 401:
                _edge_token = None
                token = get_edge_token()
                response = requests.post(
                    EDGE_TRANSLATE_URL,
                    params=params,
                    headers={
                        **REQUEST_HEADERS,
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json=[{"Text": text[:1000]} for text in chunk],
                    timeout=20,
                )
            response.raise_for_status()
            payload = response.json()
            for entry in payload:
                translations = entry.get("translations") or []
                translated.append(str(translations[0].get("text") or "") if translations else "")
        return translated
    except Exception as exc:
        print(f"Edge translate unavailable: {sanitize_error(exc)}")
        _edge_disabled = True
        return None


def get_edge_token() -> str:
    global _edge_token
    if _edge_token:
        return _edge_token
    response = requests.get(EDGE_AUTH_URL, headers=REQUEST_HEADERS, timeout=10)
    response.raise_for_status()
    _edge_token = response.text.strip()
    return _edge_token


def try_google_translate(
    texts: list[str], source_lang: str = "en", target_lang: str = "zh"
) -> tuple[list[str] | None, str]:
    translated: list[str] = []
    failures = 0
    for text in texts:
        result = google_translate_one(text, source_lang, target_lang)
        if result:
            translated.append(result)
        else:
            translated.append("")
            failures += 1
            if failures >= 3:
                remaining = len(texts) - len(translated)
                translated.extend([""] * remaining)
                return translated, "翻译接口暂不可用，部分海外资讯保留英文原文。"
        time.sleep(0.25)
    warning = "翻译接口部分失败，个别海外资讯保留英文原文。" if failures else ""
    return translated, warning


def google_translate_one(text: str, source_lang: str = "en", target_lang: str = "zh") -> str:
    try:
        response = requests.get(
            GOOGLE_GTX_URL,
            params={
                "client": "gtx",
                "sl": source_lang or "auto",
                "tl": GOOGLE_TARGETS.get(target_lang, "zh-CN"),
                "dt": "t",
                "q": text[:1500],
            },
            headers=REQUEST_HEADERS,
            timeout=10,
        )
        response.raise_for_status()
        payload: Any = response.json()
        segments = payload[0] if isinstance(payload, list) and payload else []
        return "".join(str(segment[0]) for segment in segments if isinstance(segment, list) and segment and segment[0])
    except Exception:
        return ""
