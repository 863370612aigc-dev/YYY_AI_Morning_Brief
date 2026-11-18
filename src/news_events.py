"""跨来源事件匹配。只有明确的报道标题或主体、动作和具名对象一致才归并。"""
from __future__ import annotations

import re
import unicodedata

from .normalizer import NewsItem
from .utils import http_url


_ORGAN = re.compile(
    r"(?:设立|成立|组建|创建)(?:了)?[“「]?"
    r"(?P<object>[\w与及、·-]{2,48}?(?:委员会|工作组|研究中心|实验室|研究院))[”」]?[。！!]?$"
)
_DOCUMENT = re.compile(r"(?:发布|公布|印发)(?:了)?《(?P<object>[^《》]{4,80})》[。！!]?\s*$")
_MODEL = re.compile(
    r"(?:发布|推出)(?:了)?\s*(?=[a-z0-9 .+/-]*[0-9])"
    r"(?P<object>[a-z][a-z0-9 .+/-]{1,55}?(?:\s*(?:模型|芯片|处理器))?)[。！!]?$"
)
# “将每季度开会”是成立时披露的安排；实际开会或发布报告才构成另一进展。
_PENDING = re.compile(
    r"(?:拟|计划|考虑|将|可能|预计|有望|建议|提议|未|不|否认|暂缓|撤回|取消|再次|重新)"
    r"[^。！？；，,]{0,9}(?:成立|设立|组建|创建|发布|公布|印发|推出)"
)
_NEW_STEP = re.compile(
    r"首次(?:工作)?会议|首次(?:召开|举行|开会)|(?:召开|举行)(?:了)?(?:首场|首次|第一次|第二次)会议"
    r"|(?:已|刚刚|正式|昨日|今日)(?:召开|举行).{0,8}会议"
    r"|(?:发布|公布|审议|通过|提交).{0,6}(?:首份|年度|工作|调查)报告"
    r"|获批|撤销|撤回|改组|解散|换届|增补|更名|改名|修订|修正|否决|辟谣|(?:已|新|正式)任命"
    r"|(?:正式|开始)实施|正式生效|完成交割|启动调查|公布调查结果|开始供货|首次交付"
)
_ROUNDUP = re.compile(r"(?:今日|每日|本周|每周|盘前).{0,5}(?:速览|汇总|精选|早报|盘点)|最新进展|最新动态|持续更新")


def _normalized(text: str) -> str:
    # 保留小数点、加减号和型号标点，不能把 1.2 与 12 当成同一数值。
    return " ".join(unicodedata.normalize("NFKC", text or "").casefold().split()).strip()


def _action_key(title: str) -> tuple[str, str, str] | None:
    for family, pattern in (("formation", _ORGAN), ("publication", _DOCUMENT), ("model_release", _MODEL)):
        match = pattern.search(title)
        if not match:
            continue
        prefix = title[:match.start()].rstrip(" ：:，,。！？!；;")
        # “某某辞任后 英伟达首次重大调整！成立……”的主语留在最后一个分句。
        subject = re.split(r"[，,。！？!；;：:]|(?:之后|以后|后)\s+", prefix)[-1].strip()
        subject = re.sub(r"(?:董事会|正式|宣布|决定|首次重大调整|重大调整|首次)+$", "", subject).strip()
        subject = _normalized(subject)
        if not (2 <= len(subject) <= 50) or subject in {"公司", "集团", "该公司", "该集团", "董事会", "官方", "消息称"}:
            return None
        return family, subject, _normalized(match["object"])
    return None


def _evidence(item: NewsItem) -> set[str]:
    text = item.title + "。" + (item.summary_raw or "")
    return {match.group() for pattern in (_PENDING, _NEW_STEP) for match in pattern.finditer(text)}


def event_keys(item: NewsItem) -> list[tuple[str, ...]]:
    """Each key identifies a specific action. A topic alone never forms a key."""
    title = _normalized(item.title)
    if not http_url(item.url) or item.source.strip().casefold() in {"", "unknown"} or _ROUNDUP.search(title):
        return []
    evidence = _evidence(item)
    keys = [("headline", title, *sorted(evidence))] if len(title) >= 12 else []
    # 对不同措辞，任何提议、否定或追加进展都要求单列，不凭主题相似推断。
    action = None if evidence else _action_key(title)
    if action:
        keys.append(action)
    return keys
