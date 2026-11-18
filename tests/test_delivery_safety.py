import json
import os
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]


class RealDeliveryFlow(unittest.TestCase):
    """Exercise the real main/monitor/file journal with all network edges offline."""

    def setUp(self):
        import src.deduplicator as deduplicator
        import src.main as app
        import src.monitor as monitor
        import src.utils as utils

        self.app = app
        self.monitor = monitor
        self.utils = utils
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.data_dir.mkdir()
        self.now = datetime(2026, 11, 18, 6, 0, tzinfo=timezone.utc)
        self.args = types.SimpleNamespace(
            health_check=False, alert="", dry_run=False, send_test=False,
            force_refresh=False, skip_llm=True, brief_json="",
        )
        self.patches = [
            patch.object(utils, "DATA_DIR", self.data_dir),
            patch.object(monitor, "DATA_DIR", self.data_dir),
            patch.object(deduplicator, "SEEN_PATH", self.data_dir / "seen_items.json"),
            patch.object(app, "parse_args", return_value=self.args),
            patch.object(app, "load_environment"),
            patch.object(app, "now_in_timezone", return_value=self.now),
            patch.object(app, "load_yaml", return_value={}),
            patch.object(app, "flatten_sources", return_value=[]),
            patch.object(app, "collect_sources", return_value=([], [])),
            patch.object(app, "classify_items", return_value=[]),
            patch.object(app, "dedupe_items", return_value=([], 0)),
            patch.object(app, "dedupe_current_batch", return_value=([], 0)),
            patch.object(app, "select_balanced", return_value=[]),
            patch.object(app, "translate_items_to_chinese", return_value=[]),
            patch.object(app, "build_us_market_overview", return_value={}),
            patch.object(app, "build_kr_market_overview", return_value={}),
            patch.object(app, "build_kr_news", return_value=[]),
            patch.object(app, "build_china_ai50_dashboard", return_value={}),
            patch.object(app, "build_cn_leaders_overview", return_value={}),
            patch.object(app, "build_capital_flow_module", return_value={}),
            patch.object(app, "build_technical_signals", return_value=[]),
            patch.object(app, "build_event_calendar", return_value=[]),
            patch.object(app, "build_report", return_value={}),
            patch.object(app, "build_subject", return_value="subject"),
            patch.object(app, "render_email", return_value=("<html/>", "text")),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.env = patch.dict(
            os.environ,
            {
                "RECIPIENT_EMAIL": "a@example.com,b@example.com",
                "REPORT_TIMEZONE": "UTC",
                "WORKBENCH_DOCS_DIR": "",
                "SMTP_HOST": "offline.example",
                "SMTP_PORT": "465",
                "SMTP_USER": "sender@example.com",
                "SMTP_PASSWORD": "offline-password",
                "SMTP_USE_SSL": "true",
            },
            clear=True,
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp.cleanup)

    def _logs(self):
        return json.loads((self.data_dir / "run_logs.json").read_text(encoding="utf-8"))

    def _run(self, outcomes):
        with patch.object(self.app, "send_email", return_value=outcomes) as sender:
            code = self.app.main()
        return code, sender

    def _run_with_sender(self, *outcomes):
        with patch.object(self.app, "send_email", side_effect=list(outcomes)) as sender:
            codes = [self.app.main() for _ in outcomes]
        return codes, sender

    def test_test_mail_does_not_count_then_real_newsletter_succeeds(self):
        self.args.send_test = True
        code, sender = self._run({"a@example.com": "accepted", "b@example.com": "accepted"})
        self.assertEqual(code, 0)
        self.assertEqual(sender.call_count, 1)
        test_log = self._logs()[-1]
        self.assertEqual(test_log["run_kind"], "test")
        self.assertFalse(test_log["email_sent"])
        self.assertFalse(self.monitor.sent_on("2026-11-18"))
        self.assertEqual(self.monitor.last_success_date(), "")
        healthy, _ = self.monitor.run_health_check(self.now)
        self.assertFalse(healthy)

        self.args.send_test = False
        code, sender = self._run({"a@example.com": "accepted", "b@example.com": "accepted"})
        self.assertEqual(code, 0)
        self.assertEqual(sender.call_count, 1)
        newsletter_log = self._logs()[-1]
        self.assertEqual(newsletter_log["run_kind"], "newsletter")
        self.assertTrue(newsletter_log["email_sent"])
        self.assertTrue(self.monitor.sent_on("2026-11-18"))
        healthy, notes = self.monitor.run_health_check(self.now)
        self.assertTrue(healthy, notes)

    def test_refused_address_can_retry_while_other_receipt_is_unknown(self):
        codes, sender = self._run_with_sender(
            {"a@example.com": "unknown", "b@example.com": "refused"},
            {"b@example.com": "accepted"},
        )
        self.assertEqual(codes, [1, 1])
        self.assertEqual(sender.call_count, 2)
        first_log, second_log = self._logs()[-2:]
        self.assertFalse(first_log["email_sent"])
        self.assertFalse(second_log["email_sent"])
        _, retry_kwargs = sender.call_args_list[1]
        self.assertEqual(retry_kwargs.get("recipients"), ["b@example.com"])
        self.assertFalse(self.monitor.sent_on("2026-11-18"))
        healthy, notes = self.monitor.run_health_check(self.now)
        self.assertFalse(healthy)
        self.assertTrue(any("回执不确定 1 个" in note for note in notes))

    def test_partial_refusal_runs_real_sender_with_offline_smtp(self):
        import src.email_sender as email_sender

        class FakeSMTP:
            def __init__(self, refused):
                self.refused = refused
                self.to_addrs = None

            def login(self, _username, _password):
                return None

            def send_message(self, _message, to_addrs):
                self.to_addrs = list(to_addrs)
                return self.refused

            def quit(self):
                return None

        first_server = FakeSMTP({"b@example.com": (550, b"blocked")})
        second_server = FakeSMTP({})
        with patch.object(
            email_sender.smtplib,
            "SMTP_SSL",
            side_effect=[first_server, second_server],
        ):
            self.assertEqual(self.app.main(), 1)
            healthy, notes = self.monitor.run_health_check(self.now)
            self.assertFalse(healthy)
            self.assertTrue(any("明确拒收 1 个" in note for note in notes))
            self.assertEqual(self.app.main(), 0)
        self.assertEqual(first_server.to_addrs, ["a@example.com", "b@example.com"])
        self.assertEqual(second_server.to_addrs, ["b@example.com"])
        self.assertTrue(self.monitor.sent_on("2026-11-18"))
        healthy, notes = self.monitor.run_health_check(self.now)
        self.assertTrue(healthy, notes)

    def test_unknown_receipt_is_persisted_and_force_does_not_retry(self):
        unknown = {"a@example.com": "unknown", "b@example.com": "unknown"}
        code, _ = self._run(unknown)
        self.assertEqual(code, 1)
        self.assertFalse(self.monitor.sent_on("2026-11-18"))
        code, sender = self._run(unknown)
        self.assertEqual(code, 0)
        self.assertEqual(sender.call_count, 0)
        self.args.force_refresh = True
        code, sender = self._run(unknown)
        self.assertEqual(code, 0)
        self.assertEqual(sender.call_count, 0)
        healthy, notes = self.monitor.run_health_check(self.now)
        self.assertFalse(healthy)
        self.assertTrue(any("回执" in note for note in notes))
        with patch.object(self.app, "send_alert") as alert:
            self.assertEqual(self.app.handle_health_check(self.now, "2026-11-18"), 1)
        self.assertIn("待核对", alert.call_args.args[0])

    def test_success_then_force_unknown_stays_blocked_on_later_force(self):
        code, _ = self._run({"a@example.com": "accepted", "b@example.com": "accepted"})
        self.assertEqual(code, 0)
        self.args.force_refresh = True
        code, sender = self._run({"a@example.com": "unknown", "b@example.com": "unknown"})
        self.assertEqual(code, 1)
        self.assertEqual(sender.call_count, 1)
        code, sender = self._run({"a@example.com": "accepted", "b@example.com": "accepted"})
        self.assertEqual(code, 0)
        self.assertEqual(sender.call_count, 0)
        self.assertTrue(self.monitor.sent_on("2026-11-18"))
        healthy, notes = self.monitor.run_health_check(self.now)
        self.assertFalse(healthy)
        self.assertTrue(any("手动重发" in note and "回执不确定" in note for note in notes))

    def test_legacy_success_log_still_skips_duplicate_run(self):
        self.utils.write_json(
            self.data_dir / "run_logs.json",
            [{"run_date": "2026-11-18", "email_sent": True, "dry_run": False}],
        )
        with patch.object(self.app, "send_email") as sender:
            self.assertEqual(self.app.main(), 0)
        sender.assert_not_called()

    def test_dry_run_writes_only_preview_and_never_sends_or_marks_seen(self):
        self.args.dry_run = True
        with patch.object(self.app, "write_preview", return_value=Path("preview.html")) as preview:
            with patch.object(self.app, "send_email") as sender:
                self.assertEqual(self.app.main(), 0)
        preview.assert_called_once()
        sender.assert_not_called()
        self.assertEqual(self._logs()[-1]["run_kind"], "preview")
        self.assertFalse(self._logs()[-1]["email_sent"])
        self.assertEqual(json.loads((self.data_dir / "seen_items.json").read_text(encoding="utf-8")), [])

    def test_pre_delivery_failure_is_logged_then_next_run_can_succeed(self):
        with patch.object(self.app, "send_email", side_effect=RuntimeError("offline before DATA")) as sender:
            self.assertEqual(self.app.main(), 1)
        self.assertEqual(sender.call_count, 1)
        self.assertFalse(self.monitor.sent_on("2026-11-18"))
        with patch.object(
            self.app,
            "send_email",
            return_value={"a@example.com": "accepted", "b@example.com": "accepted"},
        ) as sender:
            self.assertEqual(self.app.main(), 0)
        self.assertEqual(sender.call_count, 1)
        self.assertTrue(self.monitor.sent_on("2026-11-18"))

    def test_completed_newsletter_skips_same_day_backup(self):
        accepted = {"a@example.com": "accepted", "b@example.com": "accepted"}
        self.assertEqual(self._run(accepted)[0], 0)
        with patch.object(self.app, "send_email") as sender:
            self.assertEqual(self.app.main(), 0)
        sender.assert_not_called()


class WorkflowGuards(unittest.TestCase):
    def test_workflow_filters_and_lock(self):
        wf = yaml.load((ROOT / ".github/workflows/daily-ai-news.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        self.assertEqual(wf["on"]["push"], {"branches": ["main"], "paths": ["data/dispatch_request.json"]})
        dollar_ref = "${{ github.ref }}"
        self.assertEqual(wf["concurrency"], {"group": "daily-ai-news-" + dollar_ref, "cancel-in-progress": "false"})
        steps = wf["jobs"]["send-newsletter"]["steps"]
        self.assertEqual(steps[0]["with"]["ref"], dollar_ref)
        run = next(s for s in steps if s["name"] == "Run newsletter script")
        self.assertEqual(run["if"], "steps.trigger.outputs.allowed == 'true'")
        self.assertIn("else\n  python -m src.main\n", run["run"])

    def test_trigger_gate(self):
        from zoneinfo import ZoneInfo
        wf = yaml.load((ROOT / ".github/workflows/daily-ai-news.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        script = next(s for s in wf["jobs"]["send-newsletter"]["steps"] if s["name"] == "Validate independent trigger")["run"]
        code = script.split("<<'PYTHON'\n", 1)[1].rsplit("PYTHON", 1)[0]
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.getcwd()
            os.chdir(tmp)
            try:
                Path("data").mkdir()
                for event, request, allowed in [
                    ("push", {"report_date": today, "action": "send_if_missing"}, True),
                    ("push", {"report_date": "2000-01-01", "action": "send_if_missing"}, False),
                    ("push", {"report_date": today, "action": "force_refresh"}, False),
                    ("push", [], False), ("schedule", {}, True), ("workflow_dispatch", {}, True),
                ]:
                    Path("data/dispatch_request.json").write_text(json.dumps(request), encoding="utf-8")
                    Path("output").write_text("", encoding="utf-8")
                    with patch.dict(os.environ, {"EVENT_NAME": event, "GITHUB_OUTPUT": "output"}):
                        exec(code, {})
                    self.assertEqual(Path("output").read_text(encoding="utf-8").strip(), f"allowed={str(allowed).lower()}")
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
