"""投递监控：判断某天是否真的发出过邮件，并在漏发时发出告警。

背景：2026-08-07 出现过一次漏发——GitHub Actions 把当天两个 schedule 事件
全部静默丢弃（没有任何 run 记录，不是代码报错）。这种失败在 Actions 页面上
看不出异常，只有"什么都没发生"，所以必须靠独立的巡检兜底。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

from .email_sender import send_email
from .utils import DATA_DIR, read_json


def load_logs() -> list[dict[str, Any]]:
    logs = read_json(DATA_DIR / "run_logs.json", [])
    if not isinstance(logs, list):
        return []
    return [entry for entry in logs if isinstance(entry, dict)]


# 客户要的是"06:00 前后收到"。超过这个点才送达，等于当天盘前情报已经失去意义，
# 即使邮件最终发出去了也要告警——2026-08-07 就是延迟到 09:01 才送达。
ON_TIME_DEADLINE = "07:30"


def sent_on(report_date: str, logs: list[dict[str, Any]] | None = None) -> bool:
    """当天是否有正式日报的完整发信成功记录。"""
    return successful_entry(report_date, logs) is not None


def is_newsletter(entry: dict[str, Any]) -> bool:
    # 历史记录未区分测试和日报，保留原有成功判定，避免升级后重复投递。
    return entry.get("run_kind", "newsletter") == "newsletter" and not entry.get("dry_run")


def recipient_id(address: str) -> str:
    local, domain = address.rsplit("@", 1)
    return hashlib.sha256(f"{local}@{domain.lower()}".encode("utf-8")).hexdigest()


def recipient_history(report_date: str, logs: list[dict[str, Any]]) -> dict[str, str]:
    """合并当天正式日报的逐地址回执。显式重发的批次从独立的一组回执开始。"""
    receipts: dict[str, str] = {}
    for entry in logs:
        if entry.get("run_date") == report_date and is_newsletter(entry):
            if entry.get("delivery_restart"):
                receipts.clear()
            receipts.update(entry.get("recipient_outcomes", {}))
    return receipts


def receipt_summary(receipts: dict[str, str]) -> str:
    states = list(receipts.values())
    parts = [f"邮件服务器已接受 {states.count('accepted')} 个收件地址"]
    if "refused" in states:
        parts.append(f"明确拒收 {states.count('refused')} 个，可向这些地址单独补发")
    if "unknown" in states:
        parts.append(f"回执不确定 {states.count('unknown')} 个，已暂停向这些地址补发，请核对邮箱或服务商记录")
    return "，".join(parts) + "。"


def successful_entry(
    report_date: str, logs: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    for entry in logs if logs is not None else load_logs():
        if (
            entry.get("run_date") == report_date
            and entry.get("email_sent") is True
            and is_newsletter(entry)
        ):
            return entry
    return None


def delivery_time(entry: dict[str, Any]) -> str:
    """从日志取发信流程完成时刻 HH:MM；该时间不是收件箱到达回执。"""
    raw = str(entry.get("finished_at") or entry.get("started_at") or "")
    return raw[11:16] if len(raw) >= 16 else ""


def last_success_date(logs: list[dict[str, Any]] | None = None) -> str:
    dates = [
        str(entry.get("run_date") or "")
        for entry in (logs if logs is not None else load_logs())
        if entry.get("email_sent") is True and is_newsletter(entry)
    ]
    return max(dates) if dates else ""


def missed_dates(
    now: datetime, lookback_days: int = 14, logs: list[dict[str, Any]] | None = None
) -> list[str]:
    """回看最近 N 天，列出没有成功投递记录的日期（不含今天之前尚未开始记录的日期）。"""
    if logs is None:
        logs = load_logs()
    if not logs:
        return []
    first_logged = min(str(entry.get("run_date") or "9999-99-99") for entry in logs)
    missed: list[str] = []
    for offset in range(lookback_days, 0, -1):
        day = (now - timedelta(days=offset)).strftime("%Y-%m-%d")
        if day < first_logged:
            continue
        if not sent_on(day, logs):
            missed.append(day)
    return missed


def send_alert(subject: str, lines: list[str]) -> None:
    """告警使用相同的 SMTP 判定，调用方可报告告警发送失败。"""
    body_lines = "".join(
        f'<div style="padding:6px 0;font-size:14px;line-height:1.7;color:#3a4557;">· {line}</div>'
        for line in lines
    )
    html = (
        '<html><body style="margin:0;padding:24px;background:#f5f7fa;font-family:-apple-system,'
        "'PingFang SC','Microsoft YaHei',sans-serif;\">"
        '<div style="max-width:600px;margin:0 auto;background:#fff;border:1px solid #f0dfc0;'
        'border-radius:14px;padding:24px 28px;">'
        '<div style="font-size:17px;font-weight:800;color:#b4231a;">⚠ 盘前情报投递告警</div>'
        f'<div style="padding-top:14px;">{body_lines}</div>'
        '<div style="padding-top:18px;font-size:12px;color:#98a4b8;">'
        "本邮件由投递巡检自动发出，用于提示日报未成功发出或发信完成较晚。"
        "请结合当日运行记录和收件时间核查。</div></div></body></html>"
    )
    text = "盘前情报投递告警\n\n" + "\n".join(f"- {line}" for line in lines)
    outcomes = send_email(subject, html, text)
    if not outcomes or any(state != "accepted" for state in outcomes.values()):
        raise RuntimeError(f"告警邮件未获得全部收件地址的成功回执。{receipt_summary(outcomes)}")


def run_health_check(now: datetime, require_today: bool = True) -> tuple[bool, list[str]]:
    """巡检当天投递状态。返回 (是否健康, 诊断信息)。"""
    today = now.strftime("%Y-%m-%d")
    logs = load_logs()
    notes: list[str] = []
    healthy = True

    today_entry = successful_entry(today, logs)
    if require_today and today_entry is None:
        healthy = False
        receipts = recipient_history(today, logs)
        if receipts:
            notes.append(f"今天（{today}）日报发信尚未全部确认。{receipt_summary(receipts)}")
        else:
            notes.append(f"今天（{today}）没有任何成功投递记录。")
    elif today_entry is not None:
        sent_at = delivery_time(today_entry)
        if sent_at and sent_at > ON_TIME_DEADLINE:
            healthy = False
            notes.append(
                f"今天的日报延迟送达（按发信流程完成时间判断）：{sent_at}"
                f"（目标 06:00 前后，超过 {ON_TIME_DEADLINE} 即视为迟到）。"
                "邮件已成功发出，请核查自动任务的启动时间。"
                "备用定时触发可减少排队影响，实际收件时间仍以邮箱记录为准。"
            )
        elif sent_at:
            notes.append(f"今天的日报已于 {sent_at} 完成发信。")
        if any(entry.get("run_date") == today and entry.get("delivery_restart") for entry in logs):
            receipts = recipient_history(today, logs)
            if any(state != "accepted" for state in receipts.values()):
                healthy = False
                notes.append(f"当天首份日报已有完整记录，后续手动重发尚未全部确认。{receipt_summary(receipts)}")

    last = last_success_date(logs)
    if last:
        notes.append(f"最近一次成功投递：{last}。")
        try:
            gap = (now.date() - datetime.strptime(last, "%Y-%m-%d").date()).days
            if gap >= 2:
                healthy = False
                notes.append(f"已连续 {gap} 天没有成功投递，请立即排查。")
        except ValueError:
            pass
    else:
        healthy = False
        notes.append("运行日志里没有任何成功投递记录。")

    recent_missed = missed_dates(now, lookback_days=7, logs=logs)
    if recent_missed:
        notes.append(f"最近 7 天缺少完整发信记录的日期：{', '.join(recent_missed)}。")

    return healthy, notes
