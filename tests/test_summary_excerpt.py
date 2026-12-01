import re
import unittest

from src.brief_export import build_brief_payload
from src.email_renderer import render_email
from src.normalizer import NewsItem
from src.summarizer import build_lead_stories, build_report


REPORT_DATE = "2026-11-18"
GENERATED_AT = "2026-11-18 06:00（北京时间）"


def make_item(summary: str, slug: str, *, title: str | None = None) -> NewsItem:
    return NewsItem(
        title=title or f"示例标题 {slug}",
        url=f"https://example.com/{slug}",
        source="示例来源",
        published_at="2026-11-18T00:00:00Z",
        summary_raw=summary,
        category="global_ai",
        language="zh",
        collected_at="2026-11-18T08:00:00+08:00",
        score=90,
    )


def pipeline(summary: str, slug: str, *, title: str | None = None):
    item = make_item(summary, slug, title=title)
    report = build_report([item], REPORT_DATE, context={}, use_llm=False)
    html, text = render_email(report, generated_at=GENERATED_AT)
    payload = build_brief_payload(report, generated_at=GENERATED_AT)
    return item, report, html, text, payload


class SummaryExcerptTests(unittest.TestCase):
    def test_numeric_amount_and_rumour_are_complete_in_all_reader_formats(self):
        lead_in = "消息称，" + "首批样本交付后还将进行测试，" * 7
        first = lead_in + "折算金额为 146.61 亿元，预计明年量产。"
        self.assertGreater(len(first), 110)
        summary = first + "团队补充了测试场地与使用设备的具体信息。" * 6
        item, report, html, plain, workbench = pipeline(summary, "amount")
        excerpt = report["lead_stories"][0]["summary"]
        self.assertTrue(excerpt.startswith(first))
        self.assertTrue(summary.startswith(excerpt))
        self.assertTrue(excerpt.endswith("。"))
        self.assertLessEqual(len(excerpt), 180)
        self.assertIn(excerpt, html)
        self.assertIn(excerpt, plain)
        guide = workbench["sections"][0]["items"][0]
        self.assertIn(excerpt, guide["text"])
        self.assertEqual(guide["url"], item.url)

    def test_omitted_qualification_drops_excerpt_and_keeps_full_attributed_title(self):
        title = "公司介绍研发项目，" + "样品验证涉及多种运行环境，" * 9 + "目前尚未量产"
        summary = "公司完成样品验证。" + "生产线正在进行设备改造与测试，" * 12 + "但仍未取得客户认证。"
        self.assertGreater(len(title), 120)
        self.assertGreater(summary.index("但仍未"), 180)
        item, report, html, plain, workbench = pipeline(summary, "pending", title=title)
        story = report["lead_stories"][0]
        self.assertEqual(story["summary"], "")
        self.assertEqual(story["title"], title)
        self.assertIn(title, plain)
        self.assertIn(title, html)
        self.assertIn(item.url, plain)
        guide = workbench["sections"][0]["items"][0]
        self.assertIn(title, guide["text"])
        self.assertEqual(guide["url"], item.url)

    def test_short_qualifying_sentences_survive_email_and_workbench(self):
        cases = (
            "公司预计将在2028年完成量产，但仍未完成客户认证。",
            "项目尚未完成客户认证，预计下季度补齐。",
        )

        for index, summary in enumerate(cases):
            with self.subTest(summary=summary):
                item, report, html, text, payload = pipeline(summary, f"short-{index}")
                story = report["lead_stories"][0]

                self.assertEqual(report["items"][0]["summary"], summary)
                self.assertEqual(story["summary"], summary)
                self.assertIn(summary, html)
                self.assertIn(summary, text)
                guide = payload["sections"][0]["items"][0]
                self.assertIn(summary, guide["text"])
                self.assertEqual(guide["url"], item.url)

    def test_long_excerpt_never_cuts_number_or_removes_later_limitation(self):
        first_sentence = "公司预计在2028年完成量产，规划年产能达到100万台。"
        limitation = "但仍需完成客户认证、供应链审核和监管备案，最终时间以正式公告为准。"
        long_summary = (
            first_sentence
            + limitation
            + "这是一段仅用于制造超长输入的补充说明，不能被截成半个数字或半个单位。"
            + "后续信息仍以正式公告和客户验收结果为准。"
        )
        item, report, html, text, payload = pipeline(long_summary, "long")
        excerpt = report["lead_stories"][0]["summary"]

        self.assertTrue(
            not excerpt
            or (excerpt.endswith(("。", "！", "？")) and "但仍需" in excerpt),
            excerpt,
        )
        self.assertNotIn("…", excerpt)
        self.assertNotRegex(excerpt, re.compile(r"(?:\d|[万亿千万])$"))
        self.assertIn(item.url, html)
        self.assertIn(item.url, text)
        self.assertEqual(payload["sections"][0]["items"][0]["url"], item.url)

    def test_sentence_less_or_legacy_truncated_input_keeps_link_and_blanks_summary(self):
        entries = [
            {
                "title": "旧版截断摘要",
                "source": "来源一",
                "url": "https://example.com/legacy",
                "published_at": "2026-11-18 08:00",
                "_published_at_source": "2026-11-18T00:00:00Z",
                "section": "domestic",
                "score": 90,
                "summary": "公司预计将在2028年完成量产，但仍需完成客户认证，后续还要…",
            },
            {
                "title": "无完整句超长片段",
                "source": "来源二",
                "url": "https://example.com/fragment",
                "published_at": "2026-11-18 08:00",
                "_published_at_source": "2026-11-18T00:00:00Z",
                "section": "overseas",
                "score": 80,
                "summary": "预计在2028年完成量产，规划年产能达到100万台，" * 8,
            },
        ]

        stories = build_lead_stories(entries)
        by_title = {story["title"]: story for story in stories}

        self.assertEqual(by_title["旧版截断摘要"]["summary"], "")
        self.assertEqual(by_title["无完整句超长片段"]["summary"], "")
        self.assertEqual(by_title["旧版截断摘要"]["url"], entries[0]["url"])
        self.assertEqual(by_title["无完整句超长片段"]["url"], entries[1]["url"])


if __name__ == "__main__":
    unittest.main()
