from __future__ import annotations

import os
import smtplib
import time
from email.message import EmailMessage

from .utils import env_bool


def send_email(subject: str, html: str, text: str) -> None:
    host = required_env("SMTP_HOST")
    port = int(os.getenv("SMTP_PORT", "465"))
    username = required_env("SMTP_USER")
    password = required_env("SMTP_PASSWORD")
    recipient = required_env("RECIPIENT_EMAIL")
    use_ssl = env_bool("SMTP_USE_SSL", True)

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = username
    message["To"] = recipient
    message.set_content(text)
    message.add_alternative(html, subtype="html")

    candidates = [(use_ssl, port)]
    if use_ssl and port == 465:
        candidates.append((False, 587))

    last_error: Exception | None = None
    for candidate_use_ssl, candidate_port in candidates:
        for attempt in range(2):
            try:
                send_message(host, candidate_port, username, password, candidate_use_ssl, message)
                return
            except (OSError, smtplib.SMTPException) as exc:
                last_error = exc
                if attempt == 0:
                    time.sleep(5)
    raise RuntimeError(last_error or "Email send failed")


def send_message(
    host: str,
    port: int,
    username: str,
    password: str,
    use_ssl: bool,
    message: EmailMessage,
) -> None:
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=60) as server:
            server.login(username, password)
            server.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=60) as server:
            server.starttls()
            server.login(username, password)
            server.send_message(message)


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
