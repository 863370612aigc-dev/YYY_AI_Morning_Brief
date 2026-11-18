from __future__ import annotations

import os
import re
import smtplib
import time
from contextlib import suppress
from email.message import EmailMessage

from .utils import env_bool


# BOM/零宽字符：PowerShell 管道写入 Secrets 等场景会混入，SMTP 会因此拒收或崩溃。
# 依次为 BOM、零宽空格/连接符系列、word joiner、不换行空格。
INVISIBLE_CHARS = dict.fromkeys(
    map(ord, '\ufeff\u200b\u200c\u200d\u200e\u200f\u2060\xa0')
)

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def clean_value(raw: str) -> str:
    return (raw or "").translate(INVISIBLE_CHARS).strip()


def parse_recipients(raw: str | list[str]) -> list[str]:
    """校验整个名单，地址去重时保留本地部分的大小写。"""
    parts = re.split(r"[,;，；\s]+", clean_value(raw)) if isinstance(raw, str) else raw
    recipients: dict[tuple[str, str], str] = {}
    for part in parts:
        address = clean_value(part)
        if not address:
            continue
        if not EMAIL_PATTERN.fullmatch(address):
            raise RuntimeError("RECIPIENT_EMAIL contains an invalid address")
        local, domain = address.rsplit("@", 1)
        recipients.setdefault((local, domain.lower()), address)
    if not recipients:
        raise RuntimeError("RECIPIENT_EMAIL contains no valid address")
    return list(recipients.values())


def configured_recipients() -> list[str]:
    """Return validated, deduplicated recipients from RECIPIENT_EMAIL."""
    return parse_recipients(required_env("RECIPIENT_EMAIL"))


class _RetryableFailure(RuntimeError):
    """本通道的所有尝试均能确定未被接受。"""


def send_email(subject: str, html: str, text: str, recipients: list[str] | str | None = None) -> dict[str, str]:
    host = required_env("SMTP_HOST")
    port = int(os.getenv("SMTP_PORT", "465"))
    username = required_env("SMTP_USER")
    password = required_env("SMTP_PASSWORD")
    recipient_list = configured_recipients() if recipients is None else parse_recipients(recipients)
    use_ssl = env_bool("SMTP_USE_SSL", True)

    try:
        return try_send(host, port, username, password, use_ssl, subject, html, text, recipient_list)
    except _RetryableFailure:
        backup_user = os.getenv("SENDER_EMAIL", "").strip()
        backup_password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
        if not backup_user or not backup_password:
            raise
    print("Primary SMTP did not accept the message; trying Gmail backup sender...")
    return try_send("smtp.gmail.com", 465, backup_user, backup_password, True, subject, html, text, recipient_list)


def _message(subject: str, html: str, text: str, username: str, recipients: list[str]) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = username
    message["To"] = ", ".join(recipients)
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    return message


def send_message(
    host: str,
    port: int,
    username: str,
    password: str,
    use_ssl: bool,
    message: EmailMessage,
    recipients: list[str],
) -> dict[str, str]:
    """Submit one SMTP transaction and preserve the outcome across QUIT errors."""
    factory = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
    server = factory(host, port, timeout=60)
    try:
        if not use_ssl:
            server.starttls()
        server.login(username, password)
        try:
            refused = server.send_message(message, to_addrs=recipients)
        except smtplib.SMTPRecipientsRefused:
            # 所有 RCPT 被拒或 421 中断了地址协商，此时尚未提交正文。
            return dict.fromkeys(recipients, "refused")
        except (smtplib.SMTPSenderRefused, smtplib.SMTPHeloError, smtplib.SMTPNotSupportedError):
            raise
        except smtplib.SMTPDataError as exc:
            if 400 <= exc.smtp_code < 600:
                raise
            return dict.fromkeys(recipients, "unknown")
        except Exception:
            # 正文可能已被接受。不能因为客户端未取得最终应答而重复发信。
            return dict.fromkeys(recipients, "unknown")
        if not isinstance(refused, dict) or not refused.keys() <= set(recipients):
            return dict.fromkeys(recipients, "unknown")
        return {address: "refused" if address in refused else "accepted" for address in recipients}
    finally:
        try:
            server.quit()
        except Exception:
            # 退出失败不能覆盖已取得的回执。
            with suppress(Exception):
                server.close()


def try_send(
    host: str,
    port: int,
    username: str,
    password: str,
    use_ssl: bool,
    subject: str,
    html: str,
    text: str,
    recipients: list[str],
) -> dict[str, str]:
    """Retry only pre-delivery failures; raise after all safe attempts are exhausted."""
    message = _message(subject, html, text, username, recipients)

    candidates = [(use_ssl, port)]
    if use_ssl and port == 465:
        candidates.append((False, 587))

    for candidate_use_ssl, candidate_port in candidates:
        for attempt in range(2):
            try:
                return send_message(host, candidate_port, username, password, candidate_use_ssl, message, recipients)
            except (OSError, smtplib.SMTPException):
                if attempt == 0:
                    time.sleep(5)
    raise _RetryableFailure("SMTP 未接受邮件，后续班次可重试。")


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
