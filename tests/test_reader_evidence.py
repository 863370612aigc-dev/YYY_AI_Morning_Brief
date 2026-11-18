import unittest
from datetime import datetime, timedelta, timezone

from src.brief_export import build_brief_payload
from src.collector import parse_feed_entries
from src.email_renderer import render_email
from src.normalizer import NewsItem
from src.scoring import timeliness_score
from src.summarizer import build_report
from src.utils import is_recent


class ReaderEvidenceTests(unittest.TestCase):
    def test_future_or_undated_news_cannot_earn_freshness_points(self):
        now = datetime(2026, 11, 18, 6, tzinfo=timezone(timedelta(hours=8)))
        future = now + timedelta(hours=2)
        item = NewsItem("示例", "https://example.org/a", "来源", future.isoformat(), "", "news", "zh", now.isoformat())
        self.assertFalse(is_recent(future, now, 26))
        self.assertEqual(timeliness_score(item, now), 0)
        item.published_at = None
        self.assertTrue(is_recent(None, now, 26))
        self.assertEqual(timeliness_score(item, now), 0)
        self.assertTrue(is_recent(now - timedelta(hours=26), now, 26))
        self.assertFalse(is_recent(now - timedelta(hours=26, seconds=1), now, 26))

    def test_future_rss_item_is_filtered_before_the_report(self):
        now = datetime.fromisoformat("2026-11-18T06:00:00+08:00")
        entries = [
            {"title": title, "link": f"https://example.org/{key}", "published": published}
            for key, title, published in [
                ("valid", "有效新闻", "2026-11-17T22:00:00Z"),
                ("future", "未来新闻", "2026-11-17T23:00:00Z"),
                ("undated", "无日期线索", ""),
            ]
        ]
        rows = parse_feed_entries(entries, {"name": "示例来源"}, now, 26)
        self.assertEqual([row["title"] for row in rows], ["有效新闻", "无日期线索"])
        self.assertIsNone(rows[1]["published_at"])

    def test_workbench_lead_keeps_sources_times_and_links(self):
        story = {"title": "原文标题", "source": "原始来源", "url": "https://example.org/a",
                 "summary": "原稿摘要", "published_at": "", "section": "domestic"}
        report = {"lead_stories": [story], "briefing": [{"label": "旧导读", "text": "旧内容"}]}
        section = build_brief_payload(report, generated_at="sample")["sections"][0]
        self.assertEqual(section["id"], "briefing")
        self.assertEqual(section["title"], "盘前要闻")
        self.assertEqual(len(section["items"]), 1)
        row = section["items"][0]
        self.assertEqual(row["url"], story["url"])
        visible = row["tag"] + " " + row["text"]
        for field in ("原始来源", "原文标题", "原稿摘要", "发布时间未核实"):
            self.assertIn(field, visible)
        story["published_at"] = "2026-11-18 05:45"
        row = build_brief_payload(report, generated_at="sample")["sections"][0]["items"][0]
        self.assertIn("2026-11-18 05:45", row["tag"] + row["text"])
        self.assertNotIn("旧内容", row["text"])

    def test_workbench_distinguishes_empty_from_legacy_guide(self):
        report = {"briefing": [{"label": "原导读", "text": "历史内容"}]}
        historic = build_brief_payload(report, generated_at="sample")
        self.assertEqual(historic["sections"][0]["items"][0]["text"], "历史内容")
        report["lead_stories"] = []
        empty = build_brief_payload(report, generated_at="sample")
        self.assertNotIn("历史内容", str(empty["sections"]))

    def test_release_forecast_has_the_same_reading_question_across_formats(self):
        item = NewsItem(
            "厂商预计明年量产新芯片", "https://example.org/announcement", "厂商公告",
            "2026-11-17T20:30:00Z", "", "news", "zh", "2026-11-18T06:00:00+08:00",
        )
        report = build_report([item], "2026-11-18", use_llm=False)
        lead = report["lead_stories"][0]
        self.assertEqual(lead["published_at"], "2026-11-18 04:30")
        self.assertEqual(lead["summary"], "")
        self.assertIn("时间表是谁给出的", lead["check"])
        html, text = render_email(report)
        web = build_brief_payload(report, generated_at="sample")["sections"][0]["items"][0]
        for view in (html, text, web["text"]):
            self.assertIn(lead["check"], view)
        self.assertEqual(web["url"], item.url)

    def test_same_score_prefers_a_specific_event_over_a_conference_teaser(self):
        titles = ["年度大会本周拉开帷幕", "公司完成对一家芯片设计企业的收购"]
        items = [
            NewsItem(title, f"https://example.org/{i}", "报道来源", "2026-11-18T04:00:00+08:00",
                     "", "news", "zh", "2026-11-18T06:00:00+08:00", score=70)
            for i, title in enumerate(titles)
        ]
        stories = build_report(items, "2026-11-18", use_llm=False)["lead_stories"]
        self.assertEqual(stories[0]["title"], titles[1])
        self.assertIn("交割", stories[0]["check"])
        self.assertNotIn("check", stories[1])
