from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from typing import Any

from .capital_flow import build_capital_flow_module
from .classifier import classify_items, select_balanced
from .cn_market_data import build_china_ai50_dashboard, build_cn_leaders_overview
from .event_calendar import build_event_calendar
from .technicals import build_technical_signals
from .collector import collect_sources, flatten_sources
from .deduplicator import dedupe_current_batch, dedupe_items, mark_seen
from .brief_export import build_brief_payload, write_brief_json
from .email_renderer import build_subject, render_email, write_preview
from .email_sender import configured_recipients, send_email
from .kr_market import build_kr_market_overview
from .kr_news import build_kr_news
from .market_data import build_us_market_overview
from .monitor import (
    load_logs,
    receipt_summary,
    recipient_history,
    recipient_id,
    run_health_check,
    send_alert,
    sent_on,
)
from .summarizer import build_report
from .translator import translate_items_to_chinese
from .utils import (
    CONFIG_DIR,
    append_run_log,
    ensure_data_files,
    env_int,
    load_environment,
    load_yaml,
    now_in_timezone,
    sanitize_error,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Send daily AI newsletter.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Render preview HTML without sending email.")
    parser.add_argument("--skip-llm", action="store_true", help="Use rule-based summary even when LLM is configured.")
    mode.add_argument("--send-test", action="store_true", help="Send a short SMTP test email without collecting news.")
    parser.add_argument("--force-refresh", action="store_true", help="Ignore previous seen-items state for one manual run.")
    parser.add_argument(
        "--brief-json",
        default="",
        help=(
            "把同一份数据导出成投研工作台能读的 brief.json，写到给定目录"
            "（通常是 YYY-Candle/docs）。留空则读环境变量 WORKBENCH_DOCS_DIR，"
            "两者都没有就跳过导出。"
        ),
    )
    parser.add_argument(
        "--health-check",
        action="store_true",
        help="Check whether today's newsletter was delivered; alert and exit non-zero if not.",
    )
    parser.add_argument(
        "--alert",
        default="",
        help="Send a delivery failure alert with the given message and exit.",
    )
    return parser.parse_args()


def handle_health_check(now: datetime, report_date: str) -> int:
    healthy, notes = run_health_check(now)
    for note in notes:
        print(note)
    if healthy:
        print(f"Health check OK for {report_date}.")
        return 0
    if any("尚未全部确认" in note for note in notes):
        status = "发信待核对"
    elif any("延迟送达" in note for note in notes):
        status = "延迟送达"
    else:
        status = "无成功发信记录"
    subject = f"⚠ 盘前情报{status}｜{report_date}"
    try:
        send_alert(subject, notes)
        print("Alert email sent.")
    except Exception as exc:
        print(f"Alert email failed: {sanitize_error(exc)}", file=sys.stderr)
    # 退出码非 0 会让 Actions 标红，GitHub 自带的失败通知作为第二条告警通道
    return 1


def main() -> int:
    args = parse_args()
    load_environment()
    ensure_data_files()

    timezone = os.getenv("REPORT_TIMEZONE", "Asia/Shanghai")
    now = now_in_timezone(timezone)
    report_date = now.strftime("%Y-%m-%d")
    started_at = now.isoformat()
    errors: list[str] = []
    email_sent = False
    run_kind = "test" if args.send_test else "preview" if args.dry_run else "newsletter"
    outcomes: dict[str, str] = {}
    history: dict[str, str] = {}
    restart_delivery = False

    max_items_per_day = env_int("MAX_ITEMS_PER_DAY", 80)
    max_items_in_email = env_int("MAX_ITEMS_IN_EMAIL", 30)
    min_score = env_int("MIN_RELEVANCE_SCORE", 60)
    window_hours = env_int("COLLECTION_WINDOW_HOURS", 24)

    collected_count = 0
    deduped_count = 0
    selected_count = 0

    if args.health_check:
        return handle_health_check(now, report_date)

    if args.alert:
        send_alert(f"⚠ 盘前情报运行异常｜{report_date}", [args.alert])
        print("Alert email sent.")
        return 0

    try:
        if run_kind == "test":
            recipients = configured_recipients()
            subject = f"AI产业链盘前情报｜SMTP发送测试｜{report_date}"
            html = (
                "<html><body>"
                "<h1>AI产业链盘前情报 SMTP 发送测试</h1>"
                "<p>如果你收到这封邮件，说明 SMTP 配置可以正常发信。</p>"
                "<p>本邮件不包含资讯内容，也不会写入已发送资讯去重记录。</p>"
                "</body></html>"
            )
            text = "AI产业链盘前情报 SMTP 发送测试。如果你收到这封邮件，说明 SMTP 配置可以正常发信。"
            outcomes = send_and_record(subject, html, text, recipients)
            if any(state != "accepted" for state in outcomes.values()):
                raise RuntimeError(f"测试邮件发信尚未全部确认。{receipt_summary(outcomes)}")
            print("SMTP 测试邮件已获服务器接受。")
            return 0

        if run_kind == "newsletter":
            logs = load_logs()
            already_sent = sent_on(report_date, logs)
            if already_sent and not args.force_refresh:
                print(f"Newsletter already sent on {report_date}; skipping (backup run).")
                return 0
            recipients = configured_recipients()
            address_ids = {recipient_id(address) for address in recipients}
            history = {
                key: state for key, state in recipient_history(report_date, logs).items()
                if key in address_ids
            }
            # 只有上次投递已经完成，手动强制重发才开启新的投递批次。
            restart_delivery = already_sent and all(state == "accepted" for state in history.values())
            if restart_delivery:
                history.clear()
            pending = [
                address for address in recipients
                if history.get(recipient_id(address)) not in ("accepted", "unknown")
            ]
            if not pending:
                email_sent = all(state == "accepted" for state in history.values())
                print(f"本班次无可自动补发的收件地址。{receipt_summary(history)}")
                return 0

        sources_config = load_yaml(CONFIG_DIR / "sources.yaml")
        keywords_config = load_yaml(CONFIG_DIR / "keywords.yaml")
        sector_config = load_yaml(CONFIG_DIR / "sector_watchlist.yaml")
        stock_config = load_yaml(CONFIG_DIR / "stock_watchlist.yaml")
        policy_config = load_yaml(CONFIG_DIR / "policy_keywords.yaml")
        us_market_config = load_yaml(CONFIG_DIR / "us_tech_watchlist.yaml")
        china_ai50_config = load_yaml(CONFIG_DIR / "china_ai_50.yaml")
        kr_config = load_yaml(CONFIG_DIR / "kr_watchlist.yaml")
        sources = flatten_sources(sources_config)

        collected, collect_errors = collect_sources(sources, now, max_items_per_day, window_hours)
        errors.extend(collect_errors)
        collected_count = len(collected)

        classified = classify_items(collected, keywords_config, sector_config, stock_config, policy_config, min_score, now)
        if args.force_refresh:
            deduped, removed_count = dedupe_current_batch(classified)
        else:
            deduped, removed_count = dedupe_items(classified, now)
        deduped_count = len(deduped)
        selected = select_balanced(deduped, max_items_in_email)
        selected_count = len(selected)

        # 客户要求纯中文邮件：入选的英文资讯先翻译再进入报告。
        errors.extend(translate_items_to_chinese(selected))

        report_context = {
            "sector_config": sector_config,
            "stock_config": stock_config,
            "policy_config": policy_config,
            "us_market": build_us_market_overview(us_market_config),
            "kr_market": build_kr_market_overview(kr_config),
            "kr_news": build_kr_news(kr_config, now),
            "china_ai50": build_china_ai50_dashboard(china_ai50_config),
            "cn_leaders": build_cn_leaders_overview(stock_config),
            "capital_flow": build_capital_flow_module(stock_config, china_ai50_config),
            "technicals": build_technical_signals(china_ai50_config.get("stocks") or []),
            "events": build_event_calendar(china_ai50_config.get("stocks") or [], report_date),
        }
        report = build_report(selected, report_date, report_context, use_llm=not args.skip_llm)

        # 导出给投研工作台（YYY-Candle）。它是纯静态页面、没有后端，只能读同源的
        # 文件，所以融合方式就是把同一份数据多写一份到它的 docs/ 下。
        # 导出失败不影响发信 —— 邮件才是这个任务的本职，工作台是附带的。
        brief_target = args.brief_json or os.getenv("WORKBENCH_DOCS_DIR", "")
        if brief_target:
            try:
                payload = build_brief_payload(
                    report,
                    generated_at=now.isoformat(timespec="seconds"),
                    configs=(china_ai50_config, stock_config),
                )
                written = write_brief_json(payload, brief_target)
                print(f"Workbench brief written: {written}")
            except Exception as exc:  # noqa: BLE001 - 导出问题不该拖垮发信
                errors.append(f"brief.json export failed: {sanitize_error(exc)}")
                print(f"Workbench brief export failed: {sanitize_error(exc)}", file=sys.stderr)

        subject = build_subject(report)
        html, text = render_email(report, generated_at=now.strftime("%Y-%m-%d %H:%M") + "（北京时间）")

        if args.dry_run:
            preview_path = write_preview(html)
            print(f"Dry-run preview generated: {preview_path}")
        else:
            outcomes = send_and_record(subject, html, text, pending)
            history.update(outcomes)
            if any(state != "accepted" for state in history.values()):
                raise RuntimeError(f"日报发信尚未全部确认。{receipt_summary(history)}")
            email_sent = True
            mark_seen(selected, now)
            print(receipt_summary(history))

        if removed_count:
            errors.append(f"Deduplicated {removed_count} repeated item(s).")
        return 0
    except Exception as exc:
        errors.append(sanitize_error(exc))
        print(f"Run failed: {sanitize_error(exc)}", file=sys.stderr)
        return 1
    finally:
        finished_at = now_in_timezone(timezone).isoformat()
        log_entry: dict[str, Any] = {
            "run_date": report_date,
            "started_at": started_at,
            "finished_at": finished_at,
            "collected_count": collected_count,
            "deduped_count": deduped_count,
            "selected_count": selected_count,
            "run_kind": run_kind,
            "email_sent": email_sent,
            "dry_run": bool(args.dry_run),
            "force_refresh": bool(args.force_refresh),
            "recipient_outcomes": outcomes,
            "errors": errors,
        }
        if restart_delivery and outcomes:
            log_entry["delivery_restart"] = True
        append_run_log(log_entry)


def send_and_record(subject: str, html: str, text: str, recipients: list[str]) -> dict[str, str]:
    """仅记录请求的收件地址，缺失或无法识别的回执按不确定处理。"""
    result = send_email(subject, html, text, recipients=recipients)
    receipts = {}
    for address in recipients:
        state = result.get(address) if isinstance(result, dict) else None
        receipts[recipient_id(address)] = state if state in ("accepted", "refused") else "unknown"
    return receipts


if __name__ == "__main__":
    raise SystemExit(main())
