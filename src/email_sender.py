from __future__ import annotations

import os
import re
import smtplib
import time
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


def parse_recipients(raw: str) -> list[str]:
    """支持逗号/分号/空格分隔的多收件人，并剔除混入的不可见字符。"""
    parts = re.split(r"[,;，；\s]+", clean_value(raw))
    recipients: list[str] = []
    for part in parts:
        address = clean_value(part)
        if address and EMAIL_PATTERN.match(address) and address not in recipients:
            recipients.append(address)
    return recipients


def send_email(subject: str, html: str, text: str) -> None:
    host = required_env("SMTP_HOST")
    port = int(os.getenv("SMTP_PORT", "465"))
    username = required_env("SMTP_USER")
    password = required_env("SMTP_PASSWORD")
    recipients = parse_recipients(required_env("RECIPIENT_EMAIL"))
    if not recipients:
        raise RuntimeError("RECIPIENT_EMAIL contains no valid address")
    use_ssl = env_bool("SMTP_USE_SSL", True)

    primary_error = try_send(host, port, username, password, use_ssl, subject, html, text, recipients)
    if primary_error is None:
        return

    # 主通道（QQ）整体失败时，切换 Gmail 备用发件通道。
    backup_user = os.getenv("SENDER_EMAIL", "").strip()
    backup_password = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if backup_user and backup_password:
        print(f"Primary SMTP failed ({primary_error}); trying Gmail backup sender...")
        backup_error = try_send(
            "smtp.gmail.com", 465, backup_user, backup_password, True, subject, html, text, recipients
        )
        if backup_error is None:
            return
        raise RuntimeError(f"Primary SMTP: {primary_error}; Gmail backup: {backup_error}")
    raise RuntimeError(primary_error)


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
) -> Exception | None:
    """按 SSL/STARTTLS 候选组合各重试两次，全部失败返回最后的异常。"""
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = username
    message["To"] = ", ".join(recipients)
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    candidates = [(use_ssl, port)]
    if use_ssl and port == 465:
        candidates.append((False, 587))

    last_error: Exception | None = None
    for candidate_use_ssl, candidate_port in candidates:
        for attempt in range(2):
            try:
                send_message(host, candidate_port, username, password, candidate_use_ssl, message, recipients)
                return None
            except (OSError, smtplib.SMTPException) as exc:
                last_error = exc
                if attempt == 0:
                    time.sleep(5)
    return last_error or RuntimeError("Email send failed")


def send_message(
    host: str,
    port: int,
    username: str,
    password: str,
    use_ssl: bool,
    message: EmailMessage,
    recipients: list[str],
) -> None:
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=60) as server:
            server.login(username, password)
            server.send_message(message, to_addrs=recipients)
    else:
        with smtplib.SMTP(host, port, timeout=60) as server:
            server.starttls()
            server.login(username, password)
            server.send_message(message, to_addrs=recipients)


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
