import os
import unittest
from unittest.mock import Mock, patch

from src import email_sender


class FakeSMTP:
    def __init__(self, *, refused=None, send_error=None, login_error=None, quit_error=None):
        self.refused = refused
        self.send_error = send_error
        self.login_error = login_error
        self.quit_error = quit_error
        self.sent = False
        self.login_calls = 0

    def starttls(self):
        return None

    def login(self, username, password):
        self.login_calls += 1
        if self.login_error:
            raise self.login_error

    def send_message(self, message, to_addrs):
        self.sent = True
        if self.send_error:
            raise self.send_error
        return self.refused or {}

    def quit(self):
        if self.quit_error:
            raise self.quit_error


class SmtpOutcomeTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "SMTP_HOST": "primary.example",
            "SMTP_PORT": "465",
            "SMTP_USER": "sender@example.com",
            "SMTP_PASSWORD": "secret",
            "RECIPIENT_EMAIL": "good@example.com,bad@example.com",
            "SMTP_USE_SSL": "true",
            "SENDER_EMAIL": "",
            "GMAIL_APP_PASSWORD": "",
        }

    def test_configured_recipients_validates_and_deduplicates_environment(self):
        addresses = "\ufeffgood@example.com； good@EXAMPLE.COM, bad@example.com"
        with patch.dict(os.environ, {**self.env, "RECIPIENT_EMAIL": addresses}, clear=True):
            self.assertEqual(
                email_sender.configured_recipients(),
                ["good@example.com", "bad@example.com"],
            )

    def test_configured_recipients_rejects_invalid_address_instead_of_dropping_it(self):
        with patch.dict(os.environ, {**self.env, "RECIPIENT_EMAIL": "good@example.com,not-an-email"}, clear=True):
            with self.assertRaises(RuntimeError):
                email_sender.configured_recipients()

    def test_partial_rcpt_refusal_returns_split_outcomes_without_backup(self):
        primary = FakeSMTP(refused={"bad@example.com": (550, b"blocked")})
        with patch.dict(
            os.environ, {**self.env, "SENDER_EMAIL": "backup@example.com", "GMAIL_APP_PASSWORD": "dummy"}, clear=True
        ), patch.object(email_sender.smtplib, "SMTP_SSL", return_value=primary) as ssl, patch.object(
            email_sender.smtplib, "SMTP"
        ) as plain:
            result = email_sender.send_email("subject", "<p>html</p>", "text")

        self.assertEqual(result, {"good@example.com": "accepted", "bad@example.com": "refused"})
        ssl.assert_called_once_with("primary.example", 465, timeout=60)
        plain.assert_not_called()

    def test_all_explicit_rcpt_refusal_returns_refused_without_retry(self):
        primary = FakeSMTP(refused={
            "good@example.com": (550, b"blocked"),
            "bad@example.com": (550, b"blocked"),
        })
        calls = []

        def factory(host, port, timeout):
            calls.append((host, port))
            return primary

        with patch.dict(os.environ, self.env, clear=True), patch.object(
            email_sender.smtplib, "SMTP_SSL", side_effect=factory
        ):
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "refused", "bad@example.com": "refused"})
        self.assertEqual(len(calls), 1)

    def test_send_stage_disconnect_returns_unknown_without_retry_or_backup(self):
        primary = FakeSMTP(send_error=BrokenPipeError("connection lost during DATA"))

        with patch.dict(
            os.environ,
            {**self.env, "SENDER_EMAIL": "backup@example.com", "GMAIL_APP_PASSWORD": "backup-secret"},
            clear=True,
        ), patch.object(
            email_sender.smtplib, "SMTP_SSL", return_value=primary
        ) as ssl, patch.object(email_sender.smtplib, "SMTP") as plain:
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "unknown", "bad@example.com": "unknown"})
        ssl.assert_called_once_with("primary.example", 465, timeout=60)
        plain.assert_not_called()
        self.assertTrue(primary.sent)

    def test_pre_delivery_failure_retries_and_uses_backup(self):
        primary_calls = []
        backup_calls = []
        backup = FakeSMTP()

        def primary_factory(host, port, timeout):
            if host == "primary.example":
                primary_calls.append((host, port))
                raise ConnectionError("primary unavailable")
            backup_calls.append((host, port))
            return backup

        def backup_factory(host, port, timeout):
            if host == "primary.example":
                primary_calls.append((host, port))
                raise ConnectionError("primary unavailable")
            backup_calls.append((host, port))
            return backup

        with patch.dict(
            os.environ,
            {**self.env, "SENDER_EMAIL": "backup@example.com", "GMAIL_APP_PASSWORD": "backup-secret"},
            clear=True,
        ), patch.object(email_sender.smtplib, "SMTP_SSL", side_effect=primary_factory), patch.object(
            email_sender.smtplib, "SMTP", side_effect=backup_factory
        ), patch.object(email_sender.time, "sleep") as sleep:
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "accepted", "bad@example.com": "accepted"})
        self.assertEqual(len(primary_calls), 4)
        self.assertEqual(backup_calls, [("smtp.gmail.com", 465)])
        self.assertEqual(sleep.call_count, 2)

    def test_login_failure_is_pre_delivery_and_can_use_backup(self):
        primary = FakeSMTP(login_error=PermissionError("login rejected"))
        backup = FakeSMTP()

        def backup_factory(host, port, timeout):
            if host == "primary.example":
                return primary
            return backup

        with patch.dict(
            os.environ,
            {**self.env, "SENDER_EMAIL": "backup@example.com", "GMAIL_APP_PASSWORD": "backup-secret"},
            clear=True,
        ), patch.object(email_sender.smtplib, "SMTP_SSL", side_effect=backup_factory), patch.object(
            email_sender.smtplib, "SMTP", side_effect=backup_factory
        ), patch.object(email_sender.time, "sleep"):
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "accepted", "bad@example.com": "accepted"})

    def test_smtp_recipients_refused_exception_is_known(self):
        primary = FakeSMTP()

        def refuse(*args, **kwargs):
            raise email_sender.smtplib.SMTPRecipientsRefused(
                {"bad@example.com": (421, b"temporarily blocked")}
            )

        primary.send_message = refuse
        with patch.dict(os.environ, self.env, clear=True), patch.object(
            email_sender.smtplib, "SMTP_SSL", return_value=primary
        ):
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "refused", "bad@example.com": "refused"})

    def test_explicit_sender_or_data_rejection_can_retry_safely(self):
        for error in (
            email_sender.smtplib.SMTPSenderRefused(550, b"sender rejected", "sender@example.com"),
            email_sender.smtplib.SMTPDataError(451, b"data rejected"),
        ):
            with self.subTest(error=type(error).__name__):
                primary = FakeSMTP(send_error=error)
                backup = FakeSMTP()

                def factory(host, port, timeout):
                    return primary if host == "primary.example" else backup

                with patch.dict(
                    os.environ,
                    {**self.env, "SENDER_EMAIL": "backup@example.com", "GMAIL_APP_PASSWORD": "backup-secret"},
                    clear=True,
                ), patch.object(email_sender.smtplib, "SMTP_SSL", side_effect=factory), patch.object(
                    email_sender.smtplib, "SMTP", side_effect=factory
                ), patch.object(email_sender.time, "sleep"):
                    result = email_sender.send_email("subject", "html", "text")

                self.assertEqual(result, {"good@example.com": "accepted", "bad@example.com": "accepted"})
                self.assertTrue(backup.sent)

    def test_non_dict_send_result_is_unknown(self):
        primary = FakeSMTP()
        primary.send_message = lambda *args, **kwargs: None

        with patch.dict(os.environ, self.env, clear=True), patch.object(
            email_sender.smtplib, "SMTP_SSL", return_value=primary
        ):
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "unknown", "bad@example.com": "unknown"})

    def test_smtplib_recipient_and_data_replies_without_a_socket(self):
        # 使用标准库的 send_message/sendmail，只替换需要服务器应答的步骤。
        for lost_reply in (False, True):
            with self.subTest(lost_reply=lost_reply):
                server = email_sender.smtplib.SMTP(local_hostname="offline")
                server.ehlo_resp = b"offline"
                server.login = Mock()
                server.mail = Mock(return_value=(250, b"OK"))
                server.rcpt = Mock(side_effect=[(250, b"OK"), (550, b"rejected")])
                server.data = Mock(return_value=(250, b"queued"))
                server.quit = Mock()
                if lost_reply:
                    server.data.side_effect = email_sender.smtplib.SMTPServerDisconnected("lost DATA reply")
                with patch.dict(os.environ, self.env, clear=True), patch.object(
                    email_sender.smtplib, "SMTP_SSL", return_value=server
                ) as connect:
                    result = email_sender.send_email("subject", "html", "text")
                # smtplib 在 DATA 断线时抛出异常，不会同时返回先前 RCPT 拒收的明细。
                expected = ("unknown", "unknown") if lost_reply else ("accepted", "refused")
                self.assertEqual((result["good@example.com"], result["bad@example.com"]), expected)
                connect.assert_called_once()
                server.data.assert_called_once()

    def test_quit_failure_does_not_overwrite_known_acceptance(self):
        primary = FakeSMTP(quit_error=OSError("quit failed"))

        with patch.dict(os.environ, self.env, clear=True), patch.object(
            email_sender.smtplib, "SMTP_SSL", return_value=primary
        ):
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "accepted", "bad@example.com": "accepted"})

    def test_all_pre_delivery_failures_raise_safe_retryable_error(self):
        with patch.dict(os.environ, self.env, clear=True), patch.object(
            email_sender.smtplib, "SMTP_SSL", side_effect=ConnectionError("down")
        ), patch.object(email_sender.smtplib, "SMTP", side_effect=ConnectionError("down")), patch.object(
            email_sender.time, "sleep"
        ):
            with self.assertRaisesRegex(RuntimeError, "后续班次可重试"):
                email_sender.send_email("subject", "html", "text")

    def test_primary_pre_delivery_failure_then_backup_unknown_returns_unknown(self):
        backup = FakeSMTP(send_error=BrokenPipeError("backup DATA uncertain"))

        def factory(host, port, timeout):
            if host == "primary.example":
                raise ConnectionError("primary down")
            return backup

        with patch.dict(
            os.environ,
            {**self.env, "SENDER_EMAIL": "backup@example.com", "GMAIL_APP_PASSWORD": "backup-secret"},
            clear=True,
        ), patch.object(email_sender.smtplib, "SMTP_SSL", side_effect=factory), patch.object(
            email_sender.smtplib, "SMTP", side_effect=factory
        ), patch.object(email_sender.time, "sleep"):
            result = email_sender.send_email("subject", "html", "text")

        self.assertEqual(result, {"good@example.com": "unknown", "bad@example.com": "unknown"})
        self.assertTrue(backup.sent)


if __name__ == "__main__":
    unittest.main()
