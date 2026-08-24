from __future__ import annotations

import time
from typing import Any, Callable

import requests

from .normalizer import NewsItem, detect_language
from .utils import clean_text, sanitize_error


# 免费翻译端点会不打招呼地失效，必须多备几条并逐条校验结果：
#   - 微软 Edge 的 auth 端点 2026-08 起长期 404，已移除
#   - Google 的 client=gtx 参数被限流返回 429；改用 client=dict-chrome-ex 仍可用
# clients5 支持一次请求带多个 q，批量翻译走它最快。
CLIENTS5_URL = "https://clients5.google.com/translate_a/t"
GOOGLE_GTX_URL = "https://translate.googleapis.com/translate_a/single"
MYMEMORY_URL = "https://api.mymemory.translated.net/get"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0 Safari/537.36"
    )
}

GOOGLE_TARGETS = {"zh": "zh-CN", "en": "en"}
MYMEMORY_TARGETS = {"zh": "zh-CN", "en": "en"}

_cache: dict[str, str] = {}
# 某个 provider 整体失效后，本次运行内不再尝试，避免每条文本各自空等超时
_disabled: set[str] = set()


def has_hangul(text: str) -> bool:
    return any("가" <= char <= "힣" for char in text)


def has_han(text: str) -> bool:
    return any("一" <= char <= "鿿" for char in text)


def is_valid_translation(source: str, result: str, target_lang: str) -> bool:
    """校验译文是否真的完成了语言转换。

    这是整个翻译链的安全阀：免费端点失败时往往原样回吐原文，
    没有这道校验就会把"翻译失败"当成"翻译成功"——2026-08-24 那封邮件
    就是这么把 30 个韩文公司名标注成"机器翻译"发出去的。
    """
    result = (result or "").strip()
    if not result or result == source.strip():
        return False
    if target_lang == "zh":
        # 中文译文里不该再有谚文，且必须真的出现汉字（纯拉丁说明没译成中文）
        return has_han(result) and not has_hangul(result)
    if target_lang == "en":
        return not has_hangul(result) and not has_han(result)
    return True


def translate_batch(
    texts: list[str], source_lang: str = "en", target_lang: str = "zh"
) -> tuple[list[str], str]:
    """批量翻译，逐级降级 clients5 -> gtx -> MyMemory。

    **契约**：返回列表与入参等长；**翻译失败的位置返回空字符串，绝不回吐原文**。
    调用方据此判断该条到底译没译，不会再把原文误当译文。
    """
    results: list[str] = [""] * len(texts)
    todo_indexes: list[int] = []
    todo_texts: list[str] = []
    for index, text in enumerate(texts):
        cached = _cache.get(f"{source_lang}>{target_lang}:{text}")
        if cached is not None:
            results[index] = cached
        elif text and text.strip():
            todo_indexes.append(index)
            todo_texts.append(text)

    if not todo_texts:
        return results, ""

    pending = dict(zip(todo_indexes, todo_texts))
    providers: list[tuple[str, Callable[[list[str], str, str], list[str]]]] = [
        ("clients5", try_clients5),
        ("google-gtx", try_google_gtx),
        ("mymemory", try_mymemory),
    ]

    for name, provider in providers:
        if not pending or name in _disabled:
            continue
        indexes = list(pending)
        chunk_texts = [pending[index] for index in indexes]
        try:
            outputs = provider(chunk_texts, source_lang, target_lang)
        except Exception as exc:
            print(f"Translator {name} unavailable: {sanitize_error(exc)}")
            _disabled.add(name)
            continue
        for index, source, output in zip(indexes, chunk_texts, outputs):
            if is_valid_translation(source, output, target_lang):
                cleaned = output.strip()
                _cache[f"{source_lang}>{target_lang}:{source}"] = cleaned
                results[index] = cleaned
                pending.pop(index, None)

    if pending:
        names = "、".join(name for name, _ in providers)
        return results, f"翻译接口不可用，{len(pending)} 条内容保留原文（已依次尝试 {names}）。"
    return results, ""


def try_clients5(texts: list[str], source_lang: str, target_lang: str) -> list[str]:
    """clients5 支持一次请求带多个 q，是最省时的批量通道。"""
    translated: list[str] = []
    for start in range(0, len(texts), 20):
        chunk = texts[start : start + 20]
        params = [
            ("client", "dict-chrome-ex"),
            ("sl", source_lang),
            ("tl", GOOGLE_TARGETS.get(target_lang, "zh-CN")),
        ] + [("q", text[:1200]) for text in chunk]
        response = requests.get(CLIENTS5_URL, params=params, headers=REQUEST_HEADERS, timeout=20)
        response.raise_for_status()
        payload = response.json()
        # 只有一条时接口可能直接返回字符串而不是列表
        if isinstance(payload, str):
            payload = [payload]
        if not isinstance(payload, list) or len(payload) != len(chunk):
            raise RuntimeError("clients5 返回结构与请求条数不匹配")
        translated.extend(str(entry) for entry in payload)
        if start + 20 < len(texts):
            time.sleep(0.2)
    return translated


def try_google_gtx(texts: list[str], source_lang: str, target_lang: str) -> list[str]:
    """逐条走 gtx 端点。client 必须用 dict-chrome-ex，原来的 gtx 已被限流返回 429。"""
    translated: list[str] = []
    failures = 0
    for text in texts:
        try:
            response = requests.get(
                GOOGLE_GTX_URL,
                params={
                    "client": "dict-chrome-ex",
                    "sl": source_lang or "auto",
                    "tl": GOOGLE_TARGETS.get(target_lang, "zh-CN"),
                    "dt": "t",
                    "q": text[:1200],
                },
                headers=REQUEST_HEADERS,
                timeout=12,
            )
            response.raise_for_status()
            payload: Any = response.json()
            segments = payload[0] if isinstance(payload, list) and payload else []
            translated.append(
                "".join(
                    str(segment[0])
                    for segment in segments
                    if isinstance(segment, list) and segment and segment[0]
                )
            )
        except Exception:
            translated.append("")
            failures += 1
            if failures >= 3:
                # 连挂三条基本可判定整条通道不可用，不再逐条空等
                raise RuntimeError("连续 3 条失败")
        time.sleep(0.15)
    return translated


def try_mymemory(texts: list[str], source_lang: str, target_lang: str) -> list[str]:
    """最后兜底。免费额度有限、质量一般，只在前两条通道都挂掉时使用。"""
    translated: list[str] = []
    failures = 0
    for text in texts:
        try:
            response = requests.get(
                MYMEMORY_URL,
                params={
                    "q": text[:480],
                    "langpair": f"{source_lang}|{MYMEMORY_TARGETS.get(target_lang, 'zh-CN')}",
                },
                headers=REQUEST_HEADERS,
                timeout=15,
            )
            response.raise_for_status()
            data = response.json().get("responseData") or {}
            translated.append(str(data.get("translatedText") or ""))
        except Exception:
            translated.append("")
            failures += 1
            if failures >= 3:
                raise RuntimeError("连续 3 条失败")
        time.sleep(0.3)
    return translated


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

    translated, warning = translate_batch(texts, source_lang="en")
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
