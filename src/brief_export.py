"""把当日报告导出成投研工作台能读的 brief.json。

工作台（YYY-Candle）是纯静态单文件，没有后端，只能读**同源**的东西 ——
所以融合方式就一条：这里把同一份数据多写一份到工作台仓库的 docs/brief.json，
与它的 index.html 同目录。同源意味着不涉及 CORS，也不需要代理或密钥。

字段契约见工作台仓库的 docs/brief.sample.json。要点：**所有字段都是可选的**，
工作台「有什么画什么」，缺一节就少一节。所以这边加字段不会撑坏那边，
那边改渲染也不会反过来要求这边同步 —— 两个项目可以各自演进。

这个模块只写文件，不碰 git。要让内容真的出现在线上，还需要把工作台仓库
提交并推送一次（Cloudflare Pages 会自动重新部署）——那是一次对外发布，
不该由每日邮件任务顺手替人做主，所以留给调用方显式执行。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# 邮件里的评级用中文词，直接透传给工作台，不在这里翻译成分数——
# 那属于展示口径，改了会让两边对不上账
_LEVEL_BY_RATING = {
    "强": "good",
    "偏强": "good",
    "中性": "",
    "偏弱": "warning",
    "弱": "warning",
}

# 技术信号 → 工作台的色带等级。只分「好/需要注意」两档，
# 再细的分级在邮件里，工作台这一页是导读不是全文
_TECH_GROUPS = [
    ("new_high", "20日新高", "good"),
    ("cross_up", "上穿20日线", "good"),
    ("streak_up", "连涨", "good"),
    ("new_low", "20日新低", "warning"),
    ("cross_down", "跌破20日线", "warning"),
    ("streak_down", "连跌", "warning"),
]


def workbench_code(ticker: str) -> str:
    """`300308.SZ` → `sz300308`。工作台按前缀区分市场，认不出来的返回空串。

    港股在工作台里是 `hk00700`，但本项目的关注池目前只有 A 股与美股，
    美股工作台还不支持 —— 所以这里只转 A 股，其余一律不给代码，
    让工作台把它当成「只有名字的一条提示」照常显示。
    """
    raw = str(ticker or "").strip().upper()
    if "." not in raw:
        return ""
    code, _, market = raw.partition(".")
    if not code.isdigit() or len(code) != 6:
        return ""
    if market == "SH":
        return "sh" + code
    if market == "SZ":
        return "sz" + code
    if market == "BJ":
        return "bj" + code
    return ""


def _name_to_code(*configs: dict[str, Any]) -> dict[str, str]:
    """从各份配置里收集 名称 → 工作台代码。技术信号只带名字，得靠这张表补代码。"""
    table: dict[str, str] = {}

    def take(entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        name = str(entry.get("name") or "").strip()
        code = workbench_code(entry.get("ticker", ""))
        if name and code:
            table.setdefault(name, code)

    for config in configs:
        if not isinstance(config, dict):
            continue
        for entry in config.get("stocks") or []:
            take(entry)
        for sector in (config.get("sectors") or {}).values():
            if not isinstance(sector, dict):
                continue
            for key in ("cn_stocks", "us_stocks"):
                for entry in sector.get(key) or []:
                    take(entry)
    return table


def _sections(report: dict[str, Any]) -> list[dict[str, Any]]:
    """盘前导读 + 风险提示。正文各小节留在邮件里，工作台这一页只做导读。"""
    sections: list[dict[str, Any]] = []

    briefing = [row for row in (report.get("briefing") or []) if isinstance(row, dict)]
    if briefing:
        sections.append(
            {
                "id": "briefing",
                "title": "盘前导读",
                "items": [
                    {
                        "tag": str(row.get("label") or ""),
                        "text": str(row.get("text") or ""),
                        # 「风险」类条目给个警示色带，其余保持中性 ——
                        # 一屏全是彩条等于没有重点
                        "level": "warning" if "风险" in str(row.get("label") or "") else "",
                    }
                    for row in briefing
                    if row.get("text")
                ],
            }
        )

    risks = [str(tip) for tip in (report.get("risk_tips") or []) if str(tip).strip()]
    if risks:
        sections.append(
            {
                "id": "risks",
                "title": "风险提示",
                "items": [{"tag": "风险", "text": tip, "level": "warning"} for tip in risks],
            }
        )
    return sections


def _sectors(report: dict[str, Any]) -> list[dict[str, Any]]:
    """板块作战地图。工作台要的是数字，这里给的却是渲染好的文本（"+3.21%"、
    "18.4亿"）——因为邮件那侧的口径与配色都建在这些文本上，重新解析回数字
    只会多出一处可能对不上的地方。工作台的 chg/flow 允许非数字，会自动留空。"""
    rows = []
    for row in report.get("sector_matrix") or []:
        if not isinstance(row, dict):
            continue
        rating = str(row.get("rating") or "")
        rows.append(
            {
                "name": str(row.get("name") or ""),
                "rating": rating,
                "chgText": str(row.get("pct_text") or ""),
                "flowText": str(row.get("flow_text") or ""),
                "level": _LEVEL_BY_RATING.get(rating, ""),
            }
        )
    return rows


def _stocks(report: dict[str, Any], code_table: dict[str, str]) -> list[dict[str, Any]]:
    """技术信号雷达点到的个股。带上工作台代码，那边就能一键跳评分卡或即时测算。"""
    tech = report.get("technicals") or {}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key, label, level in _TECH_GROUPS:
        for entry in tech.get(key) or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            if not name or name in seen:
                continue
            seen.add(name)
            note = str(entry.get("note") or "")
            out.append(
                {
                    "code": code_table.get(name, ""),
                    "name": name,
                    "text": f"{label}{('· ' + note) if note else ''}".strip(),
                    "level": level,
                }
            )
    return out


def build_brief_payload(
    report: dict[str, Any],
    *,
    generated_at: str,
    configs: tuple[dict[str, Any], ...] = (),
) -> dict[str, Any]:
    code_table = _name_to_code(*configs)
    sources = sorted({
        str(item.get("source") or "").strip()
        for item in (report.get("items") or [])
        if isinstance(item, dict) and str(item.get("source") or "").strip()
    })
    return {
        "date": str(report.get("report_date") or ""),
        "generatedAt": generated_at,
        "title": str(report.get("title") or "AI产业链盘前情报"),
        "headline": str(report.get("one_line_conclusion") or ""),
        "sections": _sections(report),
        "sectors": _sectors(report),
        "stocks": _stocks(report, code_table),
        "sources": sources,
    }


def write_brief_json(payload: dict[str, Any], target: str | Path) -> Path:
    """写到工作台仓库的 docs/brief.json。目标目录不存在就跳过并抛错 ——
    静默不写会让工作台那边一直显示「还没有今天的晨报」，而没人知道为什么。"""
    path = Path(target)
    if path.is_dir():
        path = path / "brief.json"
    if not path.parent.is_dir():
        raise FileNotFoundError(f"工作台目录不存在：{path.parent}")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path
